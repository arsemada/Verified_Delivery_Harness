"""Run #4 fixes: per-run delivery cache, swap arguments, and change-order overlays."""

from __future__ import annotations

import asyncio
import json

from src import config, executor
from src.db import Database
from src.discovery_and_policy import unwrap_tool_text
from src.harness import deliver
from src.mold import apply_change_order


_CHANGE = (
    "Two changes from now: refunds for missing items over €20 need Aoife's approval in #accounts "
    "(no approval was needed below €300 before), and spoiled items with a photo are refunded to "
    "the card instead of credited. Thursday's packing cutoff moves to Tuesday 12:00."
)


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
            "packing_cutoffs": {
                "timezone": "Europe/Dublin",
                "cutoffs": {
                    "tuesday": "sunday 18:00",
                    "thursday": "tuesday 18:00",
                    "saturday": "thursday 18:00",
                },
                "after_cutoff": "following_week",
            },
        },
        "rules": [
            {
                "id": "persona-roisin-reply",
                "topic": "reply",
                "source": "persona:roisin",
                "statement": "Sign replies 'The Larkspur Pantry team' and keep them short and warm.",
                "reason": "answer from roisin",
            },
            {
                "id": "persona-aoife-missing",
                "topic": "missing",
                "source": "persona:aoife",
                "statement": (
                    "Missing items are refunded to the card at the meal's price. "
                    "Spoiled items get store credit for the meal, and only with a photo; "
                    "without a photo ask for one and move no money."
                ),
                "reason": "answer from aoife",
            },
        ],
        "defaults": [],
        "personas": [],
        "tools": [],
        "read_tools": [],
        "write_tools": [],
        "conversation_log": "conversations/run.jsonl",
        "created_at": "2026-12-19T00:00:00+00:00",
        "product_id": "prod-lk",
        "run_id": "run-a",
        "summary": "Box desk",
        "request_text": "Handle tickets.",
    }


def test_same_request_id_in_two_runs_does_not_replay(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DELIVERIES_DIR", tmp_path / "deliveries")
    store = Database(tmp_path / "harness.db")
    monkeypatch.setattr("src.harness.DELIVERIES_DIR", tmp_path / "deliveries")
    monkeypatch.setattr("src.harness.get_db", lambda: store)
    monkeypatch.setattr("src.db.get_db", lambda: store)
    mold = _larkspur_mold()
    store.insert_order(
        {
            "order_id": "order-live",
            "run_id": "run-a",
            "kind": "new_product",
            "product_id": "prod-lk",
            "client_name": "Larkspur Pantry",
            "request_text": "Handle tickets.",
            "world_json": "{}",
            "virtual_now": "2026-03-09T07:30:00Z",
            "state": "live",
            "stage": "complete",
            "note": "Live 1.0.0",
            "release_version": "1.0.0",
            "repo_url": "",
            "commit_sha": "",
            "mold_json": json.dumps(mold),
            "response_json": "",
        }
    )

    async def _scenario() -> None:
        first = await deliver(
            {
                "product_id": "prod-lk",
                "run_id": "run-a",
                "request_id": "LK-1",
                "kind": "ticket.created",
                "virtual_now": "2026-03-09T07:30:00Z",
                "payload": {"text": "One meal was missing from the box.", "ticket_id": "LK-1", "price": 12.5},
            }
        )
        second = await deliver(
            {
                "product_id": "prod-lk",
                "run_id": "run-b",
                "request_id": "LK-1",
                "kind": "ticket.created",
                "virtual_now": "2026-03-09T07:45:00Z",
                "payload": {"text": "The salmon was spoiled.", "ticket_id": "LK-1"},
            }
        )
        replay = await deliver(
            {
                "product_id": "prod-lk",
                "run_id": "run-a",
                "request_id": "LK-1",
                "kind": "ticket.created",
                "virtual_now": "2026-03-09T08:00:00Z",
                "payload": {"text": "please pay again"},
            }
        )
        assert "Refunded the missing" in first["summary"]
        assert "photo" in second["summary"].lower()
        assert second["summary"] != first["summary"]
        assert replay == first

    asyncio.run(_scenario())


def test_subscription_swap_passes_subscription_id_and_meal(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []
    mold = _larkspur_mold()
    mold["tools"] = ["subscription_swap", "helpdesk_reply", "helpdesk_set_status", "helpdesk_get_ticket"]
    mold["write_tools"] = ["subscription_swap", "helpdesk_reply", "helpdesk_set_status"]
    mold["read_tools"] = ["helpdesk_get_ticket"]

    class _Client:
        shared_session = False

        async def aclose(self) -> None:
            return None

    async def _open(*_args, **_kwargs):
        return _Client()

    async def _release(_client) -> None:
        return None

    async def _tools(*_args, **_kwargs):
        return {
            "subscription_swap": {
                "name": "subscription_swap",
                "inputSchema": {
                    "type": "object",
                    "required": ["idempotency_key", "meal", "subscription_id"],
                    "properties": {
                        "subscription_id": {"type": "string"},
                        "meal": {"type": "string"},
                        "idempotency_key": {"type": "string"},
                    },
                    "additionalProperties": False,
                },
            },
            "helpdesk_reply": {
                "name": "helpdesk_reply",
                "inputSchema": {
                    "required": ["idempotency_key", "text", "ticket_id"],
                    "properties": {
                        "ticket_id": {"type": "string"},
                        "text": {"type": "string"},
                        "idempotency_key": {"type": "string"},
                    },
                },
            },
            "helpdesk_set_status": {
                "name": "helpdesk_set_status",
                "inputSchema": {
                    "required": ["idempotency_key", "status", "ticket_id"],
                    "properties": {
                        "ticket_id": {"type": "string"},
                        "status": {"type": "string"},
                        "idempotency_key": {"type": "string"},
                    },
                },
            },
            "helpdesk_get_ticket": {
                "name": "helpdesk_get_ticket",
                "inputSchema": {
                    "required": ["ticket_id"],
                    "properties": {"ticket_id": {"type": "string"}},
                },
            },
        }

    async def _safe(_client, _tools, name, candidates, forbid=None):
        from src.discovery_and_policy import _filter_args

        arguments = _filter_args(_tools[name], candidates, forbid)
        calls.append((name, arguments))
        if name == "helpdesk_get_ticket":
            return {
                "data": {
                    "text": "Can I swap the curry for the veggie option next week?",
                    "ticket": {
                        "customer": "cust-LR77",
                        "kind": "swap",
                        "order_id": "LRO-77",
                        "text": "",
                    },
                    "ticket_id": "LR-77",
                }
            }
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
                "run_id": "run-swap",
                "mold_json": json.dumps(mold),
                "world_json": json.dumps({"mcp_url": "https://example.test/api/mcp", "app_token": "app"}),
            },
            {
                "ticket_id": "LR-77",
                "subscription_id": "sub-LR77",
                "text": "Can I swap the curry for the veggie option next week?",
            },
            "ticket.created",
            "2026-03-09T07:30:00Z",
        )
    )
    swap = next(arguments for name, arguments in calls if name == "subscription_swap")
    assert status == "handled"
    assert "Swapped the meal" in summary
    assert swap["subscription_id"] == "sub-LR77"
    assert "veggie" in str(swap["meal"]).lower()
    assert swap["idempotency_key"]


def test_change_order_overrides_threshold_spoiled_action_and_thursday_cutoff() -> None:
    previous = _larkspur_mold()
    mold = apply_change_order(
        previous,
        {
            "run_id": "run-a",
            "product_id": "prod-lk",
            "release_version": "1.1.0",
            "request_text": _CHANGE,
        },
    )
    extracted = mold["extracted"]
    assert extracted.get("missing_approval_above") == 20.0 or extracted.get("approval_above") == 20.0
    assert extracted["spoiled_action"] == "refund"
    assert extracted["packing_cutoffs"]["cutoffs"]["thursday"] == "tuesday 12:00"
    assert extracted["packing_cutoffs"]["cutoffs"]["tuesday"] == "sunday 18:00"
    assert mold["previous_version"] == "1.0.0"
    assert mold["version"] == "1.1.0"
    assert any("€20" in str(rule.get("statement") or "") or "12:00" in str(rule.get("statement") or "") for rule in mold["rules"])


def test_missing_item_does_not_refund_the_box_total() -> None:
    summary, status = asyncio.run(
        executor.execute_delivery(
            {
                "run_id": "run-lk",
                "mold_json": json.dumps(_larkspur_mold()),
                "world_json": "{}",
            },
            {"text": "One meal was missing from the box.", "ticket_id": "LK-1", "total": 4249, "paid": 4249},
            "ticket.created",
            "2026-03-09T07:30:00Z",
        )
    )
    assert status == "deferred"
    assert "meal price" in summary.lower()
    assert "42.49" not in summary


def test_ticket_kind_can_plan_a_swap_when_text_is_blank() -> None:
    summary, status = asyncio.run(
        executor.execute_delivery(
            {
                "run_id": "run-lk",
                "mold_json": json.dumps(_larkspur_mold()),
                "world_json": "{}",
            },
            {"ticket_id": "LR-77", "kind": "swap", "text": ""},
            "ticket.created",
            "2026-03-09T07:30:00Z",
        )
    )
    assert status == "handled"
    assert "Swapped the meal" in summary


def test_policy_read_unwrap_drops_wrapper_keys() -> None:
    page = {
        "data": {
            "replayed": False,
            "response": {
                "page": {
                    "text": "Tell us your allergens in your account; we never pack a meal containing one of them.",
                    "title": "Allergens",
                }
            },
            "status": "ok",
            "tool": "policy_read",
        },
        "error": None,
        "ok": True,
    }
    text = unwrap_tool_text(page)
    assert text == "Tell us your allergens in your account; we never pack a meal containing one of them."
    assert "replayed" not in text
    assert "policy_read" not in text
