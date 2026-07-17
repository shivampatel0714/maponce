"""Credential housing: keep secrets out of flows, repos, and logs.

A flow references a credential by NAME, never by value:

    - fill: { object: password, value: "cred:ACME_PASSWORD" }

At RUNTIME the value is resolved from one of several backends, tried in order:

    env      os.environ[NAME]                     always available; also how
                                                   GitHub Actions secrets arrive
    windows  Windows Credential Manager (keyring)  optional: pip install 'maponce[creds]'

GitHub Secrets are a *storage* choice, not a separate runtime backend: in a
GitHub Actions job you map `secrets.NAME` into the environment, where the `env`
backend resolves them (see examples/github/run-flow.yml). `maponce creds set
NAME --backend github` pushes a secret to the repo via `gh` without maponce ever
persisting the value.

Design rules that make this safe:
  * secret VALUES never appear in the flow YAML or the object repo - only names;
  * secret VALUES are never logged - use mask() for any diagnostic output;
  * `keyring` and `gh` are OPTIONAL - the env backend needs no dependencies.
"""
from __future__ import annotations

import os
import subprocess
import sys
from typing import Protocol, runtime_checkable

CRED_PREFIX = "cred:"


class CredentialError(RuntimeError):
    """A referenced credential could not be resolved, stored, or looked up."""


def is_cred_ref(value: object) -> bool:
    """True if a flow value is a `cred:NAME` reference rather than a literal."""
    return isinstance(value, str) and value.startswith(CRED_PREFIX)


def cred_name(value: str) -> str:
    return value[len(CRED_PREFIX):].strip()


def mask(value: str | None) -> str:
    """Redact a secret for logs: signal length, reveal nothing usable."""
    if not value:
        return "<empty>"
    return f"***({len(value)} chars)"


# --------------------------------------------------------------------------- #
# Backends
# --------------------------------------------------------------------------- #

@runtime_checkable
class CredentialProvider(Protocol):
    name: str

    def available(self) -> bool: ...

    def get(self, key: str) -> str | None: ...


class EnvProvider:
    """Environment variables. Always available; the runtime surface for GitHub
    Actions secrets (which arrive as env vars mapped from `secrets.*`)."""

    name = "env"

    def __init__(self, prefix: str = "") -> None:
        self.prefix = prefix

    def available(self) -> bool:
        return True

    def get(self, key: str) -> str | None:
        return os.environ.get(self.prefix + key)


class WindowsCredentialProvider:
    """Windows Credential Manager via the `keyring` library (WinVault backend).

    Credentials live under a single service name ("maponce") keyed by NAME, so
    the OS vault - not maponce - holds the encrypted value at rest."""

    name = "windows"

    def __init__(self, service: str = "maponce") -> None:
        self.service = service

    @staticmethod
    def _keyring():
        try:
            import keyring  # optional dependency
            return keyring
        except Exception:
            return None

    def available(self) -> bool:
        return sys.platform == "win32" and self._keyring() is not None

    def get(self, key: str) -> str | None:
        kr = self._keyring()
        if kr is None:
            return None
        try:
            return kr.get_password(self.service, key)
        except Exception:
            return None

    def set(self, key: str, value: str) -> None:
        kr = self._keyring()
        if kr is None:
            raise CredentialError(
                "keyring is not installed - run: pip install 'maponce[creds]'"
            )
        kr.set_password(self.service, key, value)

    def delete(self, key: str) -> None:
        kr = self._keyring()
        if kr is None:
            raise CredentialError(
                "keyring is not installed - run: pip install 'maponce[creds]'"
            )
        try:
            kr.delete_password(self.service, key)
        except Exception as e:
            raise CredentialError(f"no stored credential named '{key}'") from e


class DictProvider:
    """In-memory credentials. Used to carry the values a recording just used into
    its verify pass, so verification reproduces without persisting any secret to
    a backend. Not part of the named-backend registry."""

    name = "memory"

    def __init__(self, data: dict[str, str] | None = None) -> None:
        self.data = dict(data or {})

    def available(self) -> bool:
        return True

    def get(self, key: str) -> str | None:
        return self.data.get(key)


class ChainProvider:
    """Resolve a key from the first backend that has it. Unavailable backends
    (e.g. `windows` off-Windows or without keyring) are dropped silently."""

    def __init__(self, providers: list[CredentialProvider]) -> None:
        self.providers = [p for p in providers if p.available()]

    def get(self, key: str) -> str | None:
        for p in self.providers:
            value = p.get(key)
            if value is not None:
                return value
        return None

    def source_of(self, key: str) -> str | None:
        for p in self.providers:
            if p.get(key) is not None:
                return p.name
        return None

    def describe(self) -> str:
        return " -> ".join(p.name for p in self.providers) or "(no backends)"


_BACKENDS = {
    "env": EnvProvider,
    "windows": WindowsCredentialProvider,
}


def default_provider(backends: list[str] | None = None) -> ChainProvider:
    """Build the resolution chain. Order of precedence, highest first:

    1. explicit `backends` argument (from a flow's `credentials.backends`),
    2. the MAPONCE_CRED_BACKENDS env var (comma-separated),
    3. platform default: ["env", "windows"] on Windows, ["env"] elsewhere.
    """
    if backends is None:
        env = os.environ.get("MAPONCE_CRED_BACKENDS")
        if env:
            backends = [b.strip() for b in env.split(",") if b.strip()]
        else:
            backends = ["env", "windows"] if sys.platform == "win32" else ["env"]
    providers: list[CredentialProvider] = []
    for b in backends:
        factory = _BACKENDS.get(b)
        if factory is None:
            raise CredentialError(
                f"unknown credential backend '{b}'. Known: {', '.join(_BACKENDS)}"
            )
        providers.append(factory())
    return ChainProvider(providers)


# --------------------------------------------------------------------------- #
# Resolution (used by the flow runner)
# --------------------------------------------------------------------------- #

def resolve_value(value: object, provider: ChainProvider | None = None) -> str:
    """Resolve a flow step's value: pass literals through, expand `cred:NAME`."""
    if not is_cred_ref(value):
        return str(value)
    provider = provider or default_provider()
    name = cred_name(value)  # type: ignore[arg-type]
    resolved = provider.get(name)
    if resolved is None:
        raise CredentialError(
            f"credential '{name}' not found (backends tried: {provider.describe()}). "
            f"Store it with `maponce creds set {name}`, or set {name} in the "
            f"environment / as a GitHub Actions secret."
        )
    return resolved


# --------------------------------------------------------------------------- #
# Storage helpers (used by the CLI) - maponce never persists the value itself
# --------------------------------------------------------------------------- #

def set_github_secret(name: str, value: str, repo: str | None = None) -> None:
    """Store a secret in GitHub via `gh secret set`, feeding the value over stdin
    so it never lands in argv or a temp file. Requires an authenticated GitHub
    CLI. maponce does not keep the value."""
    cmd = ["gh", "secret", "set", name]
    if repo:
        cmd += ["--repo", repo]
    try:
        subprocess.run(cmd, input=value, text=True, check=True)
    except FileNotFoundError as e:
        raise CredentialError(
            "GitHub CLI 'gh' not found. Install it and run `gh auth login` first."
        ) from e
    except subprocess.CalledProcessError as e:
        raise CredentialError(
            f"`gh secret set {name}` failed (exit {e.returncode})."
        ) from e


def store_credential(name: str, backend: str, *, repo: str | None = None,
                     value: str | None = None, getpass_fn=None) -> str:
    """Prompt for (or accept) a secret and store it in the chosen backend.

    Returns a human-readable confirmation. The value is never returned or logged.
    `getpass_fn` is injectable so callers/tests keep the plaintext out of argv.
    """
    if value is None:
        if getpass_fn is None:
            import getpass
            getpass_fn = getpass.getpass
        value = getpass_fn(f"Value for {name} (input hidden): ")
    if not value:
        raise CredentialError("empty value - nothing stored")

    if backend == "windows":
        WindowsCredentialProvider().set(name, value)
        return f"stored '{name}' in Windows Credential Manager (service 'maponce')"
    if backend == "github":
        set_github_secret(name, value, repo=repo)
        where = f"repo {repo}" if repo else "the current repo"
        return f"stored '{name}' as a GitHub Actions secret in {where}"
    if backend == "env":
        raise CredentialError(
            "the env backend is read-only here - set it in your shell instead: "
            f"$env:{name}='...' (PowerShell) or export {name}=... (bash)"
        )
    raise CredentialError(
        f"cannot store to backend '{backend}'. Use 'windows' or 'github'."
    )
