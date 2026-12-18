"""Relay polling loop for a Factory Contract v1 endpoint."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from typing import Any

import httpx

from src.config import require_env
from src.db import get_db
from src.discovery_and_policy import settle_approval
from src.harness import describe, dispatch_tool
from src.mcp_client import AsyncMCPClient, MCPError

logger = logging.getLogger(__name__)
_inbox_slots = asyncio.Semaphore(10)
_inbox_tasks: set[asyncio.Task] = set()
# Server holds endpoint_inbox_next for wait_s (max 25) and then returns item=null.
# The HTTP read timeout has to be longer than that hold, or httpx raises ReadTimeout
# and the session reset can drop an order that arrives during the new handshake.
_INBOX_WAIT_S = 20
_INBOX_READ_TIMEOUT_S = 120.0


def _item_from(result: Any) -> dict[str, Any] | None:
    if not isinstance(result, dict):
        return None
    if "item" in result:
        item = result.get("item")
        return item if isinstance(item, dict) else None
    if result.get("message_id"):
        return result
    return None


def _object(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip().startswith("{"):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _arguments(item: dict[str, Any]) -> dict[str, Any]:
    args: dict[str, Any] = {}
    for key in ("args", "arguments", "input"):
        parsed = _object(item.get(key))
        if parsed is not None:
            args = parsed
            break
    for key in (
        "order_id",
        "run_id",
        "product_id",
        "request_id",
        "kind",
        "world",
        "payload",
        "virtual_now",
        "client_name",
        "request_text",
        "brief",
        "idempotency_key",
    ):
        if key in item and key not in args:
            args[key] = item[key]
    return args


async def dispatch_message(item: dict[str, Any]) -> dict[str, Any]:
    kind = str(item.get("kind") or "").lower()
    tool = item.get("tool") or item.get("name")
    tool_name = str(tool).strip() if tool else ""
    args = _arguments(item)
    webhook_type = item.get("type") if kind == "webhook" else None
    logger.info("inbox kind=%s tool=%s webhook_type=%s", kind or "-", tool_name or "-", webhook_type or "-")

    if kind == "webhook":
        return await _handle_webhook(item)
    if kind == "probe":
        return {"status": "ok", "body": await describe({})}
    if kind in {"health", ""} and tool_name in {"", "describe", "health"}:
        return await describe(args)
    if kind == "health":
        return await dispatch_tool(tool_name or "describe", args)
    if kind == "call" or tool_name:
        return await dispatch_tool(tool_name or "describe", args)
    return await describe({})


async def _handle_webhook(item: dict[str, Any]) -> dict[str, Any]:
    from src.db import get_db as database

    db = database()
    body = _object(item.get("body")) or {}
    data = body.get("data") if isinstance(body.get("data"), dict) else {}
    event_type = str(item.get("type") or item.get("event") or body.get("type") or data.get("type") or "")
    webhook_id = str(
        item.get("webhook_id") or body.get("webhook_id") or data.get("webhook_id") or item.get("message_id") or ""
    )
    if webhook_id:
        first_time = db.mark_webhook(webhook_id, event_type)
        if not first_time:
            logger.info("duplicate webhook %s", webhook_id)
            return {"ok": True, "duplicate": True}
    await settle_approval(db, {**item, **body, **data}, event_type)
    return {"ok": True}


async def _reply(client: AsyncMCPClient, message_id: str, payload: dict[str, Any]) -> None:
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            await client.call_tool("endpoint_reply", {"message_id": message_id, **payload})
            return
        except Exception as exc:
            last_error = exc
            logger.warning("endpoint_reply failed (%s/3): %s", attempt + 1, exc)
            await asyncio.sleep(0.5 * (attempt + 1))
    if last_error:
        raise last_error


async def handle_item(client: AsyncMCPClient, item: dict[str, Any]) -> None:
    message_id = str(item.get("message_id") or "").strip()
    if not message_id:
        logger.warning("inbox item had no message_id")
        return
    try:
        await client.call_tool("endpoint_inbox_ack", {"message_id": message_id})
    except Exception:
        logger.exception("ack failed for %s", message_id)

    cached = get_db().get_reply(message_id)
    if cached is not None:
        await _reply(client, message_id, {"output": cached})
        return

    try:
        output = await dispatch_message(item)
    except Exception:
        logger.exception("handler failed for %s", message_id)
        await _reply(
            client,
            message_id,
            {"error": {"code": "handler_failed", "message": "The handler failed before it could answer."}},
        )
        return

    if not isinstance(output, dict):
        output = {"result": output}
    get_db().save_reply(message_id, output)
    await _reply(client, message_id, {"output": output})


async def _recover_poll(client: AsyncMCPClient, exc: BaseException) -> None:
    """Reset the MCP session after a poll failure and keep the loop alive."""
    logger.warning("relay poll failed (%s); resetting session: %s", type(exc).__name__, exc)
    client.session_id = None
    try:
        await client.reset_session()
    except Exception as reset_exc:
        logger.warning("session reset failed: %s", reset_exc)
        client.session_id = None
    await asyncio.sleep(1)


async def _run_item(client: AsyncMCPClient, item: dict[str, Any]) -> None:
    async with _inbox_slots:
        await handle_item(client, item)


async def run() -> None:
    if sys.version_info < (3, 11):
        raise SystemExit("Python 3.11+ is required")
    url = require_env("SIMHOURS_RELAY_URL")
    key = require_env("SIMHOURS_RELAY_KEY")
    get_db()
    # Read timeout is 120s. The inbox wait is 20s, so an idle poll returns
    # before httpx gives up and the session stays up.
    client = AsyncMCPClient(url, key, timeout=_INBOX_READ_TIMEOUT_S, retry_transient=False)
    logger.info("verified delivery harness polling the relay")
    try:
        while True:
            try:
                result = await client.call_tool("endpoint_inbox_next", {"wait_s": _INBOX_WAIT_S})
                item = _item_from(result)
                if not item:
                    logger.info("inbox poll returned no item")
                    continue
                task = asyncio.create_task(_run_item(client, item))
                _inbox_tasks.add(task)
                task.add_done_callback(_inbox_tasks.discard)
            except asyncio.CancelledError:
                raise
            except httpx.TimeoutException:
                # An idle long-poll can outlive wait_s. Keep the session so a
                # change order is not dropped during a handshake.
                logger.warning("inbox poll timed out; keeping the session")
                await asyncio.sleep(1)
                continue
            except (httpx.ConnectError, MCPError) as exc:
                await _recover_poll(client, exc)
            except Exception as exc:
                await _recover_poll(client, exc)
    finally:
        await client.aclose()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        logger.info("relay worker stopped")


if __name__ == "__main__":
    main()
