"""Record-mode pure helpers: object registration, step compilation, and the
secret-prompter contract. No browser and no API key needed - the live tool-use
loop is exercised manually (it needs Playwright + an Anthropic key).
"""
import pytest

from maponce.credentials import ChainProvider, EnvProvider
from maponce.record import (
    SecretPrompter,
    _best_candidate,
    _digest_for_model,
    compile_fill_step,
    register_object,
)
from maponce.repo import Repo


def test_compile_fill_step_literal_vs_secret():
    assert compile_fill_step("search", value="playwright") == {
        "fill": {"object": "search", "value": "playwright"}
    }
    assert compile_fill_step("password", secret=True, cred_name="ACME_PASSWORD") == {
        "fill": {"object": "password", "value": "cred:ACME_PASSWORD"}
    }


def test_secret_step_never_embeds_a_value():
    step = compile_fill_step("password", secret=True, cred_name="ACME_PASSWORD")
    assert step["fill"]["value"].startswith("cred:")
    with pytest.raises(ValueError):
        compile_fill_step("password", secret=True)  # missing cred name


def test_register_object_builds_stable_selector(tmp_path):
    repo = Repo(path=tmp_path / "repo.yaml", base_url="http://x")
    cand = {"tag": "input", "id": "user-email", "label": "Username", "type": "text"}
    key = register_object(repo, "username", "textbox", "Username", cand)
    assert key == "username"
    spec = repo.objects["username"]
    assert spec.selectors == ["#user-email"]
    assert spec.provenance["created_by"] == "record"
    # re-registering the same key is idempotent
    assert register_object(repo, "username", "textbox", "Username", cand) == "username"
    assert len(repo.objects) == 1


def test_best_candidate_fuzzy_match():
    cands = [
        {"label": "Username", "tag": "input"},
        {"label": "Password", "tag": "input"},
        {"text": "Sign in", "tag": "button"},
    ]
    assert _best_candidate(cands, "Password")["label"] == "Password"
    assert _best_candidate(cands, "totally unrelated zzz") is None


def test_digest_trims_and_drops_labels():
    raw = [
        {"tag": "label", "text": "ignored"},
        {"tag": "input", "aria": "Search orders", "text": ""},
    ]
    digest = _digest_for_model(raw)
    assert len(digest) == 1
    assert digest[0]["name"] == "Search orders"
    assert "html" not in digest[0]


def test_secret_prompter_reuses_existing_backend_value(monkeypatch):
    monkeypatch.setenv("ACME_PASSWORD", "from-env")
    provider = ChainProvider([EnvProvider()])
    # name supplied via input_fn; value pulled from env, getpass never called
    prompter = SecretPrompter(
        provider,
        getpass_fn=lambda *a, **k: pytest.fail("should not prompt when backend has it"),
        input_fn=lambda *a, **k: "ACME_PASSWORD",
    )
    name, value = prompter.secret("Password")
    assert name == "ACME_PASSWORD"
    assert value == "from-env"


def test_secret_prompter_falls_back_to_hidden_prompt(monkeypatch):
    monkeypatch.delenv("NEW_SECRET", raising=False)
    provider = ChainProvider([EnvProvider()])
    prompter = SecretPrompter(
        provider,
        getpass_fn=lambda *a, **k: "typed-secret",
        input_fn=lambda *a, **k: "NEW_SECRET",
    )
    name, value = prompter.secret("Password")
    assert (name, value) == ("NEW_SECRET", "typed-secret")
