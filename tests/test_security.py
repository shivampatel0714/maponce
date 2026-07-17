"""Security invariant: a filled secret field's value must never appear in the
model-facing page digest. Record mode sends that digest to Claude, so a leak
here would break the "secrets are never shown to the model" guarantee.
"""
import json
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from maponce.healer import _CANDIDATE_JS
from maponce.record import _digest_for_model

ROOT = Path(__file__).resolve().parents[1]
V1 = (ROOT / "examples/demo_site/v1/index.html").as_uri()
SECRET = "hunter2-do-not-leak-9If3xQ"


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        pg = browser.new_page()
        yield pg
        browser.close()


def test_password_value_absent_from_page_digest(page):
    page.goto(V1)
    page.fill("#password", SECRET)
    assert page.input_value("#password") == SECRET  # sanity: field really filled

    raw = page.evaluate(_CANDIDATE_JS)
    model_facing = json.dumps(raw) + json.dumps(_digest_for_model(raw))
    assert SECRET not in model_facing, "secret value leaked into the page digest"
