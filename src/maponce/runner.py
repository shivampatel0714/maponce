"""Deterministic flow runner: executes a YAML flow against the object repo,
healing selectors on the way and persisting successful heals back to the repo."""
from __future__ import annotations

from pathlib import Path

import yaml

from .credentials import default_provider, resolve_value
from .healer import resolve
from .metrics import Metrics
from .repo import Repo


def _ai_client_or_none(allow_ai: bool):
    if not allow_ai:
        return None
    try:
        import anthropic
        return anthropic.Anthropic()
    except Exception:
        return None  # AI rung simply unavailable; deterministic rungs still run


def run_flow(page, repo: Repo, flow_path: str | Path, base_url: str | None = None,
             allow_ai: bool = True, metrics: Metrics | None = None,
             provider=None) -> dict:
    flow = yaml.safe_load(Path(flow_path).read_text(encoding="utf-8"))
    base = base_url or repo.base_url
    metrics = metrics or Metrics()
    ai_client = _ai_client_or_none(allow_ai)
    creds = provider or default_provider((flow.get("credentials") or {}).get("backends"))
    repo_dirty = False

    def target(key: str):
        nonlocal repo_dirty
        res = resolve(page, repo.objects[key], ai_client=ai_client, metrics=metrics)
        metrics.add_step(res.rung)
        if res.healed:
            metrics.add_heal(key, res.rung, res.new_selector)
            repo.record_heal(key, res.rung, res.new_selector)
            repo_dirty = True
        return res.locator

    ok = True
    try:
        for step in flow.get("steps", []):
            if "goto" in step:
                page.goto(str(step["goto"]).replace("{base}", base))
            elif "fill" in step:
                value = resolve_value(step["fill"]["value"], creds)  # expands cred:NAME
                target(step["fill"]["object"]).fill(value)
            elif "click" in step:
                target(step["click"]["object"]).click()
            elif "expect_text" in step:
                loc = target(step["expect_text"]["object"])
                text = loc.inner_text()
                needle = str(step["expect_text"]["contains"])
                if needle.lower() not in text.lower():
                    raise AssertionError(
                        f"expect_text failed for '{step['expect_text']['object']}': "
                        f"wanted '{needle}' in '{text[:120]}'"
                    )
            else:
                raise ValueError(f"unknown step: {step}")
    except Exception:
        ok = False
        raise
    finally:
        if repo_dirty:
            repo.save()
        record = metrics.flush(flow.get("name", Path(flow_path).stem), page.url, ok)
    return record
