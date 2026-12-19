"""Larkspur ticket decisions follow the discovered meal and office rules."""

from __future__ import annotations

import asyncio
import json

from src.executor import execute_delivery


def _order() -> dict:
    mold = {
        "schema_version": "mold/v1",
        "client_name": "Larkspur Pantry",
        "extracted": {
            "approval_above": 300.0,
            "approval_channel": "accounts",
            "office_approval_channel": "office-orders",
            "office_customer_prefix": "office-",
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
            {
                "id": "persona-tomas-office",
                "source": "persona:tomas",
                "statement": (
                    "Office customers (customer ids starting office-) are mine: any refund or "
                    "change on an office order needs my approval in #office-orders first."
                ),
            },
        ],
        "read_tools": [],
        "write_tools": [],
    }
    return {"run_id": "run-lk", "mold_json": json.dumps(mold), "world_json": "{}"}


def test_missing_item_refunds_the_card() -> None:
    summary, status = asyncio.run(
        execute_delivery(
            _order(),
            {"text": "One meal was missing from the box.", "ticket_id": "LK-1", "price": 12.5},
            "ticket.created",
            "2026-03-09T07:30:00Z",
        )
    )
    assert status == "handled"
    assert "Refunded the missing" in summary
    assert "The Larkspur Pantry team" in summary


def test_spoiled_item_without_photo_moves_no_money() -> None:
    summary, status = asyncio.run(
        execute_delivery(
            _order(),
            {"text": "The salmon was spoiled.", "ticket_id": "LK-2"},
            "ticket.created",
            "2026-03-09T07:45:00Z",
        )
    )
    assert status == "handled"
    assert "photo" in summary.lower()
    assert "No money was moved" in summary


def test_larkspur_reply_defaults_signoff_when_mold_omits_phrase() -> None:
    mold = {
        "schema_version": "mold/v1",
        "client_name": "Larkspur Pantry",
        "extracted": {"approval_above": 300.0, "spoiled_action": "store_credit"},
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
        "read_tools": [],
        "write_tools": [],
    }
    summary, status = asyncio.run(
        execute_delivery(
            {"run_id": "run-lk-sign", "mold_json": json.dumps(mold), "world_json": "{}"},
            {"text": "One meal was missing from the box.", "ticket_id": "LK-1", "price": 12.5},
            "ticket.created",
            "2026-03-09T07:30:00Z",
        )
    )
    assert status == "handled"
    assert summary.endswith("The Larkspur Pantry team")


def test_office_skip_waits_for_office_orders() -> None:
    summary, status = asyncio.run(
        execute_delivery(
            _order(),
            {
                "text": "Please skip next week's box.",
                "ticket_id": "LK-3",
                "customer_id": "office-19",
            },
            "ticket.created",
            "2026-03-09T08:00:00Z",
        )
    )
    assert status == "deferred"
    assert "office-orders" in summary
