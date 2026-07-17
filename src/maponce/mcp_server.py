"""maponce as an MCP server: expose map / record / run / stats as tools any
MCP client (Claude Desktop, an agent framework, ...) can call over the Model
Context Protocol.

This makes maponce's thesis reusable tooling: an agent records or maps an
automation ONCE (paying tokens), then replays it deterministically at zero token
cost - all behind standard MCP tool calls, so it drops into any MCP host.

Run:       maponce-mcp            (stdio transport)
Install:   pip install 'maponce[mcp]'   (add 'ai' for record mode)

Design note: Playwright's sync API refuses to run inside a running asyncio loop,
and FastMCP invokes sync tools on the loop thread - so every browser call hops to
a worker thread (see `_in_thread`) that has no event loop of its own.
"""
from __future__ import annotations

import concurrent.futures
import json

from .credentials import default_provider
from .mapper import build_repo
from .metrics import Metrics
from .metrics import stats as _stats_fn
from .repo import Repo
from .runner import run_flow as _run_flow_fn

SERVER_NAME = "maponce"


def _in_thread(fn, *args, **kwargs):
    """Run blocking browser work off the event-loop thread so Playwright's sync
    API never sees a running asyncio loop."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(fn, *args, **kwargs).result()


# --------------------------------------------------------------------------- #
# Tool implementations - plain functions, importable without the mcp SDK
# --------------------------------------------------------------------------- #

def _map_impl(url: str, out: str, use_ai: bool) -> dict:
    from playwright.sync_api import sync_playwright
    metrics = Metrics()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        try:
            page.goto(url)
            repo = build_repo(page, out, base_url=url, use_ai=use_ai, metrics=metrics)
        finally:
            browser.close()
    return {"repo": out, "objects": len(repo.objects), "tokens_used": metrics.tokens_used}


def _run_impl(flow: str, repo_path: str, base, allow_ai: bool) -> dict:
    from playwright.sync_api import sync_playwright
    repo = Repo.load(repo_path)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        try:
            return _run_flow_fn(page, repo, flow, base_url=base, allow_ai=allow_ai)
        finally:
            browser.close()


def _record_impl(goal, url, repo_path, flow_path, backends):
    from .record import NonInteractiveSecretPrompter, record_flow
    prompter = NonInteractiveSecretPrompter(default_provider(backends))
    return record_flow(goal, url, repo_path, flow_path, headed=False,
                       backends=backends, prompter=prompter)


# --------------------------------------------------------------------------- #
# MCP tools (thin, JSON-returning wrappers)
# --------------------------------------------------------------------------- #

def map_page(url: str, out: str = "repo.yaml", use_ai: bool = False) -> str:
    """Map a web page into a versioned object repository. Heuristic backend is
    0 tokens; use_ai=true has Claude curate it. Returns a JSON summary."""
    return json.dumps(_in_thread(_map_impl, url, out, use_ai))


def run_flow(flow: str, repo: str = "repo.yaml", base: str = "",
             allow_ai: bool = True) -> str:
    """Replay a recorded flow deterministically against the object repo,
    self-healing broken selectors. Returns the run metrics (steps, heals,
    ai_calls, tokens). `base` optionally overrides the repo's base URL."""
    return json.dumps(_in_thread(_run_impl, flow, repo, base or None, allow_ai))


def record_flow(goal: str, url: str, repo: str = "repo.yaml",
                flow: str = "flow.yaml", backends: str = "") -> str:
    """Use Claude to author a replayable flow by driving the browser once (needs
    ANTHROPIC_API_KEY). Secrets are recorded as cred:NAME, never literal values;
    a secret field's value must already be set in a backend (env/windows) under
    the field's UPPER_SNAKE name. `backends` is comma-separated. Returns a
    JSON summary of the recorded flow + object repo."""
    bk = [b.strip() for b in backends.split(",")] if backends else None
    return json.dumps(_in_thread(_record_impl, goal, url, repo, flow, bk))


def stats(log: str = "maponce_metrics.jsonl") -> str:
    """Summarize token economics across runs: tokens actually used vs. the
    estimated tokens avoided by deterministic replay."""
    return json.dumps(_stats_fn(log))


def credential_backends() -> str:
    """Show the active credential resolution chain (backend names only, in
    precedence order - never any secret values)."""
    return default_provider().describe()


TOOLS = [map_page, run_flow, record_flow, stats, credential_backends]


def build_server():
    """Construct the FastMCP server with all maponce tools registered."""
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError as e:  # pragma: no cover - exercised only without the extra
        raise SystemExit(
            "maponce MCP server needs the mcp package: pip install 'maponce[mcp]'"
        ) from e
    server = FastMCP(SERVER_NAME)
    for fn in TOOLS:
        server.tool()(fn)
    return server


def main() -> None:
    build_server().run()


if __name__ == "__main__":
    main()
