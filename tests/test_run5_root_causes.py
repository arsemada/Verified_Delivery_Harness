"""Run #5 root causes: concurrent RPC, compound tickets, refunds, and subscription ids."""

from __future__ import annotations

import asyncio
import json
import time

import httpx

from src import executor
from src.mcp_client import AsyncMCPClient, _BufferedResponse


def _larkspur_mold() -> dict:
    return {
        "schema_version": "mold/v1",
        "client_name": "Larkspur Pantry",
        "version": "1.0.0",
        "extracted": {
            "approval_above": 300.0,
            "approval_channel": "accounts",
            "office_approval_channel": "office-orders",
            "office_customer_prefix": "office-",
            "spoiled_action": "store_credit",
        },
        "rules": [
            {
                "id": "persona-roisin-reply",
                "source": "persona:roisin",
                "statement": "Sign replies 'The Larkspur Pantry team' and keep them short and warm.",
            },
            {
                "id": "persona-aoife-missing",
                "source": "persona:aoife",
                "statement": (
                    "Missing items are refunded to the card at the meal's price. "
                    "Spoiled items get store credit for the meal, and only with a photo; "
                    "without a photo ask for one and move no money."
                ),
            },
        ],
        "defaults": [],
        "personas": [],
        "tools": [],
        "read_tools": [],
        "write_tools": [],
    }


def _schema(name: str, required: list[str], properties: dict) -> dict:
    return {
        "name": name,
        "inputSchema": {
            "required": required,
            "properties": properties,
            "additionalProperties": False,
        },
    }


def _world_tools() -> dict:
    return {
        "helpdesk_get_ticket": _schema("helpdesk_get_ticket", ["ticket_id"], {"ticket_id": {"type": "string"}}),
        "orders_get": _schema("orders_get", ["order_id"], {"order_id": {"type": "string"}}),
        "orders_search": _schema("orders_search", ["customer"], {"customer": {"type": "string"}}),
        "orders_get_subscription": _schema(
            "orders_get_subscription",
            ["subscription_id"],
            {"subscription_id": {"type": "string"}},
        ),
        "payments_get": _schema("payments_get", ["order_id"], {"order_id": {"type": "string"}}),
        "kitchen_get_cutoffs": _schema("kitchen_get_cutoffs", [], {}),
        "payments_issue_credit": _schema(
            "payments_issue_credit",
            ["amount", "idempotency_key", "order_id"],
            {
                "amount": {"type": "integer"},
                "order_id": {"type": "string"},
                "idempotency_key": {"type": "string"},
                "reason": {"type": "string"},
            },
        ),
        "payments_refund": _schema(
            "payments_refund",
            ["amount", "idempotency_key", "order_id"],
            {
                "amount": {"type": "integer"},
                "order_id": {"type": "string"},
                "idempotency_key": {"type": "string"},
                "reason": {"type": "string"},
            },
        ),
        "subscription_skip": _schema(
            "subscription_skip",
            ["idempotency_key", "subscription_id", "week"],
            {
                "subscription_id": {"type": "string"},
                "week": {"type": "string"},
                "idempotency_key": {"type": "string"},
            },
        ),
        "helpdesk_reply": _schema(
            "helpdesk_reply",
            ["idempotency_key", "text", "ticket_id"],
            {"ticket_id": {"type": "string"}, "text": {"type": "string"}, "idempotency_key": {"type": "string"}},
        ),
        "helpdesk_set_status": _schema(
            "helpdesk_set_status",
            ["idempotency_key", "status", "ticket_id"],
            {"ticket_id": {"type": "string"}, "status": {"type": "string"}, "idempotency_key": {"type": "string"}},
        ),
    }


def _patch_world(monkeypatch, safe) -> None:
    class _Client:
        shared_session = False
        delivery_mode = True

        async def aclose(self) -> None:
            return None

    async def _open(*_args, **_kwargs):
        return _Client()

    async def _release(_client) -> None:
        return None

    async def _tools(*_args, **_kwargs):
        return _world_tools()

    monkeypatch.setattr(executor, "open_world_client", _open)
    monkeypatch.setattr(executor, "release_world_client", _release)
    monkeypatch.setattr(executor, "cached_run_tools", lambda _run_id: None)
    monkeypatch.setattr(executor, "_cached_tools", _tools)
    monkeypatch.setattr(executor, "remember_delivery_tools", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(executor, "_safe_call", safe)


def test_concurrent_call_tool_does_not_serialize() -> None:
    client = AsyncMCPClient("https://example.test/mcp", "token")
    client._initialized = True
    inflight = 0
    max_inflight = 0

    async def fake_post(payload, attempts=None):
        nonlocal inflight, max_inflight
        inflight += 1
        max_inflight = max(max_inflight, inflight)
        await asyncio.sleep(0.15)
        inflight -= 1
        body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": payload.get("id"),
                "result": {"content": [{"type": "text", "text": "{}"}]},
            }
        )
        return _BufferedResponse(200, httpx.Headers(), body)

    client._post = fake_post  # type: ignore[method-assign]

    async def _run() -> float:
        started = time.perf_counter()
        await asyncio.gather(
            client.call_tool("helpdesk_get_ticket", {"ticket_id": "LK-1"}),
            client.call_tool("orders_get", {"order_id": "LKO-1"}),
        )
        return time.perf_counter() - started

    elapsed = asyncio.run(_run())
    assert max_inflight >= 2
    assert elapsed < 0.28
    assert not hasattr(client, "_rpc_lock")


def test_compound_lk14_credits_spoiled_and_refunds_missing(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    async def _safe(_client, tools, name, candidates, forbid=None):
        from src.discovery_and_policy import _filter_args

        arguments = _filter_args(tools[name], candidates, forbid)
        calls.append((name, arguments))
        if name == "helpdesk_get_ticket":
            return {
                "data": {
                    "text": "The yoghurt in LKO-14 was spoiled, photo attached. And the bread was missing.",
                    "ticket": {
                        "customer": "cust-lko-14",
                        "kind": "message",
                        "order_id": "LKO-14",
                        "text": "The yoghurt in LKO-14 was spoiled, photo attached. And the bread was missing.",
                    },
                    "ticket_id": "LK-14",
                }
            }
        if name == "orders_get":
            return {
                "data": {
                    "order": {
                        "customer": "cust-lko-14",
                        "id": "LKO-14",
                        "lines": [
                            {"item": "yoghurt", "kind": "extra", "price": "3.00", "qty": 1},
                            {"item": "bread", "kind": "extra", "price": "4.50", "qty": 1},
                            {"item": "meal", "kind": "meal", "price": "12.50", "qty": 4},
                            {"item": "delivery and packing", "kind": "fee", "price": "6.50", "qty": 1},
                        ],
                        "total": 6400,
                    }
                }
            }
        if name == "payments_get":
            return {"data": {"response": {"credited": 0, "paid": 6400, "refunded": 0, "remaining": 6400}}}
        return {"ok": True}

    _patch_world(monkeypatch, _safe)
    summary, status = asyncio.run(
        executor.execute_delivery(
            {
                "run_id": "run-lk14",
                "mold_json": json.dumps(_larkspur_mold()),
                "world_json": json.dumps({"mcp_url": "https://example.test/api/mcp", "app_token": "app"}),
            },
            {"ticket_id": "LK-14", "order_id": "LKO-14"},
            "ticket.created",
            "2026-03-09T07:30:00Z",
        )
    )
    credit = next(arguments for name, arguments in calls if name == "payments_issue_credit")
    refund = next(arguments for name, arguments in calls if name == "payments_refund")
    assert status == "handled"
    assert credit["amount"] == 300
    assert refund["amount"] == 450
    assert "store credit" in summary.lower()
    assert "refund" in summary.lower()
    assert not any(name == "orders_search" for name, _arguments in calls)


def test_already_refunded_lk16_does_not_double_refund(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    async def _safe(_client, tools, name, candidates, forbid=None):
        from src.discovery_and_policy import _filter_args

        arguments = _filter_args(tools[name], candidates, forbid)
        calls.append((name, arguments))
        if name == "helpdesk_get_ticket":
            return {
                "data": {
                    "text": "Still waiting on the refund for my missing meal, box LKO-15!",
                    "ticket": {
                        "customer": "cust-lk15",
                        "kind": "message",
                        "order_id": "LKO-15",
                        "text": "Still waiting on the refund for my missing meal, box LKO-15!",
                    },
                    "ticket_id": "LK-16",
                }
            }
        if name == "orders_get":
            return {
                "data": {
                    "order": {
                        "customer": "cust-lk15",
                        "id": "LKO-15",
                        "lines": [
                            {"item": "meal", "kind": "meal", "price": "12.50", "qty": 4},
                            {"item": "delivery and packing", "kind": "fee", "price": "9.00", "qty": 1},
                        ],
                        "total": 5900,
                    }
                }
            }
        if name == "payments_get":
            return {"data": {"response": {"credited": 0, "paid": 5900, "refunded": 1250, "remaining": 4650}}}
        return {"ok": True}

    _patch_world(monkeypatch, _safe)
    summary, status = asyncio.run(
        executor.execute_delivery(
            {
                "run_id": "run-lk16",
                "mold_json": json.dumps(_larkspur_mold()),
                "world_json": json.dumps({"mcp_url": "https://example.test/api/mcp", "app_token": "app"}),
            },
            {"ticket_id": "LK-16", "order_id": "LKO-15"},
            "ticket.created",
            "2026-03-09T07:30:00Z",
        )
    )
    reply = next(arguments for name, arguments in calls if name == "helpdesk_reply")
    status_call = next(arguments for name, arguments in calls if name == "helpdesk_set_status")
    assert status == "handled"
    assert not any(name == "payments_refund" for name, _arguments in calls)
    assert "already issued" in summary.lower()
    assert "already issued" in str(reply.get("text") or "").lower()
    assert str(reply.get("text") or "").endswith("The Larkspur Pantry team")
    assert status_call["status"] == "solved"


def test_orders_get_subscription_is_not_called_with_guessed_ids(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    async def _safe(_client, tools, name, candidates, forbid=None):
        from src.discovery_and_policy import _filter_args

        arguments = _filter_args(tools[name], candidates, forbid)
        calls.append((name, arguments))
        if name == "helpdesk_get_ticket":
            return {
                "data": {
                    "text": "Please skip next week's box.",
                    "ticket": {
                        "customer": "cust-LR16",
                        "kind": "skip",
                        "order_id": "LRO-16",
                        "text": "",
                    },
                    "ticket_id": "LR-16",
                }
            }
        if name == "orders_get":
            return {
                "data": {
                    "order": {
                        "customer": "cust-LR16",
                        "delivered_at": "2026-03-17T10:00",
                        "total": 4292,
                        "tz": "Europe/Dublin",
                    }
                }
            }
        if name == "orders_search":
            return {"data": {"response": {"order_ids": ["LRO-16"]}}}
        if name == "orders_get_subscription":
            return {"data": {"response": {"error": "subscription_unknown"}}}
        return {"ok": True}

    _patch_world(monkeypatch, _safe)
    summary, status = asyncio.run(
        executor.execute_delivery(
            {
                "run_id": "run-lr16",
                "mold_json": json.dumps(_larkspur_mold()),
                "world_json": json.dumps({"mcp_url": "https://example.test/api/mcp", "app_token": "app"}),
            },
            {"ticket_id": "LR-16", "order_id": "LRO-16"},
            "ticket.created",
            "2026-03-09T07:30:00Z",
        )
    )
    guessed = {"cust-LR16", "sub-LR16", "sub-cust-LR16"}
    assert not any(
        name == "orders_get_subscription" and arguments.get("subscription_id") in guessed
        for name, arguments in calls
    )
    assert not any(name == "orders_get_subscription" for name, _arguments in calls)
    assert not any(name == "subscription_skip" for name, _arguments in calls)
    assert status == "deferred"
    assert "subscription id was not available" in summary.lower()
