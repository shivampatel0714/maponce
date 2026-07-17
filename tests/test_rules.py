"""Control-flow / business rules in a flow: for_each, if/then, {var}
interpolation, and the `run:` Python escape hatch - all deterministic (0 tokens).
"""
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from maponce.mapper import build_repo
from maponce.runner import run_flow

ROOT = Path(__file__).resolve().parents[1]
V1 = (ROOT / "examples/demo_site/v1/index.html").as_uri()
RULES = ROOT / "examples/rules_flow.yaml"


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        yield browser.new_page()
        browser.close()


@pytest.fixture(autouse=True)
def _demo_credential(monkeypatch):
    monkeypatch.setenv("ACME_PASSWORD", "demo")
    monkeypatch.setenv("MAPONCE_CRED_BACKENDS", "env")


def test_for_each_if_and_interpolation(page, tmp_path):
    page.goto(V1)
    repo = build_repo(page, tmp_path / "repo.yaml", base_url=V1)
    record = run_flow(page, repo, RULES, base_url=V1, allow_ai=False)
    assert record["ok"] is True
    assert record["ai_calls"] == 0
    # login (4) + for_each 2x(fill+click+expect=3)=6 + if-cond(1) + then expect(1)
    assert record["steps"] >= 12


def test_run_escape_hatch(page, tmp_path, monkeypatch):
    hooks = tmp_path / "myhooks.py"
    hooks.write_text(
        "seen = []\n"
        "def note(page, ctx):\n"
        "    seen.append((ctx.get('p') or {}).get('who'))\n")
    monkeypatch.syspath_prepend(str(tmp_path))

    flow = tmp_path / "hook_flow.yaml"
    flow.write_text(
        "name: hook\n"
        "data: { people: [ { who: alice } ] }\n"
        "steps:\n"
        "  - goto: \"{base}\"\n"
        "  - for_each: { data: people, as: p }\n"
        "    do:\n"
        "      - run: myhooks.note\n"
    )
    page.goto(V1)
    repo = build_repo(page, tmp_path / "repo.yaml", base_url=V1)
    record = run_flow(page, repo, flow, base_url=V1, allow_ai=False)
    assert record["ok"] is True

    import myhooks
    assert myhooks.seen == ["alice"]  # the loop binding reached the Python hook
