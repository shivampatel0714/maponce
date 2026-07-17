"""Record's verify pass: replay a recorded flow on a fresh browser context with
AI healing OFF, proving it reproduces deterministically at 0 tokens. Exercised
without the record AI loop by mapping the demo directly and verifying the
bundled flow (the verify machinery is what's under test, not the LLM author).
"""
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from maponce.credentials import ChainProvider, DictProvider
from maponce.mapper import build_repo
from maponce.record import _verify_flow

ROOT = Path(__file__).resolve().parents[1]
V1 = (ROOT / "examples/demo_site/v1/index.html").as_uri()
FLOW = ROOT / "examples/login_flow.yaml"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        yield b
        b.close()


def _repo(browser, tmp_path):
    page = browser.new_page()
    page.goto(V1)
    repo = build_repo(page, tmp_path / "repo.yaml", base_url=V1)
    page.close()
    return repo


def test_verify_reproduces_deterministically(browser, tmp_path):
    repo = _repo(browser, tmp_path)
    # in-memory secret, exactly as a recording carries a hidden-prompt value
    # into its verify pass without persisting it anywhere
    provider = ChainProvider([DictProvider({"ACME_PASSWORD": "demo"})])
    result = _verify_flow(browser, repo, FLOW, V1, provider)
    assert result["ok"] is True
    assert result["ai_calls"] == 0
    assert result["tokens_used"] == 0
    assert "error" not in result


def test_verify_reports_failure_without_raising(browser, tmp_path):
    repo = _repo(browser, tmp_path)
    # no secret available -> the password fill fails -> reported, not raised
    provider = ChainProvider([DictProvider({})])
    result = _verify_flow(browser, repo, FLOW, V1, provider)
    assert result["ok"] is False
    assert "error" in result
