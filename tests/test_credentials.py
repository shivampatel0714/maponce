"""Credential resolution: env/chain backends, cred: references, masking.

Fully offline - no browser, no API key, no keyring backend required.
"""
import pytest

from maponce.credentials import (
    ChainProvider,
    CredentialError,
    DictProvider,
    EnvProvider,
    cred_name,
    default_provider,
    is_cred_ref,
    mask,
    resolve_value,
)


def test_cred_ref_parsing():
    assert is_cred_ref("cred:ACME_PASSWORD")
    assert not is_cred_ref("literal-value")
    assert not is_cred_ref(123)
    assert cred_name("cred:  ACME_PASSWORD  ") == "ACME_PASSWORD"


def test_mask_reveals_nothing():
    assert mask("hunter2") == "***(7 chars)"
    assert mask("") == "<empty>"
    assert "hunter2" not in mask("hunter2")


def test_env_provider_hit_and_miss(monkeypatch):
    monkeypatch.setenv("ACME_PASSWORD", "s3cret")
    p = EnvProvider()
    assert p.available()
    assert p.get("ACME_PASSWORD") == "s3cret"
    assert p.get("MISSING") is None


def test_chain_first_hit_wins():
    class Fake:
        name = "fake"

        def __init__(self, data):
            self.data = data

        def available(self):
            return True

        def get(self, key):
            return self.data.get(key)

    chain = ChainProvider([Fake({"A": "1"}), Fake({"A": "2", "B": "3"})])
    assert chain.get("A") == "1"          # earlier backend wins
    assert chain.get("B") == "3"          # falls through
    assert chain.get("C") is None
    assert chain.source_of("B") == "fake"


def test_unavailable_backends_are_dropped():
    class Off:
        name = "off"

        def available(self):
            return False

        def get(self, key):
            raise AssertionError("must never be queried")

    chain = ChainProvider([Off()])
    assert chain.get("anything") is None
    assert chain.describe() == "(no backends)"


def test_resolve_value_literal_passthrough(monkeypatch):
    monkeypatch.delenv("NOPE", raising=False)
    assert resolve_value("just-a-value") == "just-a-value"
    assert resolve_value(42) == "42"


def test_resolve_value_expands_cred(monkeypatch):
    monkeypatch.setenv("ACME_PASSWORD", "resolved!")
    assert resolve_value("cred:ACME_PASSWORD", default_provider(["env"])) == "resolved!"


def test_resolve_value_missing_raises():
    provider = default_provider(["env"])
    with pytest.raises(CredentialError) as exc:
        resolve_value("cred:DEFINITELY_MISSING_XYZ", provider)
    assert "DEFINITELY_MISSING_XYZ" in str(exc.value)


def test_unknown_backend_raises():
    with pytest.raises(CredentialError):
        default_provider(["not-a-backend"])


def test_dict_provider_layers_first(monkeypatch):
    monkeypatch.setenv("A", "from-env")
    mem = DictProvider({"A": "from-memory"})
    assert mem.available() and mem.get("A") == "from-memory" and mem.get("Z") is None
    # in a chain, the in-memory layer wins over env (used by record's verify pass)
    chain = ChainProvider([mem, EnvProvider()])
    assert chain.get("A") == "from-memory"
