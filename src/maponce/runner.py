"""Deterministic flow runner: executes a YAML flow against the object repo,
healing selectors on the way and persisting successful heals back to the repo.

Beyond linear steps (goto / fill / click / expect_text) the runner supports a
small, deterministic control-flow vocabulary - if/then/else, for_each/do, {var}
interpolation, and a `run:` escape hatch to Python - so an AI-authored recording
can carry real business rules while the runtime stays code, not tokens.
"""
from __future__ import annotations

import importlib
import re
from pathlib import Path

import yaml

from .credentials import default_provider, is_cred_ref, resolve_value
from .healer import resolve
from .metrics import Metrics
from .repo import Repo

_VAR_RE = re.compile(r"\{([a-zA-Z0-9_.]+)\}")


def _ai_client_or_none(allow_ai: bool):
    if not allow_ai:
        return None
    try:
        import anthropic
        return anthropic.Anthropic()
    except Exception:
        return None  # AI rung simply unavailable; deterministic rungs still run


def _call_python(spec, page, bindings) -> None:
    """`run: module.func` escape hatch - calls func(page, context) for logic the
    declarative steps don't cover ("fall back to code"). Runs whatever the flow
    names, so only run trusted flows."""
    mod_name, _, func_name = str(spec).replace(":", ".").rpartition(".")
    if not mod_name or not func_name:
        raise ValueError(f"run step needs 'module.func', got: {spec!r}")
    fn = getattr(importlib.import_module(mod_name), func_name)
    fn(page, dict(bindings))


def run_flow(page, repo: Repo, flow_path: str | Path, base_url: str | None = None,
             allow_ai: bool = True, metrics: Metrics | None = None,
             provider=None) -> dict:
    flow = yaml.safe_load(Path(flow_path).read_text(encoding="utf-8"))
    base = base_url or repo.base_url
    metrics = metrics or Metrics()
    ai_client = _ai_client_or_none(allow_ai)
    creds = provider or default_provider((flow.get("credentials") or {}).get("backends"))
    data = flow.get("data") or {}
    dirty = {"repo": False}

    def target(key: str):
        res = resolve(page, repo.objects[key], ai_client=ai_client, metrics=metrics)
        metrics.add_step(res.rung)
        if res.healed:
            metrics.add_heal(key, res.rung, res.new_selector)
            repo.record_heal(key, res.rung, res.new_selector)
            dirty["repo"] = True
        return res.locator

    def present(key: str):
        """Deterministic existence check for conditions - never spends AI tokens."""
        try:
            res = resolve(page, repo.objects[key], ai_client=None, metrics=metrics)
        except LookupError:
            return None
        metrics.add_step(res.rung)
        return res.locator

    def interp(value, bindings: dict) -> str:
        s = str(value)
        if "{" not in s:
            return s
        s = s.replace("{base}", base)

        def sub(m):
            key = m.group(1)
            if "." in key:
                var, field = key.split(".", 1)
                obj = bindings.get(var)
                if isinstance(obj, dict) and field in obj:
                    return str(obj[field])
                return m.group(0)
            return str(bindings.get(key, m.group(0)))

        return _VAR_RE.sub(sub, s)

    def eval_cond(spec: dict, bindings: dict) -> bool:
        loc = present(spec["object"])
        if "exists" in spec:
            return (loc is not None) == bool(spec["exists"])
        if "contains" in spec:
            if loc is None:
                return False
            return interp(spec["contains"], bindings).lower() in loc.inner_text().lower()
        return loc is not None

    def run_steps(steps, bindings: dict) -> None:
        for step in steps or []:
            run_step(step, bindings)

    def run_step(step: dict, bindings: dict) -> None:
        if "goto" in step:
            page.goto(interp(step["goto"], bindings))
        elif "fill" in step:
            raw = step["fill"]["value"]
            value = resolve_value(raw, creds) if is_cred_ref(raw) else interp(raw, bindings)
            target(step["fill"]["object"]).fill(value)
        elif "click" in step:
            target(step["click"]["object"]).click()
        elif "expect_text" in step:
            loc = target(step["expect_text"]["object"])
            text = loc.inner_text()
            needle = interp(step["expect_text"]["contains"], bindings)
            if needle.lower() not in text.lower():
                raise AssertionError(
                    f"expect_text failed for '{step['expect_text']['object']}': "
                    f"wanted '{needle}' in '{text[:120]}'")
        elif "if" in step:
            branch = "then" if eval_cond(step["if"], bindings) else "else"
            run_steps(step.get(branch, []), bindings)
        elif "for_each" in step:
            spec = step["for_each"]
            dref = spec.get("data")
            rows = data.get(dref, []) if isinstance(dref, str) else (dref or [])
            var = spec.get("as", "row")
            for row in rows:
                run_steps(step.get("do", []), {**bindings, var: row})
        elif "run" in step:
            _call_python(step["run"], page, bindings)
        else:
            raise ValueError(f"unknown step: {step}")

    ok = True
    try:
        run_steps(flow.get("steps", []), {})
    except Exception:
        ok = False
        raise
    finally:
        if dirty["repo"]:
            repo.save()
        record = metrics.flush(flow.get("name", Path(flow_path).stem), page.url, ok)
    return record
