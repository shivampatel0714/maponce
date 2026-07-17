"""maponce MCP server: all tools register, and the deterministic ones run
end-to-end *through the server on the event loop* - proving the browser work
correctly hops off the loop thread (Playwright's sync API can't run on it).
"""
import asyncio
import json
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from maponce import mcp_server  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
V1 = (ROOT / "examples/demo_site/v1/index.html").as_uri()
FLOW = ROOT / "examples/login_flow.yaml"


def _text(call_result):
    """Extract the first text block from a FastMCP call_tool result."""
    blocks = call_result[0] if isinstance(call_result, tuple) else call_result
    return blocks[0].text


def test_all_tools_register():
    server = mcp_server.build_server()
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert {"map_page", "run_flow", "record_flow", "stats",
            "credential_backends"} <= names


def test_credential_backends_via_server(monkeypatch):
    monkeypatch.setenv("MAPONCE_CRED_BACKENDS", "env")
    server = mcp_server.build_server()
    text = _text(asyncio.run(server.call_tool("credential_backends", {})))
    assert "env" in text


def test_map_and_run_via_server(tmp_path, monkeypatch):
    monkeypatch.setenv("ACME_PASSWORD", "demo")
    monkeypatch.setenv("MAPONCE_CRED_BACKENDS", "env")
    server = mcp_server.build_server()
    repo = tmp_path / "repo.yaml"

    mapped = json.loads(_text(asyncio.run(
        server.call_tool("map_page", {"url": V1, "out": str(repo)}))))
    assert mapped["objects"] >= 7
    assert mapped["tokens_used"] == 0

    ran = json.loads(_text(asyncio.run(
        server.call_tool("run_flow",
                         {"flow": str(FLOW), "repo": str(repo), "base": V1}))))
    assert ran["ok"] is True
    assert ran["ai_calls"] == 0
