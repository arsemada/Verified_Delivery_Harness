"""Runtime delivery opens app_token and fails over quickly."""

from __future__ import annotations

import asyncio
import logging

import httpx

from src import discovery_and_policy


class _FakeClient:
    tokens_seen: list[str] = []
    timeouts: list[float] = []
    retries: list[bool] = []

    def __init__(self, url, bearer_token=None, timeout=60.0, retry_transient=True):
        self.url = url
        self.bearer_token = bearer_token
        self.timeout = timeout
        self.retry_transient = retry_transient
        self.shared_session = False
        _FakeClient.timeouts.append(timeout)
        _FakeClient.retries.append(retry_transient)

    async def ensure_initialized(self) -> None:
        _FakeClient.tokens_seen.append(str(self.bearer_token))
        if self.bearer_token == "app-hangs":
            raise httpx.ReadTimeout("hung")

    async def list_tools(self) -> list[dict[str, str]]:
        return [{"name": "helpdesk_reply"}, {"name": "mark_build_complete"}]

    async def aclose(self) -> None:
        return None


def _reset() -> None:
    discovery_and_policy._WORKING_WORLD_TOKEN.clear()
    discovery_and_policy._RUN_WORLD.clear()
    discovery_and_policy._RUN_DELIVERY.clear()
    discovery_and_policy._LIST_TOOLS.clear()
    _FakeClient.tokens_seen = []
    _FakeClient.timeouts = []
    _FakeClient.retries = []


def test_delivery_opens_app_token_instead_of_the_build_session(monkeypatch) -> None:
    _reset()
    monkeypatch.setattr(discovery_and_policy, "AsyncMCPClient", _FakeClient)
    world = {
        "mcp_url": "https://example.test/api/mcp",
        "factory_token": "factory-works",
        "app_token": "app-works",
    }
    build = asyncio.run(
        discovery_and_policy.open_world_client(world["mcp_url"], world, run_id="run-live")
    )
    tools = {"helpdesk_reply": {"name": "helpdesk_reply"}, "orders_get": {"name": "orders_get"}}
    discovery_and_policy.remember_run_world("run-live", world["mcp_url"], world, build, tools)

    delivered = asyncio.run(
        discovery_and_policy.open_world_client(
            world["mcp_url"], world, role="delivery", run_id="run-live"
        )
    )

    assert delivered is not build
    assert delivered.bearer_token == "app-works"
    assert _FakeClient.tokens_seen == ["factory-works", "app-works"]


def test_delivery_fails_over_once_when_preferred_token_hangs(monkeypatch, caplog) -> None:
    _reset()
    monkeypatch.setattr(discovery_and_policy, "AsyncMCPClient", _FakeClient)
    world = {
        "mcp_url": "https://example.test/api/mcp",
        "factory_token": "factory-works",
        "app_token": "app-hangs",
    }
    caplog.set_level(logging.INFO, logger="src.discovery_and_policy")

    client = asyncio.run(
        discovery_and_policy.open_world_client(
            world["mcp_url"], world, role="delivery", run_id="run-live"
        )
    )

    assert client.bearer_token == "factory-works"
    assert client.timeout == 12.0
    assert client.retry_transient is True
    assert client.max_attempts == 2
    assert _FakeClient.tokens_seen == ["app-hangs", "factory-works"]
    assert all(timeout == 15.0 for timeout in _FakeClient.timeouts)
    assert all(retry is False for retry in _FakeClient.retries)
    assert "app-hangs" not in caplog.text
    assert "factory-works" not in caplog.text
    assert "world initialize timed out token=app_token attempt=1/1" in caplog.text
    assert "world initialize succeeded token=factory_token attempt=1/1" in caplog.text
