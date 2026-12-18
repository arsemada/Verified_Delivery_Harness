"""Local end-to-end smoke test for a client that is not Halden Trail."""

from __future__ import annotations

import asyncio
import json
import time

from src import config, executor
from src.db import Database
from src.harness import deliver, submit_order, wait_for_background

RUN = "run-larkspur-local"
PRODUCT = "prod-larkspur"

_PERSONAS = [
    {
        "id": "mina",
        "name": "Mina Cole",
        "role": "owner",
        "answers": {
            "scope": "The app handles grocery box problems for Larkspur Pantry.",
            "rules": "A damaged box is replaced for the customer.",
            "limits": "Money above the policy threshold waits for a person.",
            "schedule": "The daily summary lists open boxes and moves no money.",
            "errors": "Read calls may be tried again. Writes must keep the same key.",
            "idempotency": "A repeated request is recognized and does not pay again.",
            "webhook": "Approval decisions arrive as a webhook on the channel in the policy.",
            "reply": "Replies are short and signed Larkspur Pantry.",
        },
    },
    {
        "id": "otis",
        "name": "Otis Park",
        "role": "floor lead",
        "answers": {
            "scope": "Otis handles the floor exceptions that are not a normal box.",
            "rules": "An injury or a legal threat goes to a person with no payment.",
            "limits": "Otis does not set the dollar threshold.",
            "schedule": "Otis has no separate scheduled job.",
            "errors": "Otis retries nothing that already wrote money.",
            "idempotency": "Otis uses the same key the register already stored.",
            "webhook": "Otis reads the approval decision and does not ask twice.",
            "reply": "Otis keeps notes off the customer reply.",
        },
    },
]

_POLICY = [
    {
        "id": "boxes",
        "text": "A box credit above $40 waits for approval in #box-approvals. The window is 14 days.",
    }
]


def _world() -> dict:
    return {"personas": _PERSONAS, "policy_pages": _POLICY}


def _bind(monkeypatch, tmp_path) -> Database:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "LEDGER_PATH", tmp_path / "ledger" / "ledger.jsonl")
    monkeypatch.setattr(config, "DELIVERIES_DIR", tmp_path / "deliveries")
    store = Database(tmp_path / "harness.db")
    monkeypatch.setattr("src.harness.DELIVERIES_DIR", tmp_path / "deliveries")
    monkeypatch.setattr("src.harness.get_db", lambda: store)
    monkeypatch.setattr("src.db.get_db", lambda: store)
    return store


def _order(order_id: str, kind: str, text: str) -> dict:
    return {
        "order_id": order_id,
        "run_id": RUN,
        "kind": kind,
        "product_id": PRODUCT,
        "client_name": "Larkspur Pantry",
        "request_text": text,
        "world": _world(),
        "virtual_now": "2026-12-19T15:00:00Z",
    }


def test_unknown_client_smoke(tmp_path, monkeypatch) -> None:
    store = _bind(monkeypatch, tmp_path)
    executor.reset_test_state()

    async def _scenario() -> None:
        started = time.perf_counter()
        accepted = await submit_order(
            _order("order-new", "new_product", "Build the Larkspur Pantry box desk.")
        )
        assert time.perf_counter() - started < 1.0
        assert accepted["accepted"] is True
        assert accepted["product_id"] == PRODUCT
        await wait_for_background()

        live = store.latest_order(PRODUCT, live_only=True)
        assert live is not None
        assert live["release_version"] == "1.0.0"
        assert live["state"] == "live"
        mold = json.loads(live["mold_json"])
        assert mold["schema_version"] == "mold/v1"
        assert mold["extracted"]["approval_above"] == 40.0
        assert mold["extracted"]["window_days"] == 14
        assert mold["extracted"]["approval_channel"] == "box-approvals"
        assert any(rule["source"] == "default" for rule in mold["defaults"])
        assert any(rule["source"].startswith("policy:") for rule in mold["rules"])
        assert any(rule["source"].startswith("persona:") for rule in mold["rules"])
        conversation = (tmp_path / mold["conversation_log"]).read_text(encoding="utf-8")
        assert "mina" in conversation
        assert "otis" in conversation

        ticket = await deliver(
            {
                "product_id": PRODUCT,
                "run_id": RUN,
                "request_id": "req-ticket",
                "kind": "ticket.created",
                "virtual_now": "2026-12-19T15:10:00Z",
                "payload": {"text": "The grocery box arrived damaged and crushed.", "ticket_id": "BX-1"},
            }
        )
        assert ticket["status"] == "handled"
        assert ticket["served_by_version"] == "1.0.0"
        assert "persona:mina" in ticket["summary"] or "policy:boxes" in ticket["summary"] or "Applied" in ticket["summary"]
        calls_after_ticket = executor._calls

        schedule = await deliver(
            {
                "product_id": PRODUCT,
                "run_id": RUN,
                "request_id": "req-schedule",
                "kind": "schedule.daily_summary",
                "virtual_now": "2026-12-19T15:20:00Z",
                "payload": {"name": "daily_summary"},
            }
        )
        assert schedule["status"] == "handled"
        assert "No payment was made" in schedule["summary"]
        assert schedule["served_by_version"] == "1.0.0"

        replay = await deliver(
            {
                "product_id": PRODUCT,
                "run_id": RUN,
                "request_id": "req-ticket",
                "kind": "ticket.created",
                "virtual_now": "2026-12-19T15:30:00Z",
                "payload": {"text": "please pay again"},
            }
        )
        assert replay == ticket
        assert executor._calls == calls_after_ticket + 1

        barrier = asyncio.Event()
        executor._test_barrier = barrier
        held = asyncio.create_task(
            deliver(
                {
                    "product_id": PRODUCT,
                    "run_id": RUN,
                    "request_id": "req-inflight",
                    "kind": "ticket.created",
                    "virtual_now": "2026-12-19T16:00:00Z",
                    "payload": {"text": "The grocery box arrived damaged and crushed."},
                }
            )
        )
        for _ in range(50):
            if executor._calls > calls_after_ticket + 1:
                break
            await asyncio.sleep(0.01)
        assert executor._calls > calls_after_ticket + 1
        assert not held.done()

        changed = await submit_order(
            _order(
                "order-change",
                "change",
                "The approval limit drops to $25. Everything else stays the same.",
            )
        )
        assert changed["accepted"] is True
        await wait_for_background()
        barrier.set()
        inflight = await held
        assert inflight["served_by_version"] == "1.0.0"

        successor = store.latest_order(PRODUCT, live_only=True)
        assert successor is not None
        assert successor["release_version"] == "1.1.0"
        assert successor["order_id"] == "order-change"
        updated = json.loads(successor["mold_json"])
        assert updated["extracted"]["approval_above"] == 25.0
        assert updated["previous_version"] == "1.0.0"
        assert updated["extracted"]["window_days"] == 14

        nxt = await deliver(
            {
                "product_id": PRODUCT,
                "run_id": RUN,
                "request_id": "req-after",
                "kind": "ticket.created",
                "virtual_now": "2026-12-19T17:00:00Z",
                "payload": {"text": "The grocery box arrived damaged and crushed."},
            }
        )
        assert nxt["served_by_version"] == "1.1.0"

        stages = [
            json.loads(line)["stage"]
            for line in (tmp_path / "ledger" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        for stage in ("discovery", "policy", "gate", "release", "change_live"):
            assert stage in stages
        assert (tmp_path / "ledger" / "gate_results.jsonl").is_file()

    try:
        asyncio.run(_scenario())
    finally:
        executor.reset_test_state()
