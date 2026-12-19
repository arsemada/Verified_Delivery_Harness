"""Build initialize retries factory_token and does not switch to app_token."""

from __future__ import annotations

import asyncio
import logging

import httpx

from src import discovery_and_policy


class _FakeClient:
    attempts = 0
    tokens_seen: list[str] = []

    def __init__(self, url, bearer_token=None, timeout=60.0, retry_transient=True):
        self.url = url
        self.bearer_token = bearer_token
        self.timeout = timeout
        self.retry_transient = retry_transient
        self.closed = False

    async def ensure_initialized(self) -> None:
        _FakeClient.tokens_seen.append(str(self.bearer_token))
        if self.bearer_token == "factory-token":
            _FakeClient.attempts += 1
            if _FakeClient.attempts == 1:
                raise httpx.ReadTimeout("hung")
            return
        raise AssertionError("build initialize must stay on factory_token")

    async def list_tools(self) -> list[dict[str, str]]:
        if self.bearer_token == "factory-token":
            return [{"name": "view"}, {"name": "ask_person"}, {"name": "mark_build_complete"}]
        return [{"name": "helpdesk_reply"}]

    async def aclose(self) -> None:
        self.closed = True


def test_factory_timeout_retries_factory_token(monkeypatch, caplog) -> None:
    discovery_and_policy._WORKING_WORLD_TOKEN.clear()
    discovery_and_policy._LIST_TOOLS.clear()
    _FakeClient.attempts = 0
    _FakeClient.tokens_seen = []
    monkeypatch.setattr(discovery_and_policy, "AsyncMCPClient", _FakeClient)

    async def _no_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(discovery_and_policy.asyncio, "sleep", _no_sleep)
    world = {
        "mcp_url": "https://example.test/api/mcp",
        "factory_token": "factory-token",
        "app_token": "app-token",
    }
    caplog.set_level(logging.INFO, logger="src.discovery_and_policy")

    client = asyncio.run(discovery_and_policy.open_world_client(world["mcp_url"], world))
    tools = asyncio.run(client.list_tools())

    assert client.bearer_token == "factory-token"
    assert client.timeout == 60.0
    assert _FakeClient.attempts == 2
    assert _FakeClient.tokens_seen == ["factory-token", "factory-token"]
    assert "app-token" not in _FakeClient.tokens_seen
    assert {tool["name"] for tool in tools} == {"view", "ask_person", "mark_build_complete"}
    assert "factory-token" not in caplog.text
    assert "app-token" not in caplog.text
    assert "world initialize timed out token=factory_token attempt=1/3" in caplog.text
    assert "world initialize succeeded token=factory_token attempt=2/3" in caplog.text
    cached = asyncio.run(discovery_and_policy.open_world_client(world["mcp_url"], world))
    assert cached.bearer_token == "factory-token"
