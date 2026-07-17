"""Page mapping: build the object repository from a live page.

Two backends:
  - heuristic (default): pure DOM scan, zero tokens, works offline
  - ai: Claude (claude-opus-4-8) turns the same DOM digest into a curated repo

The AI backend follows Anthropic best practice: stable system prompt with
prompt caching (cache_control), volatile page digest in the user turn,
structured output via output_config json_schema, adaptive thinking.
"""
from __future__ import annotations

import json
import os
import re

from .healer import _CANDIDATE_JS, _candidate_selector
from .prompts import HEAL_SCHEMA, HEAL_SYSTEM, MAP_SCHEMA, MAP_SYSTEM
from .repo import ObjectSpec, Repo

DEFAULT_MODEL = os.environ.get("MAPONCE_MODEL", "claude-opus-4-8")


# --------------------------------------------------------------------------- #
# Heuristic backend (no API key required)
# --------------------------------------------------------------------------- #

def _slug(*parts: str) -> str:
    text = next((p for p in parts if p), "element")
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return s[:40] or "element"


def _role_for(c: dict) -> str:
    tag, typ = c.get("tag", ""), c.get("type", "")
    if tag == "button" or typ in ("submit", "button"):
        return "button"
    if tag == "a":
        return "link"
    if tag == "select":
        return "combobox"
    if tag in ("input", "textarea"):
        return "textbox"
    if tag in ("h1", "h2", "h3"):
        return "heading"
    return ""


def heuristic_map(page) -> list[ObjectSpec]:
    specs: dict[str, ObjectSpec] = {}
    for c in page.evaluate(_CANDIDATE_JS):
        if c["tag"] == "label":
            continue
        sel = _candidate_selector(c)
        if not sel:
            continue
        name = c.get("label") or c.get("aria") or c.get("placeholder") or c.get("text") or c.get("id")
        key = _slug(c.get("testid"), c.get("id"), c.get("label"), c.get("aria"),
                    c.get("placeholder"), c.get("text"))
        if key in specs:
            continue
        specs[key] = ObjectSpec(
            key=key,
            role=_role_for(c),
            name=(name or "")[:60],
            tag=c["tag"],
            selectors=[sel],
            text_hint=(c.get("label") or c.get("placeholder") or c.get("text") or "")[:60],
            provenance={"created_by": "heuristic"},
        )
    return list(specs.values())


# --------------------------------------------------------------------------- #
# AI backend (Claude) - optional
# --------------------------------------------------------------------------- #

def _client():
    try:
        import anthropic
    except ImportError as e:
        raise RuntimeError(
            "AI mode needs the anthropic package: pip install 'maponce[ai]'"
        ) from e
    return anthropic.Anthropic()  # resolves ANTHROPIC_API_KEY / ant auth profile


def _record_usage(metrics, response) -> None:
    if metrics is not None:
        u = response.usage
        metrics.add_ai_call(
            input_tokens=u.input_tokens,
            output_tokens=u.output_tokens,
            cache_read=getattr(u, "cache_read_input_tokens", 0) or 0,
            cache_write=getattr(u, "cache_creation_input_tokens", 0) or 0,
        )


def ai_map(page, metrics=None) -> list[ObjectSpec]:
    """Have Claude curate the object repository from the DOM digest."""
    client = _client()
    digest = page.evaluate(_CANDIDATE_JS)
    response = client.messages.create(
        model=DEFAULT_MODEL,
        max_tokens=16000,
        thinking={"type": "adaptive"},
        system=[{"type": "text", "text": MAP_SYSTEM,
                 "cache_control": {"type": "ephemeral"}}],
        output_config={"format": {"type": "json_schema", "schema": MAP_SCHEMA}},
        messages=[{
            "role": "user",
            "content": "Interactive-element digest of the page:\n"
                       + json.dumps(digest, ensure_ascii=False),
        }],
    )
    _record_usage(metrics, response)
    text = next(b.text for b in response.content if b.type == "text")
    data = json.loads(text)
    specs = []
    for o in data.get("objects", []):
        specs.append(ObjectSpec(
            key=o["key"], role=o["role"], name=o["name"], tag=o["tag"],
            selectors=o["selectors"], text_hint=o["text_hint"],
            provenance={"created_by": "ai", "model": DEFAULT_MODEL},
        ))
    return specs


def ai_pick_candidate(client, spec: ObjectSpec, candidates: list[dict], metrics=None):
    """Healing rung 4: ask Claude which shortlisted candidate matches the object."""
    payload = {
        "object": {"key": spec.key, "role": spec.role, "name": spec.name,
                   "tag": spec.tag, "text_hint": spec.text_hint},
        "candidates": [
            {k: c[k] for k in ("idx", "tag", "type", "id", "name", "testid",
                               "placeholder", "aria", "label", "text")}
            for c in candidates
        ],
    }
    response = client.messages.create(
        model=DEFAULT_MODEL,
        max_tokens=2000,
        thinking={"type": "adaptive"},
        system=[{"type": "text", "text": HEAL_SYSTEM,
                 "cache_control": {"type": "ephemeral"}}],
        output_config={"format": {"type": "json_schema", "schema": HEAL_SCHEMA}},
        messages=[{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
    )
    _record_usage(metrics, response)
    text = next(b.text for b in response.content if b.type == "text")
    idx = json.loads(text).get("candidate_idx")
    if idx is None:
        return None
    return next((c for c in candidates if c["idx"] == idx), None)


def build_repo(page, path, base_url: str, use_ai: bool = False, metrics=None) -> Repo:
    specs = ai_map(page, metrics=metrics) if use_ai else heuristic_map(page)
    repo = Repo(path=path, base_url=base_url)
    for s in specs:
        repo.objects[s.key] = s
    repo.save()
    return repo
