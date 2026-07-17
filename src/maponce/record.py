"""AI-authored flow recording (Approach A: Claude drives the browser once).

`maponce record "<goal>" <url>` runs Claude in a tool-use loop over a small set
of Playwright actions. Claude sees a compact digest of the page, picks the next
action toward the goal, and maponce EXECUTES it against the live page and RECORDS
it: every touched element becomes an object in the repo, every action becomes a
step in the flow YAML. Afterwards `maponce run` replays the flow deterministically
at 0 tokens - the recording is the one-time AI cost the whole design accepts.

Secrets are never shown to the model and never written to the flow: when Claude
targets a password/secret field, maponce injects the real value locally (from a
credential backend or a hidden prompt) and records only `cred:NAME`.
"""
from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

import yaml

from .credentials import ChainProvider, CredentialError, DictProvider, default_provider, mask
from .healer import _CANDIDATE_JS, _candidate_selector
from .metrics import Metrics
from .prompts import RECORD_SYSTEM, RECORD_TOOLS
from .repo import ObjectSpec, Repo

MODEL_DIGEST_LIMIT = 40  # interactive elements shown to the model per turn
MAX_TURNS = 40


# --------------------------------------------------------------------------- #
# Pure helpers (unit-tested offline, no browser or API needed)
# --------------------------------------------------------------------------- #

def _digest_for_model(candidates: list[dict]) -> list[dict]:
    """Trim the raw candidate scrape to what the model needs to navigate."""
    out = []
    for c in candidates[:MODEL_DIGEST_LIMIT]:
        if c.get("tag") == "label":
            continue
        out.append({
            "tag": c.get("tag", ""),
            "type": c.get("type", ""),
            "name": c.get("label") or c.get("aria") or c.get("placeholder") or c.get("text") or "",
            "text": (c.get("text") or "")[:60],
        })
    return out


def _best_candidate(candidates: list[dict], name: str) -> dict | None:
    """Fuzzy-match the model's accessible name against the live candidates."""
    if not name:
        return None
    want = name.lower()
    best, best_score = None, 0.0
    for c in candidates:
        for field in (c.get("label"), c.get("aria"), c.get("placeholder"),
                      c.get("text"), c.get("name"), c.get("id")):
            if not field:
                continue
            score = difflib.SequenceMatcher(None, want, str(field).lower()).ratio()
            if score > best_score:
                best, best_score = c, score
    return best if best_score >= 0.5 else None


def register_object(repo: Repo, object_key: str, role: str, name: str,
                    candidate: dict | None) -> str:
    """Add (or reuse) an object in the repo for a recorded interaction."""
    key = object_key.strip() or (name or "element").lower().replace(" ", "_")
    if key in repo.objects:
        return key
    selectors = []
    tag = ""
    text_hint = name
    if candidate:
        sel = _candidate_selector(candidate)
        if sel:
            selectors.append(sel)
        tag = candidate.get("tag", "")
        text_hint = (candidate.get("label") or candidate.get("placeholder")
                     or name or candidate.get("text") or "")[:60]
    repo.objects[key] = ObjectSpec(
        key=key, role=role, name=name, tag=tag,
        selectors=selectors, text_hint=text_hint,
        provenance={"created_by": "record"},
    )
    return key


def compile_fill_step(object_key: str, *, value: str | None = None,
                      secret: bool = False, cred_name: str | None = None) -> dict:
    """Build a `fill` flow step. Secret fields record a `cred:NAME` reference,
    never the literal value."""
    if secret:
        if not cred_name:
            raise ValueError("secret fill requires a credential name")
        return {"fill": {"object": object_key, "value": f"cred:{cred_name}"}}
    return {"fill": {"object": object_key, "value": "" if value is None else value}}


# --------------------------------------------------------------------------- #
# Credential prompting during recording
# --------------------------------------------------------------------------- #

class SecretPrompter:
    """Supplies (credential_name, real_value) for a secret field at record time.

    The real value is used only to drive the live page; it is never sent to the
    model and never written to the flow. If the named credential already exists
    in a backend, it is reused so nothing has to be re-typed.
    """

    def __init__(self, provider: ChainProvider | None = None, getpass_fn=None,
                 input_fn=input) -> None:
        self.provider = provider or default_provider()
        self.input_fn = input_fn
        if getpass_fn is None:
            import getpass
            getpass_fn = getpass.getpass
        self.getpass_fn = getpass_fn

    def secret(self, label: str) -> tuple[str, str]:
        name = self.input_fn(
            f"Credential name for the '{label}' field (e.g. ACME_PASSWORD): "
        ).strip()
        if not name:
            raise ValueError("a credential name is required for a secret field")
        existing = self.provider.get(name)
        if existing is not None:
            print(f"  using '{name}' from backend {self.provider.source_of(name)} "
                  f"({mask(existing)})")
            return name, existing
        value = self.getpass_fn(
            f"  Value for {name} (hidden; used locally, not written to the flow): "
        )
        if not value:
            raise ValueError("empty secret value")
        return name, value


class NonInteractiveSecretPrompter(SecretPrompter):
    """Secret prompter for non-interactive contexts (e.g. the MCP server), where
    there is no terminal to prompt on. The value must already exist in a backend
    under the field's UPPER_SNAKE name; otherwise recording fails with a clear
    error rather than blocking on input."""

    def secret(self, label: str) -> tuple[str, str]:
        from .mapper import _slug
        name = (_slug(label) or "secret").upper()
        value = self.provider.get(name)
        if value is None:
            raise CredentialError(
                f"secret '{name}' (for field '{label}') is not set in backends "
                f"{self.provider.describe()}; set it before recording, e.g. "
                f"`maponce creds set {name}` or export {name}=..."
            )
        return name, value


# --------------------------------------------------------------------------- #
# Live recorder (needs Playwright; the AI loop needs an Anthropic API key)
# --------------------------------------------------------------------------- #

class _Recorder:
    def __init__(self, page, repo: Repo, base_url: str, prompter: SecretPrompter):
        self.page = page
        self.repo = repo
        self.base_url = base_url
        self.prompter = prompter
        self.steps: list[dict] = [{"goto": "{base}"}]
        self.secrets: dict[str, str] = {}  # cred name -> value, for the verify pass only

    def digest(self) -> list[dict]:
        return _digest_for_model(self.page.evaluate(_CANDIDATE_JS))

    def _resolve(self, role: str, name: str):
        """Return (locator, candidate) for the element the model named, or (None, None)."""
        raw = self.page.evaluate(_CANDIDATE_JS)
        if role and name:
            try:
                loc = self.page.get_by_role(role, name=re.compile(re.escape(name), re.I))
                if loc.count() >= 1 and loc.first.is_visible():
                    return loc.first, _best_candidate(raw, name)
            except Exception:
                pass
        cand = _best_candidate(raw, name)
        if cand:
            sel = _candidate_selector(cand)
            if sel:
                loc = self.page.locator(sel)
                if loc.count() >= 1 and loc.first.is_visible():
                    return loc.first, cand
        return None, cand

    def _result(self, ok: bool, note: str) -> str:
        return json.dumps({"ok": ok, "note": note, "digest": self.digest()})

    def dispatch(self, tool: str, args: dict) -> tuple[str, bool]:
        try:
            if tool == "navigate":
                url = str(args["url"])
                self.page.goto(url)
                self.steps.append(
                    {"goto": "{base}" if url == self.base_url else url})
                return self._result(True, f"navigated to {url}"), False

            if tool == "observe":
                return self._result(True, "re-scanned page"), False

            if tool == "finish":
                return json.dumps({"ok": True, "summary": args.get("summary", "")}), True

            # element-targeting tools
            key = args["object_key"]
            role = args.get("role", "")
            name = args.get("name", "")
            loc, cand = self._resolve(role, name)
            if loc is None:
                return self._result(
                    False, f"could not find element '{name}' (role {role}); "
                           f"call observe and retry"), False
            obj_key = register_object(self.repo, key, role, name, cand)

            if tool == "fill":
                if args.get("is_secret"):
                    cred, value = self.prompter.secret(name or obj_key)
                    self.secrets[cred] = value  # kept in memory for verify; never written
                    loc.fill(value)
                    self.steps.append(
                        compile_fill_step(obj_key, secret=True, cred_name=cred))
                    return self._result(True, f"filled secret field (recorded as cred:{cred})"), False
                value = str(args.get("value", ""))
                loc.fill(value)
                self.steps.append(compile_fill_step(obj_key, value=value))
                return self._result(True, f"filled '{name}'"), False

            if tool == "click":
                loc.click()
                self.steps.append({"click": {"object": obj_key}})
                return self._result(True, f"clicked '{name}'"), False

            if tool == "assert_text":
                contains = str(args["contains"])
                text = loc.inner_text()
                matched = contains.lower() in text.lower()
                self.steps.append(
                    {"expect_text": {"object": obj_key, "contains": contains}})
                return self._result(
                    matched,
                    f"assert '{contains}' -> {'present' if matched else 'NOT present'} "
                    f"(saw: {text[:80]!r})"), False

            return self._result(False, f"unknown tool {tool}"), False
        except KeyError as e:
            return self._result(False, f"missing argument {e}"), False
        except Exception as e:  # keep the loop alive; report to the model
            return self._result(False, f"action error: {e}"), False


def _verify_flow(browser, repo: Repo, flow_path, base_url: str, provider) -> dict:
    """Replay the just-recorded flow on a FRESH browser context with AI healing
    OFF, to prove it reproduces deterministically (0 tokens). A fresh context
    means no carried-over login/session state, so the recorded steps have to
    re-establish everything themselves. Failures are reported, not raised."""
    from .runner import run_flow

    vm = Metrics()
    ctx = browser.new_context()
    vpage = ctx.new_page()
    try:
        err = None
        try:
            rec = run_flow(vpage, repo, flow_path, base_url=base_url,
                           allow_ai=False, metrics=vm, provider=provider)
            ok = bool(rec["ok"])
        except Exception as e:
            ok = False
            err = str(e)
        result = {
            "ok": ok,
            "steps": vm.steps,
            "heals": len(vm.heals),
            "ai_calls": vm.ai_calls,
            "tokens_used": vm.tokens_used,
        }
        if err:
            result["error"] = err
        return result
    finally:
        ctx.close()


def record_flow(goal: str, url: str, repo_path: str | Path = "repo.yaml",
                flow_path: str | Path = "flow.yaml", *, model: str | None = None,
                headed: bool = True, backends: list[str] | None = None,
                prompter: SecretPrompter | None = None, verify: bool = True,
                metrics: Metrics | None = None, max_turns: int = MAX_TURNS) -> dict:
    """Drive the browser with Claude to author a replayable flow + object repo,
    then (by default) verify it replays deterministically at 0 tokens.

    Returns a summary dict. Requires Playwright and (for the AI loop) an Anthropic
    API key; see `pip install 'maponce[ai,creds]'`.
    """
    from playwright.sync_api import sync_playwright

    from .mapper import DEFAULT_MODEL, _client, _record_usage

    model = model or DEFAULT_MODEL
    metrics = metrics or Metrics()
    provider = default_provider(backends)
    prompter = prompter or SecretPrompter(provider)
    client = _client()

    repo = Repo(path=repo_path, base_url=url)
    flow_name = Path(flow_path).stem
    verify_result = None

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not headed)
        page = browser.new_page()
        try:
            page.goto(url)
            rec = _Recorder(page, repo, url, prompter)
            messages = [{
                "role": "user",
                "content": (f"Goal: {goal}\nStarting URL: {url}\n\n"
                            "Current interactive elements:\n"
                            + json.dumps(rec.digest(), ensure_ascii=False)),
            }]
            finished = False
            for _ in range(max_turns):
                resp = client.messages.create(
                    model=model,
                    max_tokens=8000,
                    thinking={"type": "adaptive"},
                    system=[{"type": "text", "text": RECORD_SYSTEM,
                             "cache_control": {"type": "ephemeral"}}],
                    tools=RECORD_TOOLS,
                    messages=messages,
                )
                _record_usage(metrics, resp)
                messages.append({"role": "assistant", "content": resp.content})
                if resp.stop_reason != "tool_use":
                    break
                results = []
                for block in resp.content:
                    if block.type != "tool_use":
                        continue
                    content, done = rec.dispatch(block.name, block.input)
                    results.append({"type": "tool_result",
                                    "tool_use_id": block.id, "content": content})
                    finished = finished or done
                messages.append({"role": "user", "content": results})
                if finished:
                    break

            # Persist artifacts, then verify while the browser is still open.
            repo.save()
            flow = {"name": flow_name, "steps": rec.steps}
            if backends:
                flow["credentials"] = {"backends": backends}
            Path(flow_path).write_text(
                yaml.safe_dump(flow, sort_keys=False, allow_unicode=True), encoding="utf-8")

            if verify:
                # layer the just-used secrets over the backend chain (in-memory only)
                vprovider = ChainProvider([DictProvider(rec.secrets), *provider.providers])
                verify_result = _verify_flow(browser, repo, flow_path, url, vprovider)
        finally:
            browser.close()

    record = metrics.flush(flow_name, url, finished)
    summary = {
        "flow": str(flow_path),
        "repo": str(repo_path),
        "objects": len(repo.objects),
        "steps": len(rec.steps),
        "finished": finished,
        "tokens_used": record["tokens_used"],
    }
    if verify:
        summary["verified"] = verify_result
    return summary
