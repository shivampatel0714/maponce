"""End-to-end healing tests against the bundled demo site (no API key needed).

v1 -> map heuristically, run flow: every step resolves on the stored-selector
rung (0 tokens). Point the same repo at v2 (renamed ids, dropped testids,
restructured DOM): every broken selector heals through the deterministic
rungs, the flow still passes, and heals are persisted back to the repo.
"""
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from maponce.mapper import build_repo
from maponce.metrics import Metrics
from maponce.repo import Repo
from maponce.runner import run_flow

ROOT = Path(__file__).resolve().parents[1]
V1 = (ROOT / "examples/demo_site/v1/index.html").as_uri()
V2 = (ROOT / "examples/demo_site/v2/index.html").as_uri()
FLOW = ROOT / "examples/login_flow.yaml"


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        yield page
        browser.close()


@pytest.fixture(autouse=True)
def _demo_credential(monkeypatch):
    # login_flow.yaml references cred:ACME_PASSWORD; the demo site accepts any
    # password, so we supply one via the env backend to exercise resolution.
    monkeypatch.setenv("ACME_PASSWORD", "secret123")
    monkeypatch.setenv("MAPONCE_CRED_BACKENDS", "env")


def test_map_and_deterministic_replay_on_v1(page, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("v1")
    page.goto(V1)
    repo = build_repo(page, tmp / "repo.yaml", base_url=V1)
    for key in ("username", "password", "sign_in", "welcome", "search_box",
                "search_btn", "results"):
        assert key in repo.objects, f"mapper missed '{key}'"

    metrics = Metrics(tmp / "metrics.jsonl")
    record = run_flow(page, repo, FLOW, allow_ai=False, metrics=metrics)
    assert record["ok"]
    assert record["heals"] == []          # v1: pure selector rung
    assert record["ai_calls"] == 0
    assert record["deterministic_steps"] == record["steps"]


def test_selectors_heal_on_v2_without_ai(page, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("v2")
    page.goto(V1)
    repo = build_repo(page, tmp / "repo.yaml", base_url=V1)

    metrics = Metrics(tmp / "metrics.jsonl")
    record = run_flow(page, repo, FLOW, base_url=V2, allow_ai=False, metrics=metrics)
    assert record["ok"], "flow should pass on v2 via healing"
    assert record["ai_calls"] == 0, "healing must be deterministic here"
    healed = {h["object"] for h in record["heals"]}
    assert {"username", "password", "sign_in"} <= healed
    assert record["est_tokens_avoided"] > 0

    # Heals persist: fuzzy-promoted selectors are written back with provenance
    reloaded = Repo.load(tmp / "repo.yaml")
    assert any("heals" in o.provenance for o in reloaded.objects.values())


def test_unresolvable_object_raises(page, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("miss")
    page.goto(V1)
    repo = build_repo(page, tmp / "repo.yaml", base_url=V1)
    from maponce.healer import resolve
    from maponce.repo import ObjectSpec
    ghost = ObjectSpec(key="ghost", role="button", name="Nonexistent Wombat",
                       tag="button", selectors=["#no-such-thing"])
    with pytest.raises(LookupError):
        resolve(page, ghost, ai_client=None)
