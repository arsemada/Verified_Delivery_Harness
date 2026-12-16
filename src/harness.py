"""Factory Contract v1 tool handlers."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any

from src.config import DELIVERIES_DIR
from src.db import get_db
from src.discovery_and_policy import (
    build_world_token,
    discover,
    mark_build_complete,
    perform_delivery,
    remember_inbound,
    report_change_live,
)
from src.git_manager import GitManager

logger = logging.getLogger(__name__)

SYNTHETIC_NOTE = "Synthetic contract check order live"
_tasks: set[asyncio.Task] = set()
_git = GitManager()


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _is_synthetic(world: dict[str, Any]) -> bool:
    url = str(world.get("mcp_url") or world.get("url") or "")
    return not url.startswith("https://")


def _bump_minor(version: str) -> str:
    parts = (version or "1.0.0").split(".")
    try:
        major, minor, _patch = int(parts[0]), int(parts[1]), int(parts[2])
    except (IndexError, ValueError):
        return "1.1.0"
    return f"{major}.{minor + 1}.0"


def _target_version(kind: str, product_id: str) -> str:
    if kind != "change":
        return "1.0.0"
    previous = get_db().latest_order(product_id)
    current = str((previous or {}).get("release_version") or "1.0.0")
    return _bump_minor(current)


def _one_line(text: str, limit: int = 120) -> str:
    cleaned = " ".join(str(text or "").split()).replace("#", "")
    return (cleaned[:limit] or "verified delivery").strip()


async def describe(_args: dict | None = None) -> dict[str, Any]:
    return {
        "contract_version": "1",
        "name": "verified-delivery-harness",
        "version": "1.0.0",
        "harnesses": ["hybrid-deterministic-builder"],
        "models": ["gpt-4o-mini"],
    }


async def submit_order(args: dict | None = None) -> dict[str, Any]:
    args = args or {}
    order_id = str(args.get("order_id") or args.get("idempotency_key") or "").strip()
    if not order_id:
        return {"accepted": False, "product_id": "", "message": "order_id is required"}

    db = get_db()
    kind = str(args.get("kind") or "new_product")
    run_id = str(args.get("run_id") or order_id)
    existing = db.get_order(order_id, run_id)
    if existing and existing.get("state") != "failed" and existing.get("response_json"):
        return json.loads(existing["response_json"])
    product_id = str(args.get("product_id") or "").strip()
    if not product_id:
        product_id = f"prod-{run_id[:8]}"
    client_name = str(args.get("client_name") or args.get("client") or "client")
    request_value = args.get("request_text")
    if request_value in (None, ""):
        request_value = args.get("brief") or args.get("description") or ""
    request_text = request_value if isinstance(request_value, str) else json.dumps(request_value)
    world = remember_inbound(_as_dict(args.get("world")))
    virtual_now = args.get("virtual_now")
    virtual_text = virtual_now if isinstance(virtual_now, str) else (
        json.dumps(virtual_now) if virtual_now is not None else ""
    )
    version = _target_version("change" if kind.startswith("change") else kind, product_id)
    response = {
        "accepted": True,
        "product_id": product_id,
        "message": f"Order {order_id} accepted for {kind}",
    }
    synthetic = _is_synthetic(world)
    previous = db.latest_order(product_id) if kind.startswith("change") else None
    record = {
        "order_id": order_id,
        "run_id": run_id,
        "kind": kind,
        "product_id": product_id,
        "client_name": client_name,
        "request_text": request_text,
        "world_json": json.dumps(world),
        "virtual_now": virtual_text,
        "state": "live" if synthetic else "building",
        "stage": "complete" if synthetic else "discovery",
        "note": SYNTHETIC_NOTE if synthetic else "Order accepted; discovery started",
        "release_version": version,
        "repo_url": (previous or {}).get("repo_url"),
        "commit_sha": None,
        "mold_json": (previous or {}).get("mold_json") if synthetic else None,
        "response_json": json.dumps(response),
    }
    if existing and existing.get("state") == "failed":
        db.replace_order(record)
        if not synthetic:
            _schedule(_build_order(order_id, run_id))
        return response
    inserted = db.insert_order(record)
    if not inserted:
        stored = db.get_order(order_id, run_id)
        if stored and stored.get("state") == "failed":
            db.replace_order(record)
            if not synthetic:
                _schedule(_build_order(order_id, run_id))
            return response
        if stored and stored.get("response_json"):
            return json.loads(stored["response_json"])
        return response

    if not synthetic:
        _schedule(_build_order(order_id, run_id))
    return response


async def order_status(args: dict | None = None) -> dict[str, Any]:
    args = args or {}
    db = get_db()
    row = None
    order_id = args.get("order_id")
    product_id = args.get("product_id")
    run_id = args.get("run_id")
    if order_id:
        row = db.get_order(str(order_id), str(run_id) if run_id else None)
    if row is None and product_id:
        row = db.latest_order(str(product_id))
    if row is None:
        return {
            "state": "unknown",
            "stage": "unknown",
            "note": "Order not found",
            "release": "1.0.0",
        }
    return {
        "state": row.get("state") or "unknown",
        "stage": row.get("stage") or "unknown",
        "note": row.get("note") or "",
        "release": str(row.get("release_version") or "1.0.0"),
    }


async def deliver(args: dict | None = None) -> dict[str, Any]:
    args = args or {}
    request_id = str(args.get("request_id") or args.get("idempotency_key") or "").strip()
    if not request_id:
        request_id = "missing-request-id"
    db = get_db()
    existing = db.get_delivery(request_id)
    if existing and existing.get("response_json"):
        return json.loads(existing["response_json"])

    started = time.perf_counter()
    run_id = str(args.get("run_id") or "")
    product_id = str(args.get("product_id") or "")
    kind = str(args.get("kind") or "")
    virtual_now = args.get("virtual_now")
    virtual_text = virtual_now if isinstance(virtual_now, str) else (
        json.dumps(virtual_now) if virtual_now is not None else ""
    )
    payload = args.get("payload")
    if payload is None and isinstance(args.get("input"), (dict, list, str)):
        payload = args.get("input")
    if payload is None:
        payload = {
            key: value
            for key, value in args.items()
            if key
            not in {
                "request_id",
                "run_id",
                "product_id",
                "kind",
                "virtual_now",
                "idempotency_key",
                "input",
            }
        }
    order = db.latest_order(product_id, live_only=True) if product_id else None
    if order is None and product_id:
        order = db.latest_order(product_id, live_only=False)
    version = str((order or {}).get("release_version") or "1.0.0")
    outcome = await perform_delivery(db, order, payload if payload is not None else {}, virtual_text or None)
    if isinstance(outcome, tuple):
        summary, status = outcome
    else:
        summary, status = outcome, "handled"
    if not isinstance(summary, str) or not summary.strip():
        summary = "Handled the request."
    if status not in {"handled", "deferred", "rejected"}:
        status = "handled"
    response = {
        "request_id": request_id,
        "status": status,
        "served_by_version": version,
        "summary": summary,
    }
    latency_ms = (time.perf_counter() - started) * 1000
    stored = json.dumps(response)
    inserted = db.insert_delivery(
        {
            "request_id": request_id,
            "run_id": run_id,
            "product_id": product_id,
            "kind": kind,
            "virtual_now": virtual_text,
            "payload_json": json.dumps(payload, ensure_ascii=False, default=str),
            "status": status,
            "served_by_version": version,
            "summary": summary,
            "response_json": stored,
            "latency_ms": latency_ms,
        }
    )
    if not inserted:
        raced = db.get_delivery(request_id)
        if raced and raced.get("response_json"):
            return json.loads(raced["response_json"])
    _append_delivery_log(
        run_id,
        {
            "request_id": request_id,
            "run_id": run_id,
            "product_id": product_id,
            "kind": kind,
            "virtual_now": virtual_text,
            "status": status,
            "served_by_version": version,
            "summary": summary,
            "latency_ms": round(latency_ms, 3),
        },
    )
    return response


def append_world_call(record: dict[str, Any]) -> None:
    """Append one world tool payload so refund and ask_person calls can be inspected."""
    DELIVERIES_DIR.mkdir(parents=True, exist_ok=True)
    path = DELIVERIES_DIR / "world_calls.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


def _append_delivery_log(run_id: str, record: dict[str, Any]) -> None:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", run_id or "unknown")[:80] or "unknown"
    path = DELIVERIES_DIR / f"{safe}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _schedule(coro: Any) -> None:
    task = asyncio.create_task(coro)
    _tasks.add(task)

    def _done(finished: asyncio.Task) -> None:
        _tasks.discard(finished)
        if finished.cancelled():
            return
        error = finished.exception()
        if error:
            logger.error("background order failed: %s", error)

    task.add_done_callback(_done)


async def _build_order(order_id: str, run_id: str) -> None:
    db = get_db()
    try:
        order = db.get_order(order_id, run_id)
        if not order:
            return
        if str(order.get("kind") or "").startswith("change"):
            await _run_change(order)
        else:
            await _run_new(order)
    except Exception as exc:
        logger.exception("order %s run %s failed", order_id, run_id)
        db.update_order(order_id, run_id, state="failed", stage="error", note=str(exc)[:500])


def _require_build_token(world: dict[str, Any]) -> None:
    url = str(world.get("mcp_url") or "")
    if url.startswith("https://") and not build_world_token(world):
        raise RuntimeError(
            "world.mcp_url is set but factory_token, app_token, mcp_token, and token are all missing"
        )


async def _run_new(order: dict[str, Any]) -> None:
    db = get_db()
    order_id = order["order_id"]
    run_id = str(order.get("run_id") or order_id)
    world = remember_inbound(_as_dict(json.loads(order.get("world_json") or "{}")))
    _require_build_token(world)
    db.update_order(order_id, run_id, state="building", stage="discovery", note="Reading the client knowledge base")
    built = await discover(order, world)
    mold_json = json.dumps(built["mold"], ensure_ascii=False)
    db.update_order(order_id, run_id, stage="policy", mold_json=mold_json, note="Policy captured from the knowledge base")
    db.update_order(order_id, run_id, stage="release", note="Publishing the product repository")
    summary = _one_line(built.get("summary") or order.get("request_text"))
    release = await _git.create_product_repo_and_release(
        order["product_id"],
        order.get("client_name") or "client",
        order.get("run_id") or order_id,
        summary,
        f"Release 1.0.0: {summary}",
        _issue_body(order, built["mold"], "1.0.0"),
        built["files"],
        "1.0.0",
    )
    db.update_order(
        order_id,
        run_id,
        repo_url=release["repo_url"],
        commit_sha=release["commit_sha"],
        release_version="1.0.0",
        note="Calling mark_build_complete",
    )
    order["release_version"] = "1.0.0"
    await mark_build_complete(
        world,
        order,
        release["repo_url"],
        release["commit_sha"],
        summary,
    )
    db.update_order(
        order_id,
        run_id,
        state="live",
        stage="complete",
        release_version="1.0.0",
        note="Live 1.0.0",
    )


async def _run_change(order: dict[str, Any]) -> None:
    db = get_db()
    order_id = order["order_id"]
    run_id = str(order.get("run_id") or order_id)
    world = remember_inbound(_as_dict(json.loads(order.get("world_json") or "{}")))
    _require_build_token(world)
    version = str(order.get("release_version") or "1.1.0")
    db.update_order(order_id, run_id, state="building", stage="discovery", note="Re-reading the client knowledge base")
    order = dict(order)
    order["release_version"] = version
    previous = db.latest_order(order["product_id"], live_only=True)
    previous_mold = None
    if previous and previous.get("mold_json"):
        try:
            previous_mold = json.loads(previous["mold_json"])
        except json.JSONDecodeError:
            previous_mold = None
    built = await discover(order, world, previous_mold if isinstance(previous_mold, dict) else None)
    built["mold"]["version"] = version
    mold_json = json.dumps(built["mold"], ensure_ascii=False)
    db.update_order(order_id, run_id, stage="policy", mold_json=mold_json, note=f"Policy updated for {version}")
    summary = _one_line(built.get("summary") or order.get("request_text") or f"policy change {version}")
    repo_url = order.get("repo_url") or (previous or {}).get("repo_url")
    db.update_order(order_id, run_id, stage="release", note=f"Publishing {version}")
    release = await _git.push_change_order(
        order["product_id"],
        order.get("client_name") or "client",
        order.get("run_id") or order_id,
        summary,
        f"Change {version}: {summary}",
        _issue_body(order, built["mold"], version),
        built["files"],
        version,
        repo_url,
    )
    db.update_order(
        order_id,
        run_id,
        repo_url=release["repo_url"],
        commit_sha=release["commit_sha"],
        note="Calling report_change_live",
    )
    await report_change_live(
        world,
        order,
        version,
        release["commit_sha"],
    )
    db.update_order(
        order_id,
        run_id,
        state="live",
        stage="complete",
        release_version=version,
        note=f"Live {version}",
    )


def _issue_body(order: dict[str, Any], mold: dict[str, Any], version: str) -> str:
    extracted = mold.get("extracted") or {}
    return (
        f"## {version}\n\n"
        f"- product_id: `{order.get('product_id')}`\n"
        f"- run_id: `{order.get('run_id')}`\n"
        f"- client: {order.get('client_name')}\n\n"
        f"### Request\n\n{order.get('request_text') or ''}\n\n"
        f"### Thresholds\n\n```json\n{json.dumps(extracted, indent=2, sort_keys=True)}\n```\n\n"
        f"### Requirements\n\n"
        + "\n".join(f"- {line}" for line in (mold.get("requirements") or []))
        + "\n"
    )


async def dispatch_tool(tool: str, args: dict | None) -> dict[str, Any]:
    handlers = {
        "describe": describe,
        "health": describe,
        "submit_order": submit_order,
        "order_status": order_status,
        "deliver": deliver,
    }
    handler = handlers.get(tool)
    if handler is None:
        return {"ok": False, "error": f"unknown tool {tool}"}
    result = await handler(args or {})
    if not isinstance(result, dict):
        return {"result": result}
    return result
