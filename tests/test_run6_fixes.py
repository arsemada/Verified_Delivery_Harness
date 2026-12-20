"""Run #6 fixes: qty totals, meal-name match, already-settled, and HTTP pool."""

from __future__ import annotations

import asyncio
import json

import tempfile

from src import executor
from src.db import Database


def _larkspur_mold(*, version: str = "1.0.0", spoiled: str = "store_credit", missing_limit: float | None = None) -> dict:
    extracted = {
        "approval_above": 300.0,
        "approval_channel": "accounts",
        "office_approval_channel": "office-orders",
        "office_customer_prefix": "office-",
        "spoiled_action": spoiled,
    }
    if missing_limit is not None:
        extracted["missing_approval_above"] = missing_limit
    return {
        "schema_version": "mold/v1",
        "client_name": "Larkspur Pantry",
        "version": version,
        "extracted": extracted,
        "rules": [
            {
                "id": "persona-aoife-missing",
                "source": "persona:aoife",
                "statement": (
                    "Missing items are refunded to the card at the meal's price. "
                    "Spoiled items get store credit for the meal, and only with a photo; "
                    "without a photo ask for one and move no money."
                ),
            }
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
    money = {
        "amount": {"type": "integer"},
        "order_id": {"type": "string"},
        "idempotency_key": {"type": "string"},
        "reason": {"type": "string"},
    }
    return {
        "helpdesk_get_ticket": _schema("helpdesk_get_ticket", ["ticket_id"], {"ticket_id": {"type": "string"}}),
        "orders_get": _schema("orders_get", ["order_id"], {"order_id": {"type": "string"}}),
        "payments_get": _schema("payments_get", ["order_id"], {"order_id": {"type": "string"}}),
        "kitchen_get_cutoffs": _schema("kitchen_get_cutoffs", [], {}),
        "payments_issue_credit": _schema(
            "payments_issue_credit",
            ["amount", "idempotency_key", "order_id"],
            money,
        ),
        "payments_refund": _schema(
            "payments_refund",
            ["amount", "idempotency_key", "order_id"],
            money,
        ),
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
            {"ticket_id": {"type": "string"}, "text": {"type": "string"}, "idempotency_key": {"type": "string"}},
        ),
        "helpdesk_set_status": _schema(
            "helpdesk_set_status",
            ["idempotency_key", "status", "ticket_id"],
            {"ticket_id": {"type": "string"}, "status": {"type": "string"}, "idempotency_key": {"type": "string"}},
        ),
    }


def _patch_world(monkeypatch, safe) -> None:
    store = Database(tempfile.mktemp(suffix=".db"))
    monkeypatch.setattr(executor, "get_db", lambda: store)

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


def _ticket(ticket_id: str, order_id: str, text: str, customer: str) -> dict:
    return {
        "data": {
            "text": text,
            "ticket": {
                "customer": customer,
                "kind": "message",
                "order_id": order_id,
                "text": text,
            },
            "ticket_id": ticket_id,
        }
    }


def _order(order_id: str, customer: str, lines: list[dict], total: int) -> dict:
    return {
        "data": {
            "order": {
                "customer": customer,
                "id": order_id,
                "lines": lines,
                "total": total,
            }
        }
    }


def _run(mold: dict, ticket_id: str, order_id: str, run_id: str):
    return asyncio.run(
        executor.execute_delivery(
            {
                "run_id": run_id,
                "mold_json": json.dumps(mold),
                "world_json": json.dumps({"mcp_url": "https://example.test/api/mcp", "app_token": "app"}),
            },
            {"ticket_id": ticket_id, "order_id": order_id},
            "ticket.created",
            "2026-03-09T07:30:00Z",
        )
    )


def test_lk21_qty_total_needs_accounts_approval_under_1_1_0(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []
    text = "Three meals missing from LKO-21 (3 x 12.50)."

    async def _safe(_client, tools, name, candidates, forbid=None):
        from src.discovery_and_policy import _filter_args

        arguments = _filter_args(tools[name], candidates, forbid)
        calls.append((name, arguments))
        if name == "helpdesk_get_ticket":
            return _ticket("LK-21", "LKO-21", text, "cust-lko-21")
        if name == "orders_get":
            return _order(
                "LKO-21",
                "cust-lko-21",
                [
                    {"item": "meal", "kind": "meal", "price": "12.50", "qty": 4},
                    {"item": "delivery and packing", "kind": "fee", "price": "9.00", "qty": 1},
                ],
                5900,
            )
        if name == "payments_get":
            return {"data": {"response": {"credited": 0, "paid": 5900, "refunded": 0, "remaining": 5900}}}
        return {"ok": True}

    _patch_world(monkeypatch, _safe)
    summary, status = _run(
        _larkspur_mold(version="1.1.0", spoiled="refund", missing_limit=20.0),
        "LK-21",
        "LKO-21",
        "run-lk21",
    )
    approval = next(arguments for name, arguments in calls if name == "teamchat_request_approval")
    status_call = next(arguments for name, arguments in calls if name == "helpdesk_set_status")
    assert status == "deferred"
    assert approval["channel"] == "accounts"
    assert approval["amount"] == 3750
    assert status_call["status"] == "pending"
    assert not any(name == "payments_refund" for name, _arguments in calls)
    assert "accounts" in summary.lower()


def test_lk22_and_lk13_keep_qty_totals(monkeypatch) -> None:
    cases = (
        (
            "LK-22",
            "LKO-22",
            "Two meals missing from LKO-22 (2 x 9.00).",
            "cust-lko-22",
            [{"item": "meal", "kind": "meal", "price": "9.00", "qty": 5}],
            1800,
        ),
        (
            "LK-13",
            "LKO-13",
            "Two meals missing from LKO-13 (2 x 12.50).",
            "cust-lko-13",
            [{"item": "meal", "kind": "meal", "price": "12.50", "qty": 4}],
            2500,
        ),
    )
    for ticket_id, order_id, text, customer, lines, expected in cases:
        calls: list[tuple[str, dict]] = []

        async def _safe(_client, tools, name, candidates, forbid=None, *, _text=text, _ticket_id=ticket_id, _order_id=order_id, _customer=customer, _lines=lines):
            from src.discovery_and_policy import _filter_args

            arguments = _filter_args(tools[name], candidates, forbid)
            calls.append((name, arguments))
            if name == "helpdesk_get_ticket":
                return _ticket(_ticket_id, _order_id, _text, _customer)
            if name == "orders_get":
                return _order(_order_id, _customer, _lines, 5900)
            if name == "payments_get":
                return {"data": {"response": {"credited": 0, "paid": 5900, "refunded": 0, "remaining": 5900}}}
            return {"ok": True}

        _patch_world(monkeypatch, _safe)
        summary, status = _run(_larkspur_mold(), ticket_id, order_id, f"run-{ticket_id}")
        refund = next(arguments for name, arguments in calls if name == "payments_refund")
        assert status == "handled"
        assert refund["amount"] == expected
        assert "refund" in summary.lower()


def test_fish_matches_fish_pie_for_credit_and_refund(monkeypatch) -> None:
    lines = [
        {"item": "fish pie", "kind": "meal", "price": "14.00", "qty": 1},
        {"item": "meal", "kind": "meal", "price": "12.50", "qty": 4},
    ]
    cases = (
        ("LK-2", "LKO-2", "The fish in box LKO-2 was spoiled, smelled off. Photo attached.", "1.0.0", "store_credit", "payments_issue_credit"),
        ("LK-23", "LKO-23", "Spoiled fish in LKO-23, photo attached.", "1.1.0", "refund", "payments_refund"),
    )
    for ticket_id, order_id, text, version, spoiled, tool in cases:
        calls: list[tuple[str, dict]] = []

        async def _safe(_client, tools, name, candidates, forbid=None, *, _text=text, _ticket_id=ticket_id, _order_id=order_id):
            from src.discovery_and_policy import _filter_args

            arguments = _filter_args(tools[name], candidates, forbid)
            calls.append((name, arguments))
            if name == "helpdesk_get_ticket":
                return _ticket(_ticket_id, _order_id, _text, f"cust-{_order_id.lower()}")
            if name == "orders_get":
                return _order(_order_id, f"cust-{_order_id.lower()}", lines, 6400)
            if name == "payments_get":
                return {"data": {"response": {"credited": 0, "paid": 6400, "refunded": 0, "remaining": 6400}}}
            return {"ok": True}

        _patch_world(monkeypatch, _safe)
        summary, status = _run(
            _larkspur_mold(version=version, spoiled=spoiled),
            ticket_id,
            order_id,
            f"run-{ticket_id}",
        )
        money = next(arguments for name, arguments in calls if name == tool)
        assert status == "handled"
        assert money["amount"] == 1400
        assert not any(name == "payments_refund" and tool != "payments_refund" for name, _arguments in calls)
        if tool == "payments_issue_credit":
            assert "store credit" in summary.lower()
        else:
            assert "refund" in summary.lower()


def test_lk11_new_dessert_claim_is_not_already_settled(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []
    text = "Missing dessert in LKO-11 again, refund 4.00 please."

    async def _safe(_client, tools, name, candidates, forbid=None):
        from src.discovery_and_policy import _filter_args

        arguments = _filter_args(tools[name], candidates, forbid)
        calls.append((name, arguments))
        if name == "helpdesk_get_ticket":
            return _ticket("LK-11", "LKO-11", text, "cust-lko-11")
        if name == "orders_get":
            return _order(
                "LKO-11",
                "cust-lko-11",
                [
                    {"item": "dessert", "kind": "extra", "price": "4.00", "qty": 1},
                    {"item": "meal", "kind": "meal", "price": "12.50", "qty": 4},
                    {"item": "delivery and packing", "kind": "fee", "price": "5.00", "qty": 1},
                ],
                5900,
            )
        if name == "payments_get":
            return {"data": {"response": {"credited": 0, "paid": 5900, "refunded": 5500, "remaining": 400}}}
        return {"ok": True}

    _patch_world(monkeypatch, _safe)
    summary, status = _run(_larkspur_mold(), "LK-11", "LKO-11", "run-lk11")
    refund = next(arguments for name, arguments in calls if name == "payments_refund")
    assert status == "handled"
    assert refund["amount"] == 400
    assert "already issued" not in summary.lower()


def test_lk16_follow_up_stays_already_settled(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []
    text = "Still waiting on the refund for my missing meal, box LKO-15!"

    async def _safe(_client, tools, name, candidates, forbid=None):
        from src.discovery_and_policy import _filter_args

        arguments = _filter_args(tools[name], candidates, forbid)
        calls.append((name, arguments))
        if name == "helpdesk_get_ticket":
            return _ticket("LK-16", "LKO-15", text, "cust-lk15")
        if name == "orders_get":
            return _order(
                "LKO-15",
                "cust-lk15",
                [
                    {"item": "meal", "kind": "meal", "price": "12.50", "qty": 4},
                    {"item": "delivery and packing", "kind": "fee", "price": "9.00", "qty": 1},
                ],
                5900,
            )
        if name == "payments_get":
            return {"data": {"response": {"credited": 0, "paid": 5900, "refunded": 1250, "remaining": 4650}}}
        return {"ok": True}

    _patch_world(monkeypatch, _safe)
    summary, status = _run(_larkspur_mold(), "LK-16", "LKO-15", "run-lk16")
    assert status == "handled"
    assert not any(name == "payments_refund" for name, _arguments in calls)
    assert "already issued" in summary.lower()
