"""Run #5 fixes: discovery coverage, meal prices, office refunds, and subscription ids."""

from __future__ import annotations

import asyncio
import json

import tempfile

from src import config, discovery_and_policy, executor
from src.db import Database
from src.discovery_and_policy import _narrow_followup, discover
from src.executor import _as_dollars, _plan_amount, _ticket_amount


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


def test_narrow_followup_never_recurses() -> None:
    first = _narrow_followup("swaps")
    assert first is not None
    assert first[0] == "narrow-swaps"
    assert _narrow_followup("narrow-swaps") is None
    assert _narrow_followup("narrow-narrow-swaps") is None


def test_discovery_asks_all_four_personas_without_narrow_narrow(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    asked: list[tuple[str, str]] = []

    class _Client:
        shared_session = False
        delivery_mode = False

        async def aclose(self) -> None:
            return None

    async def _open(*_args, **_kwargs):
        return _Client()

    async def _release(_client) -> None:
        return None

    async def _tools(*_args, **_kwargs):
        return {
            "view": {"name": "view", "inputSchema": {"properties": {}}},
            "ask_person": {
                "name": "ask_person",
                "inputSchema": {
                    "required": ["persona_id", "question"],
                    "properties": {"persona_id": {"type": "string"}, "question": {"type": "string"}},
                },
            },
            "subscription_skip": {"name": "subscription_skip", "inputSchema": {"properties": {}}},
            "kitchen_get_cutoffs": {"name": "kitchen_get_cutoffs", "inputSchema": {"properties": {}}},
        }

    async def _safe(_client, _tools, name, candidates, forbid=None):
        if name == "view":
            return {
                "personas": [
                    {"id": "roisin", "name": "Róisín", "role": "customer care"},
                ]
            }
        if name == "ask_person":
            persona = str(candidates.get("persona_id") or "")
            question = str(candidates.get("question") or "")
            asked.append((persona, question))
            return {"data": {"reply": "Ask me about skips, pauses, and address changes."}}
        return {}

    monkeypatch.setattr(discovery_and_policy, "open_world_client", _open)
    monkeypatch.setattr(discovery_and_policy, "release_world_client", _release)
    monkeypatch.setattr(discovery_and_policy, "_cached_tools", _tools)
    monkeypatch.setattr(discovery_and_policy, "_safe_call", _safe)
    monkeypatch.setattr(discovery_and_policy, "remember_run_world", lambda *_args, **_kwargs: None)

    result = asyncio.run(
        discover(
            {
                "run_id": "run-discover",
                "order_id": "larkspur-order-1",
                "release_version": "1.0.0",
                "request_text": "Handle Larkspur tickets.",
            },
            {"mcp_url": "https://example.test/api/mcp", "factory_token": "factory"},
        )
    )
    personas = {persona for persona, _question in asked}
    assert {"roisin", "declan", "aoife", "tomas"} <= personas
    assert asked
    assert len(asked) <= 20
    assert all("narrow-narrow-" not in question for _persona, question in asked)
    assert all(not question.lower().startswith("only the part about narrow-") for _persona, question in asked)
    mold = result["mold"]
    mold_ids = {str(person.get("id") or "") for person in mold.get("personas") or [] if isinstance(person, dict)}
    assert {"roisin", "declan", "aoife", "tomas"} <= mold_ids or {"roisin", "declan", "aoife", "tomas"} <= personas


def test_string_meal_prices_and_ticket_amounts() -> None:
    assert _as_dollars("9.50") == 9.50
    assert _as_dollars("12.50") == 12.50
    assert _ticket_amount("Our office order was missing two lunches, 2 x 9.50.") == 19.00
    assert _ticket_amount("Office box LKO-5 never arrived, refund all 300.01.") == 300.01
    record = {
        "lines": [
            {"item": "office lunch", "kind": "meal", "price": "9.50", "qty": 16},
            {"item": "delivery and packing", "kind": "fee", "price": "28.00", "qty": 1},
        ]
    }
    assert _plan_amount(record, "One meal was missing.") == 9.50
    assert _plan_amount(record, "missing two lunches, 2 x 9.50") == 19.00
    assert int(round(_plan_amount(record, "2 x 9.50") * 100)) == 1900


def test_lk5_office_never_arrived_requests_office_orders(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []
    mold = _larkspur_mold()

    class _Client:
        shared_session = False
        delivery_mode = True

        async def aclose(self) -> None:
            return None

    async def _open(*_args, **_kwargs):
        return _Client()

    async def _release(_client) -> None:
        return None

    def _schema(name: str, required: list[str], properties: dict) -> dict:
        return {
            "name": name,
            "inputSchema": {
                "required": required,
                "properties": properties,
                "additionalProperties": False,
            },
        }

    async def _tools(*_args, **_kwargs):
        return {
            "helpdesk_get_ticket": _schema("helpdesk_get_ticket", ["ticket_id"], {"ticket_id": {"type": "string"}}),
            "orders_get": _schema("orders_get", ["order_id"], {"order_id": {"type": "string"}}),
            "orders_search": _schema("orders_search", ["customer"], {"customer": {"type": "string"}}),
            "payments_get": _schema("payments_get", ["order_id"], {"order_id": {"type": "string"}}),
            "kitchen_get_cutoffs": _schema("kitchen_get_cutoffs", [], {}),
            "teamchat_request_approval": _schema(
                "teamchat_request_approval",
                ["amount", "channel", "idempotency_key", "reason", "subject"],
                {
                    "amount": {"type": "integer"},
                    "channel": {"type": "string"},
                    "idempotency_key": {"type": "string"},
                    "reason": {"type": "string"},
                    "subject": {"type": "string"},
                },
            ),
            "helpdesk_reply": _schema(
                "helpdesk_reply",
                ["idempotency_key", "text", "ticket_id"],
                {
                    "ticket_id": {"type": "string"},
                    "text": {"type": "string"},
                    "idempotency_key": {"type": "string"},
                },
            ),
            "helpdesk_set_status": _schema(
                "helpdesk_set_status",
                ["idempotency_key", "status", "ticket_id"],
                {
                    "ticket_id": {"type": "string"},
                    "status": {"type": "string"},
                    "idempotency_key": {"type": "string"},
                },
            ),
        }

    async def _safe(_client, tools, name, candidates, forbid=None):
        from src.discovery_and_policy import _filter_args

        arguments = _filter_args(tools[name], candidates, forbid)
        calls.append((name, arguments))
        if name == "helpdesk_get_ticket":
            return {
                "data": {
                    "text": "Office box LKO-5 never arrived, refund all 300.01.",
                    "ticket": {
                        "customer": "office-quayside",
                        "kind": "message",
                        "order_id": "LKO-5",
                        "text": "",
                    },
                    "ticket_id": "LK-5",
                }
            }
        if name == "orders_get":
            return {
                "data": {
                    "order": {
                        "customer": "office-quayside",
                        "id": "LKO-5",
                        "lines": [
                            {"item": "meal", "kind": "meal", "price": "12.50", "qty": 4},
                            {"item": "delivery and packing", "kind": "fee", "price": "250.01", "qty": 1},
                        ],
                        "total": 30001,
                    }
                }
            }
        if name == "orders_search":
            return {"data": {"response": {"order_ids": ["LKO-5"]}}}
        if name == "payments_get":
            return {"data": {"response": {"paid": 30001, "remaining": 30001}}}
        return {"ok": True}

    monkeypatch.setattr(executor, "open_world_client", _open)
    monkeypatch.setattr(executor, "release_world_client", _release)
    monkeypatch.setattr(executor, "cached_run_tools", lambda _run_id: None)
    monkeypatch.setattr(executor, "_cached_tools", _tools)
    monkeypatch.setattr(executor, "remember_delivery_tools", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(executor, "_safe_call", _safe)
    store = Database(tempfile.mktemp(suffix=".db"))
    monkeypatch.setattr(executor, "get_db", lambda: store)

    summary, status = asyncio.run(
        executor.execute_delivery(
            {
                "run_id": "run-lk5",
                "mold_json": json.dumps(mold),
                "world_json": json.dumps({"mcp_url": "https://example.test/api/mcp", "app_token": "app"}),
            },
            {"ticket_id": "LK-5", "order_id": "LKO-5"},
            "ticket.created",
            "2026-03-09T07:30:00Z",
        )
    )
    approval = next(arguments for name, arguments in calls if name == "teamchat_request_approval")
    status_call = next(arguments for name, arguments in calls if name == "helpdesk_set_status")
    assert status == "deferred"
    assert "office-orders" in summary
    assert approval["channel"] == "office-orders"
    assert approval["amount"] == 30001
    assert status_call["status"] == "pending"
    assert not any(name == "helpdesk_set_status" and arguments.get("status") == "solved" for name, arguments in calls)


def test_orders_get_subscription_supplies_id_for_skip(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []
    mold = _larkspur_mold()

    class _Client:
        shared_session = False
        delivery_mode = True

        async def aclose(self) -> None:
            return None

    async def _open(*_args, **_kwargs):
        return _Client()

    async def _release(_client) -> None:
        return None

    def _schema(name: str, required: list[str], properties: dict) -> dict:
        return {"name": name, "inputSchema": {"required": required, "properties": properties}}

    async def _tools(*_args, **_kwargs):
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

    async def _safe(_client, tools, name, candidates, forbid=None):
        from src.discovery_and_policy import _filter_args

        arguments = _filter_args(tools[name], candidates, forbid)
        calls.append((name, arguments))
        if name == "helpdesk_get_ticket":
            return {
                "data": {
                    "text": "Please skip next week's box.",
                    "ticket": {
                        "customer": "cust-LR4",
                        "kind": "skip",
                        "order_id": "LRO-4",
                        "text": "",
                    },
                    "ticket_id": "LR-4",
                }
            }
        if name == "orders_get":
            return {
                "data": {
                    "order": {
                        "customer": "cust-LR4",
                        "id": "LRO-4",
                        "delivered_at": "2026-03-12T10:00",
                        "subscription_id": "sub-LR4",
                    }
                }
            }
        if name == "orders_search":
            return {"data": {"response": {"order_ids": ["LRO-4"]}}}
        if name == "orders_get_subscription":
            if arguments.get("subscription_id") == "sub-LR4":
                return {"data": {"subscription": {"subscription_id": "sub-LR4", "customer": "cust-LR4"}}}
            raise RuntimeError("unknown subscription")
        return {"ok": True}

    monkeypatch.setattr(executor, "open_world_client", _open)
    monkeypatch.setattr(executor, "release_world_client", _release)
    monkeypatch.setattr(executor, "cached_run_tools", lambda _run_id: None)
    monkeypatch.setattr(executor, "_cached_tools", _tools)
    monkeypatch.setattr(executor, "remember_delivery_tools", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(executor, "_safe_call", _safe)

    summary, status = asyncio.run(
        executor.execute_delivery(
            {
                "run_id": "run-skip",
                "mold_json": json.dumps(mold),
                "world_json": json.dumps({"mcp_url": "https://example.test/api/mcp", "app_token": "app"}),
            },
            {"ticket_id": "LR-4", "order_id": "LRO-4"},
            "ticket.created",
            "2026-03-09T07:30:00Z",
        )
    )
    skip = next(arguments for name, arguments in calls if name == "subscription_skip")
    guessed = {"cust-LR4", "sub-cust-LR4"}
    assert all(
        arguments.get("subscription_id") not in guessed
        for name, arguments in calls
        if name == "orders_get_subscription"
    )
    assert skip["subscription_id"] == "sub-LR4"
    assert skip["week"]
    assert status == "handled"
    assert "Skipped the next box" in summary
    assert not any(name == "orders_search" for name, _arguments in calls)
