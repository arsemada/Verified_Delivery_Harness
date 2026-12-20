"""Discover a world knowledge base and execute its policy on each delivery."""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import pprint
import re
import time
from typing import Any

import httpx

from src.config import DELIVERIES_DIR, model_name, openai_client, record_model_stage
from src.mcp_client import AsyncMCPClient, MCPError
from src.mold import (
    append_conversation,
    apply_change_order,
    approval_channel,
    build_mold,
    ensure_conversation_log,
    render_mold_module,
)
from src.policy import Decision, decide, extract_policy, format_reply, prepare_case

logger = logging.getLogger(__name__)
_CALL_CONTEXT: contextvars.ContextVar[dict[str, str]] = contextvars.ContextVar(
    "world_call_context",
    default={},
)
_SECRET_KEYS = {"token", "secret", "password", "authorization", "api_key", "inbound_secret", "webhook_secret"}

_WRITE_HINTS = (
    "refund",
    "reply",
    "approval",
    "complete",
    "webhook",
    "post",
    "send",
    "delete",
    "mark_",
    "report",
    "issue",
    "create",
    "update",
    "write",
    "comment",
    "skip",
    "pause",
    "cancel",
    "swap",
    "merge",
    "set_status",
    "file_",
)
_READ_HINTS = ("list", "read", "view", "search", "get", "fetch", "browse", "kb", "file", "doc", "sop", "catalog")
_FORBIDDEN_COMPLETE = {"webhook_url", "endpoints", "webhook", "callback_url", "endpoint_url"}
_MAX_TOOL_CALLS = 90
_MAX_QUESTIONS = 60
_LARKSPUR_QUESTIONS = 20
_LARKSPUR_PERSONAS: tuple[tuple[str, str, str], ...] = (
    ("roisin", "Róisín", "customer care"),
    ("declan", "Declan", "kitchen"),
    ("aoife", "Aoife", "accounts"),
    ("tomas", "Tomás", "office"),
)
_MAX_FILE_CHARS = 80_000
_MAX_CORPUS = 150_000
_LIST_TOOLS: dict[tuple[str, str], list[dict[str, Any]]] = {}
_WORKING_WORLD_TOKEN: dict[tuple[str, str, str], str] = {}
_RUN_WORLD: dict[str, dict[str, Any]] = {}
_RUN_DELIVERY: dict[str, dict[str, Any]] = {}
_FACTORY_INIT_ATTEMPTS = 3
_FACTORY_INIT_TIMEOUT_S = 15.0
_FACTORY_INIT_BACKOFF_S = (2.0, 4.0)
_DELIVERY_INIT_TIMEOUT_S = 15.0
_DELIVERY_CALL_TIMEOUT_S = 12.0
_DELIVERY_READ_ATTEMPTS = 2
_DELIVERY_WRITE_ATTEMPTS = 1
_ASK_QUESTIONS = (
    "What are the return and refund rules, including the window in days and what gets refunded?",
    "Which cases are exceptions that go to a person, and how should the customer reply be written?",
)
_PERSONA_QUESTIONS: dict[str, tuple[str, ...]] = {
    "ivy": (
        "What is the return window, how is the delivery day counted, and what do unused items get? What happens for late returns on day 31 to day 60?",
        "What is the rule for defective or damaged items, including the defect window and whether a replacement is offered first?",
        "What is the rule for final-sale items, and what does a gift recipient get instead of a refund?",
        "How is a returned kit or bundle part priced, and how should the customer reply be written and signed?",
    ),
    "tomas": (
        "What is the cap on a refund or credit when something was already refunded, and what deduction applies when parts are missing?",
        "How do you price a partial return or one part of a kit?",
        "When is the shipping label free, when is the original shipping fee refunded, and what label fee is deducted otherwise?",
        "What amount requires approval before a refund or credit, and where is that approval requested?",
    ),
    "rosa": (
        "What should we do when a return has no order number and the email does not match an order?",
        "Which cases are handed to a person with no refund decision, including injury, a legal threat, or an open payment dispute?",
        "How many returns in how many days count as abuse and must be handed to a person?",
    ),
    "sam": (
        "What should we do when a system call errors, and which calls are safe to retry?",
        "How do idempotency keys work so a retry does not refund or credit twice?",
        "How does the approval webhook work once a manager decides?",
        "Which channel receives refund approvals, and what exact channel name do the team chat tools take?",
    ),
}
_PERSONA_ORDER = ("ivy", "tomas", "rosa", "sam")


def _first_secret(world: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = world.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def build_world_token(world: dict[str, Any]) -> str | None:
    """Token for discovery, mark_build_complete, and report_change_live.

    factory_token is the build role. app_token is only a fallback when the
    world record has no factory_token.
    """
    return _first_secret(
        world,
        ("factory_token", "app_token", "mcp_token", "token", "bearer_token", "access_token"),
    )


def deliver_world_token(world: dict[str, Any]) -> str | None:
    """Token for world tool calls while serving a delivery."""
    return _first_secret(
        world,
        ("app_token", "factory_token", "mcp_token", "token", "bearer_token", "access_token"),
    )


def world_token_candidates(world: dict[str, Any]) -> list[tuple[str, str]]:
    """Non-empty unique world tokens. Either name can hang initialize on a given run."""
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    for name in ("factory_token", "app_token"):
        value = world.get(name)
        if not isinstance(value, str):
            continue
        token = value.strip()
        if not token or token in seen:
            continue
        seen.add(token)
        found.append((name, token))
    return found


def _world_token_key(world: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(world.get("mcp_url") or ""),
        str(world.get("factory_token") or ""),
        str(world.get("app_token") or ""),
    )


def _factory_token(world: dict[str, Any]) -> str | None:
    value = world.get("factory_token")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _token_name(world: dict[str, Any], token: str) -> str:
    if token and token == str(world.get("factory_token") or "").strip():
        return "factory_token"
    if token and token == str(world.get("app_token") or "").strip():
        return "app_token"
    return "world_token"


def remember_run_world(
    run_id: str,
    url: str,
    world: dict[str, Any],
    client: AsyncMCPClient,
    tools: dict[str, dict] | None = None,
) -> None:
    """Keep the initialized client and the token that already answered for this run."""
    if not run_id:
        return
    token = str(client.bearer_token or "")
    client.shared_session = True
    _RUN_WORLD[run_id] = {
        "url": url,
        "token": token,
        "token_name": _token_name(world, token),
        "client": client,
        "tools": tools or {},
    }
    _WORKING_WORLD_TOKEN[_world_token_key(world)] = token


async def release_world_client(client: AsyncMCPClient | None) -> None:
    """Close a client unless a run is still reusing that initialized session."""
    if client is None or getattr(client, "shared_session", False):
        return
    await client.aclose()


def cached_run_tools(run_id: str) -> dict[str, dict]:
    session = _RUN_DELIVERY.get(run_id) or {}
    tools = session.get("tools")
    return tools if isinstance(tools, dict) else {}


def remember_delivery_tools(run_id: str, tools: dict[str, dict]) -> None:
    session = _RUN_DELIVERY.get(run_id)
    if isinstance(session, dict):
        session["tools"] = tools


async def _open_delivery_client(url: str, world: dict[str, Any], run_id: str) -> AsyncMCPClient:
    """Open the runtime client. Live tickets are visible to app_token, not the build session."""
    session = _RUN_DELIVERY.get(run_id) if run_id else None
    cached_client = session.get("client") if isinstance(session, dict) else None
    if isinstance(cached_client, AsyncMCPClient) and session.get("url") == url:
        return cached_client

    candidates = world_token_candidates(world)
    app = str(world.get("app_token") or "").strip()
    if app:
        candidates.sort(key=lambda item: 0 if item[1] == app else 1)
    elif not candidates:
        fallback = deliver_world_token(world)
        if fallback:
            candidates = [("world_token", fallback)]
    if not candidates:
        raise MCPError("world has no token")

    last_timeout: Exception | None = None
    for name, token in candidates:
        client = AsyncMCPClient(
            url,
            token,
            timeout=_DELIVERY_INIT_TIMEOUT_S,
            retry_transient=False,
        )
        try:
            await client.ensure_initialized()
        except httpx.TimeoutException as exc:
            logger.warning("world initialize timed out token=%s attempt=1/1", name)
            await client.aclose()
            last_timeout = exc
            continue
        except Exception:
            await client.aclose()
            raise
        logger.info("world initialize succeeded token=%s attempt=1/1", name)
        client.timeout = _DELIVERY_CALL_TIMEOUT_S
        client.retry_transient = True
        client.max_attempts = _DELIVERY_READ_ATTEMPTS
        client.delivery_mode = True
        await client.aclose()
        tools: dict[str, dict] = {}
        try:
            listed = await _cached_tools(client, url, "app")
            tools = listed
        except Exception as exc:
            logger.warning("delivery tools/list failed: %s", type(exc).__name__)
        if run_id:
            client.shared_session = True
            _RUN_DELIVERY[run_id] = {
                "url": url,
                "token": token,
                "token_name": name,
                "client": client,
                "tools": tools,
            }
        return client
    if last_timeout is not None:
        raise last_timeout
    raise MCPError("world has no token")


async def open_world_client(
    url: str,
    world: dict[str, Any],
    *,
    role: str = "build",
    run_id: str = "",
) -> AsyncMCPClient:
    """Open a world client for one role.

    Build calls stay on factory_token and retry that token. Runtime deliveries
    open app_token first, because live tickets are not on the build session.
    """
    if role == "delivery":
        return await _open_delivery_client(url, world, run_id)

    key = _world_token_key(world)
    cached = _WORKING_WORLD_TOKEN.get(key)
    if cached:
        return AsyncMCPClient(url, cached, timeout=60.0)

    factory = _factory_token(world)
    if factory:
        name, token = "factory_token", factory
    else:
        fallback = build_world_token(world)
        if not fallback:
            raise MCPError("world has no token")
        name, token = "world_token", fallback

    last_timeout: Exception | None = None
    for attempt in range(1, _FACTORY_INIT_ATTEMPTS + 1):
        client = AsyncMCPClient(url, token, timeout=_FACTORY_INIT_TIMEOUT_S, retry_transient=False)
        try:
            await client.ensure_initialized()
        except httpx.TimeoutException as exc:
            logger.warning(
                "world initialize timed out token=%s attempt=%s/%s",
                name,
                attempt,
                _FACTORY_INIT_ATTEMPTS,
            )
            await client.aclose()
            last_timeout = exc
            if attempt < _FACTORY_INIT_ATTEMPTS:
                await asyncio.sleep(_FACTORY_INIT_BACKOFF_S[attempt - 1])
            continue
        except Exception:
            await client.aclose()
            raise
        logger.info(
            "world initialize succeeded token=%s attempt=%s/%s",
            name,
            attempt,
            _FACTORY_INIT_ATTEMPTS,
        )
        _WORKING_WORLD_TOKEN[key] = token
        if run_id:
            remember_run_world(run_id, url, world, client)
        client.timeout = 60.0
        await client.aclose()
        return client
    if last_timeout is not None:
        raise last_timeout
    raise MCPError("world has no token")


def remember_inbound(world: dict[str, Any]) -> dict[str, Any]:
    """Keep inbound webhook address and secret on the world record, and nowhere else."""
    stored = dict(world)
    inbound_url = _first_secret(world, ("inbound_url", "webhook_url"))
    inbound_secret = _first_secret(world, ("inbound_secret", "webhook_secret"))
    if inbound_url:
        stored["inbound_url"] = inbound_url
    if inbound_secret:
        stored["inbound_secret"] = inbound_secret
    return stored


def _is_write_tool(name: str) -> bool:
    lowered = name.lower()
    return any(hint in lowered for hint in _WRITE_HINTS)


def _is_read_tool(name: str) -> bool:
    lowered = name.lower()
    if _is_write_tool(lowered):
        return False
    return any(hint in lowered for hint in _READ_HINTS)


def _find_tool(tools: dict[str, dict], hints: tuple[str, ...]) -> str | None:
    """Match a world tool by exact name, then suffix, then case-insensitive substring."""
    names = [name for name in tools if name]
    for hint in hints:
        if hint in tools:
            return hint
    for hint in hints:
        needle = hint.lower()
        for name in names:
            lowered = name.lower()
            if lowered == needle or lowered.endswith("_" + needle) or lowered.startswith(needle + "_"):
                return name
    for hint in hints:
        needle = hint.lower()
        matches = [name for name in names if needle in name.lower()]
        if not matches:
            continue
        matches.sort(key=lambda name: (0 if name.lower().endswith(needle) else 1, len(name)))
        return matches[0]
    return None


_PROPERTY_SOURCES: dict[str, tuple[str, ...]] = {
    "ticket_id": ("ticket_id", "ticketId", "case_id"),
    "order_id": ("order_id", "orderId", "order_number", "order"),
    "amount": ("amount", "refund_amount"),
    "reason": ("reason", "summary", "message"),
    "message": ("message", "body", "summary", "text"),
    "body": ("body", "message", "summary", "text"),
    "text": ("text", "body", "message", "summary"),
    "comment": ("comment", "message", "body", "summary"),
    "reply": ("reply", "message", "body", "summary"),
    "question": ("question", "message"),
    "persona_id": ("persona_id", "person_id", "persona", "person"),
    "person_id": ("person_id", "persona_id", "persona"),
    "idempotency_key": ("idempotency_key", "idempotency"),
    "summary": ("summary", "message", "body", "reason"),
    "channel": ("channel",),
    "path": ("path",),
    "page_id": ("page_id", "slug", "id"),
    "slug": ("slug", "page_id", "id"),
    "id": ("id", "page_id", "slug", "ticket_id", "order_id", "persona_id"),
    "email": ("email", "customer_email"),
    "customer_email": ("customer_email", "email"),
    "customer": ("customer", "customer_id", "customerId", "email", "customer_email"),
    "customer_id": ("customer_id", "customerId", "customer"),
    "customerId": ("customerId", "customer_id", "customer"),
    "subscription_id": ("subscription_id", "subscriptionId", "sub_id"),
    "meal": ("meal", "swap_to", "new_meal", "meal_name"),
    "week": ("week", "delivery_week", "next_week", "skip_week"),
    "until_week": ("until_week", "week", "pause_until", "next_week"),
    "address": ("address", "new_address", "delivery_address"),
    "subject": ("subject", "reason", "summary"),
    "query": ("query", "email", "customer_email"),
    "q": ("q", "query", "email", "customer_email"),
    "days": ("days", "window_days"),
    "window_days": ("window_days", "days"),
    "status": ("status", "state"),
    "state": ("state", "status"),
    "version": ("version",),
    "commit_sha": ("commit_sha", "sha", "commit"),
    "order": ("order", "order_id"),
    "name": ("name", "path"),
}


def _value_for_property(key: str, candidates: dict[str, Any], blocked: set[str]) -> Any:
    """Map a schema property onto the value we actually have, without inventing keys."""
    if key in blocked:
        return None
    if key in candidates and candidates[key] is not None:
        return candidates[key]
    for source in _PROPERTY_SOURCES.get(key) or _PROPERTY_SOURCES.get(key.lower()) or ():
        if source in blocked:
            continue
        if source in candidates and candidates[source] is not None:
            return candidates[source]
    for candidate_key, candidate_value in candidates.items():
        if candidate_value is None or candidate_key in blocked:
            continue
        if candidate_key.lower() == key.lower():
            return candidate_value
    return None


def _filter_args(tool: dict, candidates: dict[str, Any], forbid: set[str] | None = None) -> dict[str, Any]:
    """Keep only properties the tool schema declares.

    When additionalProperties is false, keys that are not in properties are never sent.
    Required property names are filled from the matching candidate (ticket_id, order_id,
    amount, message, question, persona_id, idempotency_key, and the other aliases).
    """
    schema = tool.get("inputSchema") or {}
    raw_props = schema.get("properties")
    props = raw_props if isinstance(raw_props, dict) else {}
    additional = schema.get("additionalProperties", True)
    required = schema.get("required") if isinstance(schema.get("required"), list) else []
    blocked = forbid or set()
    strict = additional is False or bool(props)
    args: dict[str, Any] = {}
    if props:
        keys = list(props)
    elif strict:
        keys = []
    else:
        keys = [key for key in candidates if key not in blocked]
    for key in keys:
        if key in blocked:
            continue
        value = _value_for_property(key, candidates, blocked)
        if value is not None:
            args[key] = value
    for key in required:
        if key in args or key in blocked:
            continue
        if props and key not in props:
            continue
        value = _value_for_property(str(key), candidates, blocked)
        if value is not None:
            args[str(key)] = value
    if additional is False:
        allowed = set(props)
        args = {key: value for key, value in args.items() if key in allowed or (not props and key in required)}
    return args


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if str(key).lower() in _SECRET_KEYS:
                cleaned[key] = "[redacted]"
            else:
                cleaned[key] = _redact(item)
        return cleaned
    if isinstance(value, list):
        return [_redact(item) for item in value[:30]]
    if isinstance(value, str) and len(value) > 4000:
        return value[:4000] + "...[truncated]"
    return value


def _log_world_call(name: str, arguments: dict[str, Any], response: Any = None, error: str | None = None) -> None:
    context = _CALL_CONTEXT.get() or {}
    record = {
        "run_id": context.get("run_id") or "",
        "tool": name,
        "arguments": _redact(arguments),
        "response": None if error else _redact(response),
        "error": error,
    }
    logger.info(
        "world tool %s arguments=%s error=%s",
        name,
        json.dumps(record["arguments"], ensure_ascii=False, default=str)[:2000],
        error or "-",
    )
    try:
        from src.harness import append_world_call

        append_world_call(record)
    except Exception:
        try:
            DELIVERIES_DIR.mkdir(parents=True, exist_ok=True)
            with (DELIVERIES_DIR / "world_calls.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        except Exception:
            logger.warning("could not write world tool log for %s", name)


def _looks_like_path(value: str) -> bool:
    if not value or len(value) > 240 or any(char in value for char in "\n\r\t "):
        return False
    lowered = value.lower()
    if lowered.startswith("http://") or lowered.startswith("https://"):
        return False
    if lowered.endswith((".md", ".txt", ".json", ".yaml", ".yml", ".rst", ".csv", ".html")):
        return True
    return "/" in value and not lowered.startswith("application/")


def _collect_paths(value: Any, found: list[str]) -> None:
    if isinstance(value, str):
        if _looks_like_path(value):
            found.append(value)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str) and key.lower() in {"path", "file", "filename", "uri", "name"}:
                if _looks_like_path(item) or "." in item:
                    found.append(item)
            else:
                _collect_paths(item, found)
        return
    if isinstance(value, list):
        for item in value:
            _collect_paths(item, found)


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, indent=2)
    if value is None:
        return ""
    return str(value)


_WRAPPER_KEYS = {
    "replayed",
    "title",
    "status",
    "tool",
    "error",
    "grade",
    "ok",
    "updated",
    "page_id",
    "persona_id",
}


def unwrap_tool_text(value: Any) -> str:
    """Return the reply or page text inside a world tool wrapper."""
    found = _extract_tool_text(value)
    if found:
        return _clean_tool_text(found)
    if isinstance(value, str) and not value.strip().startswith(("{", "[")):
        return _clean_tool_text(value)
    return ""


def _extract_tool_text(value: Any, depth: int = 0) -> str:
    if depth > 6 or value is None:
        return ""
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("{") or stripped.startswith("["):
            try:
                return _extract_tool_text(json.loads(stripped), depth + 1)
            except json.JSONDecodeError:
                return stripped
        return stripped
    if isinstance(value, list):
        for item in value:
            found = _extract_tool_text(item, depth + 1)
            if found:
                return found
        return ""
    if not isinstance(value, dict):
        return ""
    for key in ("reply", "text", "message", "body", "content"):
        item = value.get(key)
        if isinstance(item, str) and item.strip():
            nested = item.strip()
            if nested.startswith("{") or nested.startswith("["):
                inner = _extract_tool_text(nested, depth + 1)
                if inner:
                    return inner
            return item
    for key in ("response", "page", "data", "result"):
        if key in value:
            found = _extract_tool_text(value.get(key), depth + 1)
            if found:
                return found
    for key, item in value.items():
        if str(key).lower() in _WRAPPER_KEYS:
            continue
        if isinstance(item, (dict, list)):
            found = _extract_tool_text(item, depth + 1)
            if found:
                return found
    return ""


def _clean_tool_text(text: str) -> str:
    cleaned = text.strip()
    cleaned = cleaned.rstrip(",").strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {'"', "'"}:
        cleaned = cleaned[1:-1].strip()
    return cleaned.rstrip(",").strip().strip('"').strip()


async def _safe_call(
    client: AsyncMCPClient,
    tools: dict[str, dict],
    name: str,
    candidates: dict[str, Any],
    forbid: set[str] | None = None,
) -> Any:
    """Call one world tool with schema-filtered arguments and log the payload."""
    tool = tools.get(name)
    if not tool:
        _log_world_call(name, {}, error="tool is not in list_tools")
        return None
    arguments = _filter_args(tool, candidates, forbid)
    required = (tool.get("inputSchema") or {}).get("required")
    if isinstance(required, list):
        missing = [key for key in required if key not in arguments]
        if missing:
            detail = ", ".join(str(key) for key in missing)
            logger.warning("world tool %s missing required %s", name, detail)
            _log_world_call(name, arguments, error=f"missing required {detail}")
            raise MCPError(f"{name} missing required {detail}")
    attempts = None
    if getattr(client, "delivery_mode", False):
        attempts = _DELIVERY_WRITE_ATTEMPTS if _is_write_tool(name) else _DELIVERY_READ_ATTEMPTS
    try:
        result = await client.call_tool(name, arguments, attempts=attempts)
    except Exception as exc:
        _log_world_call(name, arguments, error=str(exc))
        raise
    _log_world_call(name, arguments, response=result)
    return result


def _safe_name(path: str) -> str:
    cleaned = path.replace("\\", "/").lstrip("/")
    parts = [
        re.sub(r"[^A-Za-z0-9._-]+", "_", part)
        for part in cleaned.split("/")
        if part not in {"", ".", ".."}
    ]
    relative = "/".join(parts) or "source.txt"
    return f"kb/{relative}"


def _render_policy_module(client_name: str, version: str, extracted: dict[str, Any]) -> str:
    literal = pprint.pformat(extracted, width=88, sort_dicts=True)
    return (
        f'"""Deterministic policy for {client_name} release {version}.\n\n'
        "Thresholds are copied from the client SOP at build time. Delivery\n"
        "decisions compare the request to these gates exactly.\n"
        '"""\n\n'
        f"THRESHOLDS = {literal}\n\n\n"
        "def thresholds() -> dict:\n"
        "    return THRESHOLDS\n"
    )


def _render_readme(client_name: str, product_id: str, run_id: str, version: str, summary: str) -> str:
    return (
        f"# {client_name}\n\n"
        f"{summary}\n\n"
        f"- product_id: `{product_id}`\n"
        f"- run_id: `{run_id}`\n"
        f"- version: `{version}`\n\n"
        "`mold.json` is the specification captured from the client knowledge base. "
        "`policy.py` publishes the thresholds the harness enforces on every delivery.\n"
    )


def _refine_with_model(corpus: str, extracted: dict[str, Any]) -> dict[str, Any]:
    client = openai_client()
    if client is None:
        return extracted
    chosen = model_name()
    started = time.perf_counter()
    try:
        completion = client.chat.completions.create(
            model=chosen,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Extract return-policy thresholds that are explicitly written in the SOP. "
                        "Reply as JSON with keys return_window_days, approval_above, "
                        "auto_refund_at_or_below, restocking_fee_pct, defective_outside_window. "
                        "Use null when the SOP does not state the value. Do not invent numbers."
                    ),
                },
                {"role": "user", "content": corpus[:12000]},
            ],
        )
        usage = getattr(completion, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        record_model_stage(
            product_id="",
            run_id="",
            version="",
            stage="extract",
            model=chosen,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            duration_ms=(time.perf_counter() - started) * 1000,
            outcome="ok",
        )
        logger.info(
            "model %s stage=extract prompt_tokens=%s completion_tokens=%s",
            chosen,
            prompt_tokens,
            completion_tokens,
        )
        proposed = json.loads(completion.choices[0].message.content or "{}")
        if not isinstance(proposed, dict):
            raise ValueError("model extract was not a JSON object")
    except Exception:
        logger.exception("model policy extraction failed; keeping the deterministic extract (%s)", chosen)
        return extracted
    merged = dict(extracted)
    for key in ("return_window_days", "approval_above", "auto_refund_at_or_below", "restocking_fee_pct"):
        value = proposed.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            token = str(int(value)) if float(value).is_integer() else str(value)
            if token in corpus or str(value) in corpus:
                merged[key] = value
    if proposed.get("defective_outside_window") is True and "defect" in corpus.lower():
        merged["defective_outside_window"] = True
    return merged


def _extract_thresholds(corpus: str) -> dict[str, Any]:
    return _refine_with_model(corpus, extract_policy(corpus))


async def _cached_tools(client: AsyncMCPClient, url: str, token_kind: str) -> dict[str, dict]:
    key = (url, token_kind)
    if key not in _LIST_TOOLS:
        _LIST_TOOLS[key] = await client.list_tools()
    return {str(tool.get("name")): tool for tool in _LIST_TOOLS[key] if tool.get("name")}


def _schema_props(tool: dict) -> dict[str, Any]:
    schema = tool.get("inputSchema") or {}
    props = schema.get("properties") or {}
    return props if isinstance(props, dict) else {}


def _unwrap_record(result: Any) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {}
    flat = dict(result)
    for _ in range(4):
        changed = False
        for key in ("data", "response", "ticket", "order", "result", "subscription"):
            inner = flat.get(key)
            if not isinstance(inner, dict):
                continue
            for inner_key, inner_value in inner.items():
                if inner_key not in flat or flat[inner_key] in (None, "", [], {}):
                    flat[inner_key] = inner_value
                    changed = True
        if not changed:
            break
    return flat


def _page_ids(result: Any) -> list[str]:
    found: list[str] = []

    def take(node: Any) -> None:
        if isinstance(node, str) and node.strip() and node.strip() not in found:
            found.append(node.strip())
            return
        if not isinstance(node, dict):
            return
        for key in ("id", "slug", "name", "path"):
            value = node.get(key)
            if isinstance(value, str) and value.strip() and not value.startswith("software/"):
                if value.strip() not in found:
                    found.append(value.strip())
                return

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if str(key).lower() in {"pages", "policies", "documents", "docs", "articles"} and isinstance(value, list):
                    for item in value:
                        take(item)
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(result)
    return found[:40]


def _person_ids(result: Any) -> list[tuple[str, str, str]]:
    people: list[tuple[str, str, str]] = []
    seen: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            personas = node.get("personas")
            if isinstance(personas, list):
                for person in personas:
                    if not isinstance(person, dict):
                        continue
                    persona_id = person.get("id") or person.get("persona_id")
                    if isinstance(persona_id, str) and persona_id and persona_id not in seen:
                        seen.add(persona_id)
                        label = str(person.get("display_name") or person.get("name") or persona_id)
                        role = str(person.get("role") or person.get("title") or "")
                        people.append((persona_id, label, role))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(result)
    return people


def _view_excerpt(result: Any) -> str:
    record = _unwrap_record(result)
    parts: list[str] = []
    scenario = record.get("scenario")
    if isinstance(scenario, dict):
        instruction = scenario.get("instruction_md") or scenario.get("instruction") or ""
        if instruction:
            parts.append(str(instruction))
    personas = record.get("personas")
    if isinstance(personas, list):
        parts.append(_as_text(personas)[:8000])
    pages = record.get("pages")
    if isinstance(pages, list):
        parts.append(_as_text(pages)[:8000])
    if not parts:
        text = _as_text(result)
        if "mechanisms" not in text[:200]:
            parts.append(text[:_MAX_FILE_CHARS])
    return "\n\n".join(parts)[:_MAX_FILE_CHARS]


async def _ask_once(
    client: AsyncMCPClient,
    tools: dict[str, dict],
    ask_name: str,
    persona_id: str,
    question: str,
    calls: int,
    questions_asked: int,
) -> tuple[str, int, int]:
    calls += 1
    questions_asked += 1
    try:
        answer = await _safe_call(
            client,
            tools,
            ask_name,
            {
                "persona_id": persona_id,
                "person_id": persona_id,
                "id": persona_id,
                "question": question[:500],
                "message": question[:500],
            },
        )
    except MCPError as exc:
        logger.info("ask_person %s failed: %s", persona_id, exc)
        return "", calls, questions_asked
    return unwrap_tool_text(answer)[:_MAX_FILE_CHARS], calls, questions_asked


def _persona_key(persona_id: str) -> str | None:
    lowered = persona_id.lower().replace("ó", "o")
    for name in _PERSONA_ORDER:
        if lowered == name or lowered.endswith(name) or f"_{name}" in lowered or lowered.startswith(name):
            return name
    return None


_GENERIC_TOPICS: tuple[tuple[str, str], ...] = (
    ("scope", "What work should this app do for {name} ({role}), and which requests are in scope?"),
    ("rules", "What rule decides a normal case, and which exceptions must go to a person?"),
    ("limits", "What numeric limit or approval threshold applies, and which channel receives the approval?"),
    ("schedule", "Which jobs are not a customer message, such as a scheduled summary, and what should each one do?"),
    ("errors", "What should we do when a system call errors, and which calls are safe to retry?"),
    ("idempotency", "How is a repeated request recognized so a payment or other write happens only once?"),
    ("webhook", "How does an approval decision arrive, and what exact channel name do the tools take?"),
    ("reply", "How should a customer reply be written, and how should it be signed?"),
)


def _generic_questions(name: str, role: str) -> list[tuple[str, str]]:
    who = name or "the team"
    job = role or "teammate"
    return [(topic, template.format(name=who, role=job)[:500]) for topic, template in _GENERIC_TOPICS]


def _norm_answer(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _answer_reply(text).lower()).strip()


def _role_bucket(persona_id: str, name: str, role: str) -> str:
    blob = f"{persona_id} {name} {role}".lower()
    if any(word in blob for word in ("kitchen", "declan", "pack")):
        return "kitchen"
    if any(word in blob for word in ("office", "tomas", "tomás", "account-manager")):
        return "office"
    if any(word in blob for word in ("account", "aoife", "finance", "refund")):
        return "accounts"
    if any(word in blob for word in ("care", "roisin", "róisín", "support", "customer")):
        return "care"
    return "general"


_ROLE_QUESTIONS: dict[str, tuple[tuple[str, str], ...]] = {
    "kitchen": (
        ("cutoffs", "What are the packing cutoffs for each delivery day?"),
        ("allergens", "How are allergens handled when packing a box?"),
        ("box", "What goes in a box?"),
        ("delivery_day", "When can a customer change the delivery day, and what happens after the cutoff?"),
    ),
    "accounts": (
        ("missing", "What amount is refunded for a missing meal, and what are the damaged rules?"),
        ("late", "What is the rule when an item or a delivery is late?"),
        ("limits", "What exact refund or credit amount needs approval, and which channel receives it?"),
        ("approval", "State the euro approval threshold and the exact approval channel name."),
    ),
    "office": (
        ("office", "Which customer ids are office accounts, and what needs approval before a refund or change?"),
        ("escalation", "Which office exceptions must be escalated, and to which channel?"),
    ),
    "care": (
        ("changes", "What are the rules for skips, pauses, and address changes?"),
        ("cancels", "What are the rules for cancelling a subscription?"),
        ("swaps", "What are the rules for swapping a meal?"),
        ("complaints", "How should complaints about missing, spoiled, or late items be handled?"),
        ("reply", "How should a customer reply be written, and how should it be signed?"),
    ),
    "general": (
        ("rules", "What rule decides a normal case, and which exceptions must go to a person?"),
        ("limits", "What numeric limit or approval threshold applies, and which channel receives the approval?"),
    ),
}


def _questions_for(persona_id: str, name: str = "", role: str = "") -> list[tuple[str, str]]:
    """Ask one opening question, then the topics that belong to this role."""
    who = name or persona_id
    job = role or "teammate"
    opening = (
        "scope",
        f"What work should this app do for {who} ({job}), and which requests are in scope?"[:500],
    )
    return [opening, *_ROLE_QUESTIONS[_role_bucket(persona_id, name, role)]]


def _states_approval_threshold(answer: str) -> bool:
    text = answer or ""
    return bool(re.search(r"(?:€|\$)\s*\d+", text) and re.search(r"approv|#\s*accounts", text, flags=re.I))


def _deflected(answer: str) -> bool:
    text = " ".join(answer.lower().split())
    if not text:
        return True
    hints = (
        "ask me about",
        "what would you like to know",
        "ask me anything",
    )
    return any(hint in text for hint in hints)


def _persona_token(persona_id: str, name: str = "") -> str:
    blob = f"{persona_id} {name}".lower().replace("ó", "o").replace("á", "a").replace("í", "i")
    for token in ("roisin", "declan", "aoife", "tomas"):
        if token in blob:
            return token
    return ""


def _looks_larkspur(
    people: list[tuple[str, str, str]],
    tools: dict[str, dict] | list[str] | None = None,
    corpus: str = "",
) -> bool:
    names = tools.keys() if isinstance(tools, dict) else (tools or [])
    if any(name in {"subscription_skip", "kitchen_get_cutoffs", "orders_get_subscription"} for name in names):
        return True
    tokens = {_persona_token(persona_id, label) for persona_id, label, _role in people}
    if tokens & {"roisin", "declan", "aoife"}:
        return True
    lowered = corpus.lower()
    return "larkspur" in lowered or "róisín" in lowered or "roisin" in lowered


def _ensure_larkspur_people(people: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """Keep Róisín, Declan, Aoife, and Tomás on the ask list."""
    found = {_persona_token(persona_id, label) for persona_id, label, _role in people}
    ordered: list[tuple[str, str, str]] = []
    used: set[str] = set()
    for persona_id, label, role in people:
        token = _persona_token(persona_id, label)
        if token and token not in used:
            ordered.append((persona_id, label, role))
            used.add(token)
        elif not token:
            ordered.append((persona_id, label, role))
    for persona_id, label, role in _LARKSPUR_PERSONAS:
        if persona_id not in found and persona_id not in used:
            ordered.append((persona_id, label, role))
            used.add(persona_id)
    # Ask in the required order when the four Larkspur personas are present.
    rank = {token: index for index, (token, _label, _role) in enumerate(_LARKSPUR_PERSONAS)}
    known = [person for person in ordered if _persona_token(person[0], person[1]) in rank]
    other = [person for person in ordered if _persona_token(person[0], person[1]) not in rank]
    known.sort(key=lambda person: rank[_persona_token(person[0], person[1])])
    return known + other


def _narrow_followup(topic: str) -> tuple[str, str] | None:
    """At most one follow-up, and never a follow-up of a follow-up."""
    cleaned = str(topic or "").strip()
    if not cleaned or cleaned.startswith("narrow-"):
        return None
    return (
        f"narrow-{cleaned}",
        f"Only the part about {cleaned}. Skip anything you already said.",
    )


def _question_budget(people: list[tuple[str, str, str]], tools: dict[str, dict] | None = None, corpus: str = "") -> int:
    if _looks_larkspur(people, tools, corpus):
        return _LARKSPUR_QUESTIONS
    return _MAX_QUESTIONS


def _topic_followups(answer: str, asked: set[str]) -> list[tuple[str, str]]:
    text = answer.lower()
    found: list[tuple[str, str]] = []
    checks = (
        ("cutoffs", ("cutoff", "cut-off", "cut off"), "What is the exact packing cutoff time for each delivery day?"),
        ("allergens", ("allergen",), "How should an allergen request change what is packed?"),
        ("approval", ("approval", "€", "euro"), "What exact amount needs approval, and in which channel?"),
        ("office", ("office-", "office customer"), "What must happen before an office- order is refunded or changed?"),
        ("changes", ("skip", "pause", "address"), "Until when can a customer skip, pause, or change an address?"),
    )
    for topic, needles, question in checks:
        if topic in asked:
            continue
        if any(needle in text for needle in needles):
            found.append((topic, question))
    return found


def _rule_clauses(corpus: str) -> list[str]:
    """Pull each R1–R12 sentence, plus the day-count rule, in the order they appear."""
    clauses: list[str] = []
    day_zero = re.search(r"the day of delivery is day 0[^\n.]*", corpus, flags=re.I)
    if day_zero:
        clauses.append(" ".join(day_zero.group(0).split()))
    for match in re.finditer(r"(?:^|\n)\s*(R\d+\b[^\n]*)", corpus):
        text = " ".join(match.group(1).split())
        if text and text not in clauses:
            clauses.append(text)
    return clauses


def _answer_reply(answer: str) -> str:
    try:
        parsed = json.loads(answer)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict):
        data = parsed.get("data") if isinstance(parsed.get("data"), dict) else parsed
        if isinstance(data, dict):
            reply = data.get("reply") or data.get("text") or data.get("message")
            if isinstance(reply, str) and reply.strip():
                return reply.strip()
    return answer.strip()


def _requirement_lines(extracted: dict[str, Any], answers: list[tuple[str, str]], corpus: str) -> list[str]:
    labels = (
        ("return_window_days", "Return window days"),
        ("extended_window_days", "Extended refund window days"),
        ("late_from_day", "Store credit from day"),
        ("late_until_day", "Store credit through day"),
        ("approval_above", "Approval above"),
        ("label_fee", "Label fee"),
        ("credit_bonus_pct", "Store credit bonus percent"),
        ("incomplete_deduction_pct", "Incomplete-return deduction percent"),
        ("store_credit", "Store credit is offered"),
        ("gifts_credit_only", "Gifts are store credit only"),
        ("defective_outside_window", "Defects are covered outside the return window"),
        ("defect_window_days", "Defect coverage days"),
        ("replacement_first", "Defects get a replacement first"),
        ("waive_label_on_error", "Label is free when the store is at fault"),
        ("refund_shipping_on_error", "Original shipping is refunded when the store is at fault"),
        ("ask_when_unidentified", "Ask for an order number when the order cannot be identified"),
        ("handoff_returns_over", "Hand off above this many recent returns"),
        ("kit_proration", "Kit parts are prorated by list price"),
        ("reply_signoff", "Reply sign-off"),
    )
    lines: list[str] = []
    for clause in _rule_clauses(corpus):
        lines.append(clause)
    for key, label in labels:
        value = extracted.get(key)
        if value not in (None, "", [], False):
            lines.append(f"{label}: {value}")
    if extracted.get("extended_window_days") and extracted.get("holiday_start_month"):
        lines.append(
            "Holiday window: deliveries from "
            f"{extracted.get('holiday_start_month')}/{extracted.get('holiday_start_day')} to "
            f"{extracted.get('holiday_end_month')}/{extracted.get('holiday_end_day')} "
            f"get {extracted['extended_window_days']} days for a full refund."
        )
    seen_answers: set[str] = set()
    for persona_id, answer in answers:
        reply = " ".join(_answer_reply(str(answer)).split())
        if not reply or reply in seen_answers:
            continue
        seen_answers.add(reply)
        lines.append(f"{persona_id}: {reply[:500]}")
    return lines[:80]


def _overlay_policy(base: dict[str, Any], update: dict[str, Any]) -> dict[str, Any]:
    """Keep rules already read from policy pages, then apply every newly stated value.

    A change order that only mentions the holiday window, the credit bonus, and the
    new approval limit must not wipe the return rules read on the first build.
    """
    merged = dict(base)
    for key, value in update.items():
        if key == "evidence":
            evidence = dict(merged.get("evidence") or {})
            if isinstance(value, dict):
                evidence.update(value)
            merged["evidence"] = evidence
            continue
        if value in (None, "", [], False):
            continue
        merged[key] = value
    return merged


def _split_tools(tool_names: list[str]) -> tuple[list[str], list[str]]:
    read_tools = [name for name in tool_names if _is_read_tool(name)]
    write_tools = [name for name in tool_names if _is_write_tool(name)]
    return read_tools, write_tools


def _persona_rules(answers: list[tuple[str, str]]) -> list[dict[str, str]]:
    rules: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for persona_id, packed in answers:
        topic, _, statement = packed.partition("\n")
        text = _clean_tool_text(statement.strip() or packed.strip())
        key = (persona_id, " ".join(text.lower().split()))
        if not text or key in seen:
            continue
        seen.add(key)
        rules.append(
            {
                "id": f"persona-{persona_id}-{topic or len(rules) + 1}",
                "persona_id": persona_id,
                "topic": topic or "answer",
                "statement": text[:500],
                "reason": f"answer from {persona_id}",
            }
        )
    return rules


def _policy_pages_from(sources: dict[str, str]) -> list[tuple[str, str]]:
    pages: list[tuple[str, str]] = []
    for key, text in sources.items():
        if key.startswith("policy:") and text.strip():
            pages.append((key.split(":", 1)[1], text))
    return pages


def _finish_discover(
    order: dict[str, Any],
    previous_mold: dict[str, Any] | None,
    corpus: str,
    sources: dict[str, str],
    people: list[tuple[str, str, str]],
    tool_names: list[str],
    answers: list[tuple[str, str]],
) -> dict[str, Any]:
    request_text = str(order.get("request_text") or "")
    version = str(order.get("release_version") or "1.0.0")
    client_name = str(order.get("client_name") or "client")
    product_id = str(order.get("product_id") or "")
    run_id = str(order.get("run_id") or "")
    ensure_conversation_log(run_id)
    summary = _summary(request_text, client_name)
    read_tools, write_tools = _split_tools(tool_names)
    personas = [
        {"id": persona_id, "name": label, "role": role}
        for persona_id, label, role in people
    ]
    mold = build_mold(
        product_id=product_id,
        client_name=client_name,
        run_id=run_id,
        version=version,
        summary=summary,
        request_text=request_text,
        personas=personas,
        tools=tool_names,
        read_tools=read_tools,
        write_tools=write_tools,
        policy_pages=_policy_pages_from(sources),
        persona_rules=_persona_rules(answers),
        corpus=corpus,
        previous=previous_mold,
    )
    requirements = mold.get("requirements") or []
    files: dict[str, str] = {
        "mold.json": json.dumps(mold, ensure_ascii=False, indent=2, sort_keys=True),
        "mold_module.py": render_mold_module(client_name, version, mold),
        "README.md": _render_readme(client_name, product_id, run_id, version, summary),
        "REQUIREMENTS.md": "\n".join(f"- {line}" for line in requirements) + ("\n" if requirements else ""),
    }
    for path, text in sources.items():
        if not _looks_like_path(path):
            continue
        files[_safe_name(path)] = text[:_MAX_FILE_CHARS]
    return {"mold": mold, "files": files, "summary": summary}


def build_change_from_live(order: dict[str, Any], previous_mold: dict[str, Any]) -> dict[str, Any]:
    """Apply a change order onto the live mold without asking the discovery questions again."""
    run_id = str(order.get("run_id") or previous_mold.get("run_id") or "")
    ensure_conversation_log(run_id)
    mold = apply_change_order(previous_mold, order)
    client_name = str(mold.get("client_name") or order.get("client_name") or "client")
    version = str(mold.get("version") or order.get("release_version") or "1.1.0")
    product_id = str(mold.get("product_id") or order.get("product_id") or "")
    summary = str(mold.get("summary") or "")
    requirements = mold.get("requirements") or []
    files = {
        "mold.json": json.dumps(mold, ensure_ascii=False, indent=2, sort_keys=True),
        "mold_module.py": render_mold_module(client_name, version, mold),
        "README.md": _render_readme(client_name, product_id, run_id, version, summary),
        "REQUIREMENTS.md": "\n".join(f"- {line}" for line in requirements) + ("\n" if requirements else ""),
    }
    return {"mold": mold, "files": files, "summary": summary}


def _discover_offline(
    order: dict[str, Any],
    world: dict[str, Any],
    previous_mold: dict[str, Any] | None,
) -> dict[str, Any]:
    """Discovery for a local fixture: personas and policy pages carried on the world."""
    pages_raw = world.get("policy_pages") or world.get("policy") or []
    sources: dict[str, str] = {}
    corpus_parts: list[str] = []
    if isinstance(pages_raw, list):
        for page in pages_raw:
            if not isinstance(page, dict):
                continue
            page_id = str(page.get("id") or page.get("page_id") or "policy")
            text = str(page.get("text") or page.get("body") or "")
            if text.strip():
                sources[f"policy:{page_id}"] = text
                corpus_parts.append(text)
    people: list[tuple[str, str, str]] = []
    answers: list[tuple[str, str]] = []
    banks: dict[str, dict[str, Any]] = {}
    run_id = str(order.get("run_id") or "")
    order_id = str(order.get("order_id") or "")
    version = str(order.get("release_version") or "1.0.0")
    questions_asked = 0
    seen_norm: dict[str, set[str]] = {}
    for person in world.get("personas") or []:
        if not isinstance(person, dict):
            continue
        persona_id = str(person.get("id") or person.get("persona_id") or "")
        if not persona_id:
            continue
        label = str(person.get("name") or persona_id)
        role = str(person.get("role") or "")
        people.append((persona_id, label, role))
        banks[persona_id] = person.get("answers") if isinstance(person.get("answers"), dict) else {}
    if _looks_larkspur(people, None, " ".join(corpus_parts)):
        people = _ensure_larkspur_people(people)
    budget = _question_budget(people, None, " ".join(corpus_parts))
    pending = {
        persona_id: list(
            _questions_for(persona_id, label, role)
            if _persona_token(persona_id, label)
            else _generic_questions(label, role)
        )
        for persona_id, label, role in people
    }
    asked: dict[str, set[str]] = {persona_id: set() for persona_id, _label, _role in people}
    while questions_asked < budget:
        progressed = False
        for persona_id, label, role in people:
            if questions_asked >= budget:
                break
            queue = pending.setdefault(persona_id, [])
            if not queue:
                continue
            topic, question = queue.pop(0)
            if topic in asked.setdefault(persona_id, set()):
                continue
            asked[persona_id].add(topic)
            progressed = True
            questions_asked += 1
            bank = banks.get(persona_id) or {}
            answer_text = str(bank.get(topic) or bank.get(topic.replace("narrow-", "")) or "I don't have anything further on that.")
            norm = _norm_answer(answer_text)
            prior = seen_norm.setdefault(persona_id, set())
            repeated = bool(norm) and norm in prior
            append_conversation(
                run_id,
                order_id=order_id,
                version=version,
                persona_id=persona_id,
                persona_name=label,
                question=question,
                answer=answer_text,
                repeated=repeated,
                retry_narrowed=topic.startswith("narrow-"),
            )
            if norm:
                prior.add(norm)
            if not repeated:
                answers.append((persona_id, f"{topic}\n{answer_text}"))
                corpus_parts.append(answer_text)
            follow = _narrow_followup(topic) if repeated else None
            if follow and follow[0] not in asked[persona_id] and follow[0] not in {item[0] for item in queue}:
                queue.append(follow)
        if not progressed:
            break
    request_text = str(order.get("request_text") or "")
    if request_text:
        corpus_parts.append(request_text)
    corpus = "\n\n".join(part for part in corpus_parts if part.strip())[:_MAX_CORPUS]
    return _finish_discover(order, previous_mold, corpus, sources, people, [], answers)


async def discover(
    order: dict[str, Any],
    world: dict[str, Any],
    previous_mold: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Read the world KB and return a mold plus the repository files."""
    if not str(world.get("mcp_url") or "").startswith("https://"):
        return _discover_offline(order, world, previous_mold)
    corpus_parts: list[str] = []
    sources: dict[str, str] = {}
    tool_names: list[str] = []
    answers: list[tuple[str, str]] = []
    url = str(world.get("mcp_url") or "")
    if url.startswith("https://"):
        run_id = str(order.get("run_id") or "")
        client = await open_world_client(url, world, run_id=run_id)
        calls = 0
        questions_asked = 0
        people: list[tuple[str, str, str]] = []
        try:
            tools = await _cached_tools(client, url, "factory")
            tool_names = sorted(tools)
            remember_run_world(run_id, url, world, client, tools)
            logger.info("world tools: %s", ", ".join(tool_names))
            view_name = _find_tool(tools, ("view",))
            if view_name:
                view_calls: list[dict[str, Any]] = [{}]
                if "path" in _schema_props(tools[view_name]):
                    view_calls.extend([{"path": "/"}, {"path": "policy"}])
                for candidates in view_calls:
                    if calls >= _MAX_TOOL_CALLS:
                        break
                    calls += 1
                    try:
                        result = await _safe_call(client, tools, view_name, candidates)
                    except MCPError as exc:
                        logger.info("read tool %s failed: %s", view_name, exc)
                        continue
                    text = _view_excerpt(result)
                    if text.strip():
                        sources[f"view:{candidates.get('path', 'root')}"] = text
                        corpus_parts.append(text)
                    for person in _person_ids(result):
                        if person not in people:
                            people.append(person)
            list_name = _find_tool(tools, ("policy_list", "list_policies"))
            page_ids: list[str] = []
            if list_name and calls < _MAX_TOOL_CALLS:
                calls += 1
                try:
                    listed = await _safe_call(client, tools, list_name, {})
                except MCPError as exc:
                    logger.info("read tool %s failed: %s", list_name, exc)
                    listed = None
                if listed not in (None, "", [], {}):
                    listed_text = _as_text(listed)[:_MAX_FILE_CHARS]
                    sources["policy_list"] = listed_text
                    corpus_parts.append(listed_text)
                    page_ids = _page_ids(listed)
                    logger.info("policy pages: %s", ", ".join(page_ids) or "(none)")
            read_name = _find_tool(tools, ("policy_read", "read_policy", "read"))
            for page_id in page_ids:
                if not read_name or calls >= _MAX_TOOL_CALLS:
                    break
                calls += 1
                try:
                    page = await _safe_call(
                        client,
                        tools,
                        read_name,
                        {
                            "id": page_id,
                            "page_id": page_id,
                            "slug": page_id,
                            "path": page_id,
                            "name": page_id,
                            "page": page_id,
                        },
                    )
                except MCPError as exc:
                    logger.info("could not read policy %s: %s", page_id, exc)
                    continue
                page_text = unwrap_tool_text(page)[:_MAX_FILE_CHARS]
                if page_text.strip():
                    sources[f"policy:{page_id}"] = page_text
                    corpus_parts.append(page_text)
            ask_name = _find_tool(tools, ("ask_person",))
            if not people:
                for persona_id, label in (
                    ("rosa", "Rosa Mendes"),
                    ("tomas", "Tomás Reyes"),
                    ("ivy", "Ivy Chen"),
                    ("sam", "Sam Okoro"),
                ):
                    if any(label.split()[0].lower() in part.lower() for part in corpus_parts):
                        people.append((persona_id, label, ""))
            if _looks_larkspur(people, tools, " ".join(corpus_parts)):
                people = _ensure_larkspur_people(people)
            if ask_name:
                seen_norm: dict[str, set[str]] = {}
                version = str(order.get("release_version") or "1.0.0")
                order_id = str(order.get("order_id") or "")
                run_id = str(order.get("run_id") or "")
                budget = _question_budget(people, tools, " ".join(corpus_parts))
                pending = {
                    persona_id: list(_questions_for(persona_id, label, role))
                    for persona_id, label, role in people
                }
                asked_topics: dict[str, set[str]] = {
                    persona_id: set() for persona_id, _label, _role in people
                }
                while questions_asked < budget and calls < _MAX_TOOL_CALLS:
                    progressed = False
                    for persona_id, label, role in people:
                        if questions_asked >= budget or calls >= _MAX_TOOL_CALLS:
                            break
                        queue = pending.setdefault(persona_id, [])
                        asked = asked_topics.setdefault(persona_id, set())
                        if not queue:
                            continue
                        topic, question = queue.pop(0)
                        if topic in asked:
                            continue
                        asked.add(topic)
                        progressed = True
                        answer_text, calls, questions_asked = await _ask_once(
                            client, tools, ask_name, persona_id, question, calls, questions_asked
                        )
                        norm = _norm_answer(answer_text)
                        prior = seen_norm.setdefault(persona_id, set())
                        repeated = bool(norm) and norm in prior
                        append_conversation(
                            run_id,
                            order_id=order_id,
                            version=version,
                            persona_id=persona_id,
                            persona_name=label,
                            question=question,
                            answer=answer_text,
                            repeated=repeated,
                            retry_narrowed=topic.startswith("narrow-"),
                        )
                        if norm:
                            prior.add(norm)
                        if answer_text.strip() and not _deflected(answer_text):
                            sources[f"ask:{persona_id}:{topic}"] = answer_text
                            corpus_parts.append(answer_text)
                            answers.append((persona_id, f"{topic}\n{answer_text}"))
                        queued = {item[0] for item in queue}
                        for extra_topic, extra_question in _topic_followups(answer_text, asked):
                            if extra_topic not in asked and extra_topic not in queued and not extra_topic.startswith("narrow-"):
                                queue.append((extra_topic, extra_question))
                                queued.add(extra_topic)
                        if (
                            _role_bucket(persona_id, label, role) == "accounts"
                            and "approval" not in asked
                            and "approval" not in queued
                            and not _states_approval_threshold(answer_text)
                        ):
                            queue.append(
                                (
                                    "approval",
                                    "State the euro approval threshold and the exact approval channel name.",
                                )
                            )
                            queued.add("approval")
                        if (
                            _deflected(answer_text)
                            and _role_bucket(persona_id, label, role) == "office"
                            and "narrow" not in asked
                            and "narrow" not in queued
                        ):
                            queue.append(
                                (
                                    "narrow",
                                    "Name the office customer id prefix and the exact channel that must approve an office refund or change.",
                                )
                            )
                            queued.add("narrow")
                        follow = _narrow_followup(topic) if repeated else None
                        if follow and follow[0] not in asked and follow[0] not in queued:
                            queue.append(follow)
                    if not progressed:
                        break
        finally:
            await release_world_client(client)

    corpus = "\n\n".join(part for part in corpus_parts if part.strip())[:_MAX_CORPUS]
    request_text = str(order.get("request_text") or "")
    if request_text and request_text not in corpus:
        corpus = f"{corpus}\n\n{request_text}".strip()
    return _finish_discover(
        order,
        previous_mold if isinstance(previous_mold, dict) else None,
        corpus,
        sources,
        people,
        tool_names,
        answers,
    )


def _summary(request_text: str, client_name: str) -> str:
    line = " ".join(request_text.split())
    if line:
        return line[:180]
    return f"{client_name} verified delivery"


async def mark_build_complete(
    world: dict[str, Any],
    order: dict[str, Any],
    repo_url: str,
    commit_sha: str,
    summary: str,
) -> Any:
    """World schema: order_id plus a release object. Relay omits webhook_url and endpoints."""
    version = str(order.get("release_version") or "1.0.0")
    notes = summary.strip() if isinstance(summary, str) else ""
    return await _world_call(
        world,
        ("mark_build_complete",),
        {
            "order_id": order["order_id"],
            "release": {
                "product_id": order["product_id"],
                "version": version,
                "repo_url": repo_url,
                "commit_sha": commit_sha,
                "notes": notes[:1800] or f"Release {version} is live",
            },
        },
        forbid=_FORBIDDEN_COMPLETE,
    )


async def report_change_live(
    world: dict[str, Any],
    order: dict[str, Any],
    version: str,
    commit_sha: str,
) -> Any:
    """World schema: order_id, version, and commit_sha. Relay omits endpoints."""
    return await _world_call(
        world,
        ("report_change_live",),
        {
            "order_id": order["order_id"],
            "version": version,
            "commit_sha": commit_sha,
        },
        forbid=_FORBIDDEN_COMPLETE,
    )


async def _world_call(
    world: dict[str, Any],
    hints: tuple[str, ...],
    candidates: dict[str, Any],
    forbid: set[str] | None = None,
) -> Any:
    url = str(world.get("mcp_url") or "")
    if not url.startswith("https://"):
        return None
    client = await open_world_client(url, world)
    try:
        tools = await _cached_tools(client, url, "factory")
        name = _find_tool(tools, hints)
        if not name:
            raise MCPError(f"world is missing {hints[0]}")
        inbound_url = _first_secret(world, ("inbound_url",))
        if inbound_url and "inbound_url" not in (forbid or set()):
            candidates = {**candidates, "inbound_url": inbound_url}
        return await _safe_call(client, tools, name, candidates, forbid)
    finally:
        await client.aclose()


async def perform_delivery(
    db: Any,
    order: dict[str, Any] | None,
    payload: Any,
    virtual_now: str | None,
) -> str:
    """Evaluate the active mold and, on a live world, invoke its side-effect tools."""
    mold: dict[str, Any] = {}
    world: dict[str, Any] = {}
    if order:
        if order.get("mold_json"):
            try:
                mold = json.loads(order["mold_json"])
            except json.JSONDecodeError:
                mold = {}
        if order.get("world_json"):
            try:
                world = json.loads(order["world_json"])
            except json.JSONDecodeError:
                world = {}
    case_payload = payload if isinstance(payload, dict) else {"text": "" if payload is None else str(payload)}
    url = str(world.get("mcp_url") or "")
    if not url.startswith("https://"):
        return decide(mold, case_payload, virtual_now).summary

    run_id = str((order or {}).get("run_id") or "")
    client = await open_world_client(url, world, role="delivery", run_id=run_id)
    context = _CALL_CONTEXT.set({"run_id": run_id})
    try:
        tools = cached_run_tools(run_id) or await _cached_tools(client, url, "app")
        returns_window = (mold.get("extracted") or {}).get("handoff_returns_window_days")
        case_payload = await _hydrate_ticket(client, tools, case_payload, returns_window)
        decision = decide(mold, case_payload, virtual_now)
        decision = _honor_prior_approval(db, decision)
        await _apply_side_effects(
            client, tools, decision, db, order or {}, world, channel=approval_channel(mold)
        )
        status = "deferred" if decision.action == "approval" else "handled"
        return decision.summary, status
    finally:
        _CALL_CONTEXT.reset(context)
        await release_world_client(client)


def _money_field(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value).replace(",", ""))
    return float(match.group(0)) if match else None


def _flag(record: dict[str, Any], *names: str) -> bool | None:
    for name in names:
        value = record.get(name)
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in {"true", "yes", "1"}:
            return True
        if isinstance(value, str) and value.strip().lower() in {"false", "no", "0"}:
            return False
    return None


def _verified_item_total(order: dict[str, Any]) -> float | None:
    """Sum of prices paid on the order, in dollars, excluding the shipping line."""
    prepared = prepare_case(order)
    total = prepared.get("_normalized_item_total")
    if isinstance(total, (int, float)) and not isinstance(total, bool):
        return round(float(total), 2)
    return _money_field(order.get("total") or order.get("amount") or order.get("price") or order.get("price_paid"))


def _count_returns(result: Any) -> int | None:
    if isinstance(result, list):
        return len(result)
    if not isinstance(result, dict):
        return None
    for key in ("count", "returns_count", "n_returns"):
        value = result.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
    for key in ("returns", "items", "tickets"):
        value = result.get(key)
        if isinstance(value, list):
            return len(value)
    for key in ("data", "response", "result"):
        inner = result.get(key)
        if isinstance(inner, (dict, list)):
            found = _count_returns(inner)
            if found is not None:
                return found
    return None


_ORDER_ID_VALUE = re.compile(r"^[A-Z][A-Z0-9]{0,7}-\d{2,}$")


def _collect_order_ids(result: Any, key: str | None = None) -> list[str]:
    """Order ids from a payments_find_orders payload. Ticket ids are left out."""
    found: list[str] = []
    if isinstance(result, str) and _ORDER_ID_VALUE.match(result):
        if key in {None, "id", "order_id", "orderId", "order", "orders", "order_ids"}:
            found.append(result)
        return found
    if isinstance(result, dict):
        for item_key, item in result.items():
            found.extend(_collect_order_ids(item, str(item_key)))
    elif isinstance(result, list):
        for item in result:
            found.extend(_collect_order_ids(item, key))
    unique: list[str] = []
    for item in found:
        if item not in unique:
            unique.append(item)
    return unique


def _customer_identity(record: dict[str, Any]) -> tuple[str | None, str | None]:
    """Customer id and email. A string customer field on the order is the id."""
    email = record.get("email") or record.get("customer_email")
    email = email.strip() if isinstance(email, str) and email.strip() else None
    customer = record.get("customer_id") or record.get("customerId") or record.get("customer")
    if isinstance(customer, dict):
        nested = customer.get("email")
        if isinstance(nested, str) and nested.strip() and not email:
            email = nested.strip()
        customer = customer.get("id") or customer.get("customer_id")
    customer_id = customer.strip() if isinstance(customer, str) and customer.strip() else None
    if customer_id and "@" in customer_id:
        email = email or customer_id
        customer_id = None
    return customer_id, email


def _returns_candidates(customer_id: str | None, email: str | None, days: int) -> dict[str, Any]:
    """Arguments for helpdesk_customer_returns. The live schema keeps `customer` and `days`."""
    identifier = customer_id or email
    return {
        "customer": identifier,
        "customer_id": customer_id,
        "customerId": customer_id,
        "email": email,
        "customer_email": email,
        "id": customer_id or email,
        "days": days,
        "window_days": days,
    }


def _find_order_candidates(customer_id: str | None, email: str | None) -> dict[str, Any]:
    return {
        "email": email,
        "customer_email": email,
        "customer": customer_id or email,
        "customer_id": customer_id,
        "query": email,
        "q": email,
    }


async def _hydrate_ticket(
    client: AsyncMCPClient,
    tools: dict[str, dict],
    payload: dict[str, Any],
    returns_window: int | None = None,
) -> dict[str, Any]:
    merged = dict(payload)
    ticket_id = payload.get("ticket_id") or payload.get("ticketId") or payload.get("case_id")
    reader = _find_tool(tools, ("get_ticket", "ticket"))
    if reader and ticket_id:
        try:
            result = await _safe_call(
                client,
                tools,
                reader,
                {"ticket_id": ticket_id, "id": ticket_id, "path": str(ticket_id)},
            )
        except MCPError as exc:
            logger.info("get_ticket failed: %s", exc)
            result = None
        if isinstance(result, dict):
            flat = _unwrap_record(result)
            for key, value in flat.items():
                if key not in merged or merged[key] in (None, "", [], {}):
                    merged[key] = value
            merged.setdefault("ticket_id", ticket_id)
    order_id = merged.get("order_id") or merged.get("orderId") or merged.get("order_number")
    if isinstance(order_id, str):
        order_id = order_id.strip() or None
    if not order_id:
        blob = " ".join(
            str(merged.get(key) or "") for key in ("text", "message", "body", "subject", "summary")
        )
        preferred = re.search(r"\border\s+([A-Za-z][A-Za-z0-9]{0,7}-\d{2,})\b", blob, flags=re.I)
        named = preferred or re.search(r"\b([A-Z][A-Z0-9]{0,7}-\d{2,})\b", blob)
        if named:
            order_id = named.group(1).upper()
            merged["order_id"] = order_id
    if not order_id:
        # R9: an email that matches one order is enough. No match, or several, means ask.
        finder = _find_tool(tools, ("find_orders",))
        customer_id, email = _customer_identity(merged)
        if finder and email:
            try:
                found = await _safe_call(client, tools, finder, _find_order_candidates(customer_id, email))
            except MCPError as exc:
                logger.info("find_orders failed: %s", exc)
                found = None
            ids = _collect_order_ids(found)
            if len(ids) == 1:
                order_id = ids[0]
                merged["order_id"] = order_id
    order_reader = _find_tool(tools, ("get_order", "order"))
    if order_reader and order_id:
        try:
            order_result = await _safe_call(
                client,
                tools,
                order_reader,
                {"order_id": order_id, "id": order_id, "order": order_id},
            )
        except MCPError as exc:
            logger.info("get_order failed: %s", exc)
            order_result = None
        if isinstance(order_result, dict):
            flat_order = _unwrap_record(order_result)
            prepared = prepare_case(flat_order if flat_order.get("lines") or flat_order.get("items") else order_result)
            for key in (
                "lines",
                "customer",
                "customer_id",
                "email",
                "gift",
                "is_gift",
                "delivered_at",
                "delivered_on",
                "delivery_date",
                "open_dispute",
                "dispute_open",
                "shipping_fee",
            ):
                value = prepared.get(key)
                if value not in (None, "", [], {}):
                    merged[key] = value
            merged["order_id"] = order_id
            merged["_from_live_order"] = True
            merged["_order_lookup"] = "ok"
            merged["_verified_item_total"] = prepared.get("_normalized_item_total")
            merged["_verified_shipping"] = prepared.get("_normalized_shipping")
            merged["_shipping_line_id"] = prepared.get("_shipping_line_id")
            merged["_order_final_sale"] = _flag(prepared, "final_sale", "is_final_sale")
            merged["_order_gift"] = _flag(prepared, "gift", "is_gift", "gift_flag")
            merged["_order_dispute"] = _flag(prepared, "dispute_open", "open_dispute", "dispute", "payment_dispute")
            merged["_order_defective"] = _flag(prepared, "defective", "is_defective")
        elif order_id:
            merged["_order_lookup"] = "failed"
    elif order_id:
        merged["_order_lookup"] = "failed"
    returns_tool = _find_tool(tools, ("customer_returns",))
    customer_id, email = _customer_identity(merged)
    if returns_tool and (email or customer_id):
        try:
            returns = await _safe_call(
                client,
                tools,
                returns_tool,
                _returns_candidates(customer_id, email, int(returns_window or 90)),
            )
        except MCPError as exc:
            logger.info("customer_returns failed: %s", exc)
            returns = None
        count = _count_returns(returns)
        if count is not None:
            merged["returns_count"] = count
    return merged


def _db_approved(db: Any, decision: Decision) -> bool:
    """True only for an approval.decided row stored in harness.db. Customer text never counts."""
    status = db.approval_status(decision.ticket_id, None)
    return status in {"approved", "settled"}


def _eligibility_block(details: dict[str, Any]) -> str | None:
    if details.get("unverified_order"):
        return "unverified_order"
    if details.get("final_sale") and not details.get("defective"):
        return "final_sale"
    if details.get("customer_damaged") and not details.get("defective"):
        return "customer_damaged"
    if details.get("worn") and not details.get("defective"):
        return "worn"
    age = details.get("age_days")
    cutoff = details.get("late_until_day")
    if cutoff is None:
        cutoff = 60
    if age is not None and float(age) > float(cutoff) and not details.get("defect_covered"):
        return "past_cutoff"
    return None


def _enforce_safety(db: Any, decision: Decision) -> Decision:
    """Last gate before any money tool. Ineligible cases are denied; over-limit money waits for the db."""
    details = decision.details if isinstance(decision.details, dict) else {}
    ticket = decision.ticket_id or ""
    prefix = f"Ticket {ticket}: " if ticket else ""
    signoff = details.get("signoff") if isinstance(details.get("signoff"), str) else None
    block = _eligibility_block(details)
    if block and decision.action in {"refund", "credit", "replacement", "approval"}:
        if block == "unverified_order":
            decision.action = "reply"
            decision.money_action = "reply"
            decision.refund_amount = None
            decision.reason = "order total was not verified"
            decision.summary = format_reply(
                f"{prefix}Could not verify the order total, so no refund or credit was sent.",
                list(details.get("clauses") or []),
                signoff,
            )
            return decision
        reasons = {
            "final_sale": ("the item is final sale and cannot be returned", ["R4"]),
            "customer_damaged": ("the item was damaged by the customer and is not a defect", []),
            "worn": ("the item is worn or used and is not a defect", ["R1"]),
            "past_cutoff": ("the return is past the 60-day cutoff", ["R2"]),
        }
        reason, clauses = reasons.get(block, ("the return is not eligible", []))
        decision.action = "deny"
        decision.money_action = "deny"
        decision.refund_amount = None
        decision.reason = reason
        decision.summary = format_reply(
            f"{prefix}{reason[0].upper()}{reason[1:]}.",
            clauses,
            signoff,
        )
        if isinstance(decision.details, dict):
            decision.details["clauses"] = clauses
        return decision
    cap = details.get("refund_cap")
    if (
        decision.action in {"refund", "credit", "replacement"}
        and isinstance(cap, (int, float))
        and not isinstance(cap, bool)
        and decision.refund_amount is not None
        and float(decision.refund_amount) > float(cap)
    ):
        decision.refund_amount = round(float(cap), 2)
    threshold = details.get("approval_above")
    if (
        decision.action in {"refund", "credit", "replacement"}
        and isinstance(threshold, (int, float))
        and not isinstance(threshold, bool)
        and decision.refund_amount is not None
        and float(decision.refund_amount) > float(threshold)
        and not _db_approved(db, decision)
    ):
        decision.money_action = decision.action
        decision.action = "approval"
        shown = f"{float(decision.refund_amount):.2f}"
        decision.reason = (
            f"the {decision.money_action} of {shown} is above the {float(threshold):.2f} approval gate"
        )
        clauses = list(details.get("clauses") or [])
        if "R10" not in clauses:
            clauses.append("R10")
        decision.summary = format_reply(
            f"{prefix}Requested manager approval before a {decision.money_action} of {shown}.",
            clauses,
            signoff,
        )
        if isinstance(decision.details, dict):
            decision.details["clauses"] = clauses
    return decision


def _append_sentence(decision: Decision, sentence: str) -> None:
    """Add a sentence and keep the clause codes and the sign-off at the end."""
    details = decision.details if isinstance(decision.details, dict) else {}
    signoff = details.get("signoff") if isinstance(details.get("signoff"), str) else None
    summary = decision.summary or ""
    if signoff:
        suffix = f" — {signoff}."
        if summary.endswith(suffix):
            summary = summary[: -len(suffix)].rstrip()
    summary = summary.rstrip(".") + ". " + sentence.strip()
    decision.summary = format_reply(summary, details.get("clauses") if isinstance(details.get("clauses"), list) else None, signoff)


def _minor_units(amount: float) -> int:
    """payments_* and teamchat amounts are integer cents."""
    return int(round(float(amount) * 100))


def _money_parts(decision: Decision) -> list[dict[str, Any]]:
    details = decision.details if isinstance(decision.details, dict) else {}
    parts = details.get("money_lines")
    cleaned: list[dict[str, Any]] = []
    if isinstance(parts, list):
        for part in parts:
            if not isinstance(part, dict) or part.get("amount") in (None, ""):
                continue
            line_id = part.get("line_id") or "L1"
            cleaned.append({"line_id": str(line_id), "amount": float(part["amount"])})
    if cleaned:
        return cleaned
    if decision.refund_amount is not None:
        return [{"line_id": "L1", "amount": float(decision.refund_amount)}]
    return []


def _allowed_status(tool: dict, desired: str) -> str | None:
    """Use the status enum on helpdesk_set_status, never a value the schema rejects."""
    spec = _schema_props(tool).get("status")
    enum = spec.get("enum") if isinstance(spec, dict) else None
    if not isinstance(enum, list) or not enum:
        return desired
    allowed = [str(item) for item in enum]
    if desired in allowed:
        return desired
    fallbacks = {
        "waiting_on_customer": ("waiting_on_customer", "pending", "open"),
        "with_person": ("with_person", "escalated", "open"),
        "solved": ("solved", "closed", "resolved"),
    }
    for candidate in fallbacks.get(desired, ()):
        if candidate in allowed:
            return candidate
    return None


def _idempotency_key(order: dict[str, Any], decision: Decision) -> str:
    amount = decision.refund_amount
    shown = f"{float(amount):.2f}" if isinstance(amount, (int, float)) and not isinstance(amount, bool) else "none"
    return (
        f"{order.get('run_id') or ''}:"
        f"{decision.ticket_id or ''}:"
        f"{decision.order_id or ''}:"
        f"{decision.action}:"
        f"{shown}"
    )


def _honor_prior_approval(db: Any, decision: Decision) -> Decision:
    if decision.action != "approval":
        return decision
    status = db.approval_status(decision.ticket_id, None)
    if status not in {"approved", "settled"} or decision.refund_amount is None:
        return decision
    money_action = decision.money_action if decision.money_action in {"refund", "credit", "replacement"} else "refund"
    shown = f"{decision.refund_amount:.2f}"
    noun = "store credit" if money_action == "credit" else money_action
    decision.action = money_action
    decision.money_action = money_action
    decision.summary = f"Approved a {noun} of {shown} because a manager already approved it."
    decision.reason = "manager approval already granted"
    return decision


async def _pay_lines(
    client: AsyncMCPClient,
    tools: dict[str, dict],
    name: str,
    decision: Decision,
    order_id: str,
    idempotency_key: str,
    customer: Any,
) -> Any:
    """Send one payments call per line. Amounts are integer cents; the decision stays in dollars."""
    last: Any = None
    reason = (decision.reason or "return")[:2000]
    for part in _money_parts(decision):
        cents = _minor_units(part["amount"])
        if cents < 1:
            continue
        last = await _safe_call(
            client,
            tools,
            name,
            {
                "order_id": order_id or None,
                "line_id": part["line_id"],
                "amount": cents,
                "reason": reason,
                "idempotency_key": f"{idempotency_key}:{part['line_id']}"[:200],
                "customer": customer,
                "ticket_id": decision.ticket_id,
                "summary": decision.summary,
            },
        )
    return last


async def _apply_side_effects(
    client: AsyncMCPClient,
    tools: dict[str, dict],
    decision: Decision,
    db: Any,
    order: dict[str, Any],
    world: dict[str, Any] | None = None,
    channel: str = "refund-approvals",
) -> None:
    decision = _enforce_safety(db, decision)
    ticket = decision.ticket_id or ""
    order_id = decision.order_id or ""
    idempotency_key = _idempotency_key(order, decision)
    reply_fields = {
        "ticket_id": ticket or None,
        "message": decision.summary,
        "body": decision.summary,
        "summary": decision.summary,
        "reason": decision.reason,
        "idempotency_key": idempotency_key,
    }
    money_fields = {
        "order_id": order_id or None,
        "id": order_id or None,
        "order": order_id or None,
        "ticket_id": ticket or None,
        "amount": decision.refund_amount,
        "refund_amount": decision.refund_amount,
        "reason": decision.reason,
        "summary": decision.summary,
        "idempotency_key": idempotency_key,
    }
    customer = (decision.details or {}).get("customer") if isinstance(decision.details, dict) else None
    candidates = {**money_fields, **reply_fields, "channel": channel, "customer": customer}
    if decision.action == "refund" and decision.refund_amount is not None:
        name = _find_tool(tools, ("payments_refund", "refund"))
        if name:
            result = await _pay_lines(client, tools, name, decision, order_id, idempotency_key, customer)
            reference = _reference(result)
            if reference and reference not in decision.summary:
                _append_sentence(decision, f"Refund reference {reference}.")
                candidates["message"] = decision.summary
                candidates["body"] = decision.summary
                candidates["summary"] = decision.summary
    elif decision.action == "replacement" and decision.refund_amount is not None:
        # The world exposes payments_replacement (order_id, line_id, idempotency_key), not an inventory tool.
        name = _find_tool(tools, ("payments_replacement", "replacement"))
        result = None
        unavailable = not name
        item_parts = [part for part in _money_parts(decision) if str(part["line_id"]).upper() != "SHIP"]
        for part in item_parts:
            if not name:
                break
            try:
                result = await _safe_call(
                    client,
                    tools,
                    name,
                    {
                        "order_id": order_id or None,
                        "line_id": part["line_id"],
                        "idempotency_key": f"{idempotency_key}:replace:{part['line_id']}"[:200],
                        "reason": decision.reason,
                        "ticket_id": ticket or None,
                    },
                )
            except MCPError as exc:
                logger.info("replacement failed: %s", exc)
                result = None
                unavailable = True
                break
            if any(phrase in _as_text(result).lower() for phrase in ("out of stock", "unavailable", "not available", "declined")):
                unavailable = True
                break
        if unavailable:
            refund_name = _find_tool(tools, ("payments_refund", "refund"))
            if refund_name:
                decision.action = "refund"
                decision.money_action = "refund"
                _append_sentence(decision, "The replacement is unavailable, so this is a refund.")
                candidates["message"] = decision.summary
                candidates["body"] = decision.summary
                candidates["summary"] = decision.summary
                result = await _pay_lines(
                    client,
                    tools,
                    refund_name,
                    decision,
                    order_id,
                    _idempotency_key(order, decision),
                    customer,
                )
        reference = _reference(result)
        if reference and reference not in decision.summary:
            _append_sentence(decision, f"Reference {reference}.")
            candidates["message"] = decision.summary
            candidates["body"] = decision.summary
            candidates["summary"] = decision.summary
    elif decision.action == "credit" and decision.refund_amount is not None:
        name = _find_tool(tools, ("payments_credit", "credit"))
        if name:
            result = await _pay_lines(client, tools, name, decision, order_id, idempotency_key, customer)
            reference = _reference(result)
            if reference and reference not in decision.summary:
                _append_sentence(decision, f"Credit reference {reference}.")
                candidates["message"] = decision.summary
                candidates["body"] = decision.summary
                candidates["summary"] = decision.summary
    elif decision.action == "approval":
        name = _find_tool(tools, ("request_approval", "approval"))
        approval_cents = _minor_units(decision.refund_amount) if decision.refund_amount is not None else 0
        result = None
        if name:
            result = await _safe_call(
                client,
                tools,
                name,
                {
                    **candidates,
                    "amount": approval_cents,
                    "channel": channel,
                    "subject": f"{ticket or order_id} {decision.money_action or 'refund'}"[:200],
                    "idempotency_key": f"{idempotency_key}:approval"[:200],
                    "reason": (decision.reason or "approval")[:2000],
                },
            )
        approval_id = _reference(result) or (f"pending-{ticket}" if ticket else None)
        if approval_id:
            db.save_approval(
                str(approval_id),
                ticket or None,
                order.get("order_id"),
                order.get("run_id"),
                decision.as_dict(),
            )
            if str(approval_id) not in decision.summary:
                _append_sentence(decision, f"Approval {approval_id} is pending.")
                candidates["message"] = decision.summary
                candidates["body"] = decision.summary
                candidates["summary"] = decision.summary
    reply = _find_tool(tools, ("helpdesk_reply", "reply", "comment"))
    if reply:
        await _safe_call(
            client,
            tools,
            reply,
            {**candidates, "id": ticket or None, "ticket_id": ticket or None},
        )
    status_name = _find_tool(tools, ("set_status",))
    if status_name and ticket:
        ticket_status = {
            "approval": "with_person",
            "credit": "waiting_on_customer",
            "reply": "waiting_on_customer",
            "deny": "with_person" if "handed the ticket" in decision.summary.lower() else "solved",
        }.get(decision.action, "solved")
        allowed = _allowed_status(tools[status_name], ticket_status)
        if allowed:
            try:
                await _safe_call(
                    client,
                    tools,
                    status_name,
                    {
                        "ticket_id": ticket,
                        "status": allowed,
                        "idempotency_key": f"{idempotency_key}:status"[:200],
                    },
                )
            except Exception:
                logger.warning("helpdesk_set_status failed for %s", ticket, exc_info=True)


def _reference(result: Any) -> str | None:
    if not isinstance(result, dict):
        return None
    preferred: list[str] = []
    fallback: list[str] = []
    stack: list[Any] = [result]
    seen = 0
    while stack and seen < 60:
        node = stack.pop()
        seen += 1
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict):
            continue
        for key in ("approval_id", "refund_id", "credit_id", "replacement_id"):
            value = node.get(key)
            if value not in (None, ""):
                preferred.append(str(value))
        value = node.get("id") or node.get("reference")
        if isinstance(value, str) and value and not value.startswith("msg_"):
            fallback.append(value)
        for child in node.values():
            if isinstance(child, (dict, list)):
                stack.append(child)
    if preferred:
        return preferred[0]
    return fallback[0] if fallback else None


_settle_locks: dict[str, asyncio.Lock] = {}


def _harness_order(db: Any, row: dict[str, Any]) -> dict[str, Any] | None:
    order_id = row.get("order_id")
    run_id = row.get("run_id")
    order = db.get_order(order_id, run_id) if order_id else None
    product_id = (order or {}).get("product_id")
    if product_id:
        live = db.latest_order(product_id, live_only=True)
        if live and live.get("world_json"):
            return live
    return order


async def settle_approval(db: Any, body: dict[str, Any], event_type: str) -> None:
    """Send the refund or store credit once a manager approves, then reply."""
    data = body.get("data") if isinstance(body.get("data"), dict) else {}
    merged = {**body, **data}
    status = str(merged.get("status") or merged.get("decision") or "").lower()
    lowered_type = event_type.lower()
    if not status and "approv" in lowered_type:
        status = "rejected" if "reject" in lowered_type or "deny" in lowered_type else "approved"
    if status in {"approved", "approve", "granted"}:
        normalized = "approved"
    elif status in {"rejected", "denied", "declined"}:
        normalized = "rejected"
    else:
        return
    approval_id = merged.get("approval_id") or merged.get("id")
    ticket_id = merged.get("ticket_id") or merged.get("ticketId")
    run_id = merged.get("run_id") or merged.get("runId")
    if not ticket_id:
        found = re.search(r"(?:TK|LK)-[A-Za-z0-9-]+", str(merged.get("subject") or ""))
        ticket_id = found.group(0) if found else None
    row = db.get_approval(
        str(approval_id) if approval_id else None,
        str(ticket_id) if ticket_id else None,
        str(run_id) if run_id else None,
    )
    if not row or str(row.get("status")) in {"settled", "rejected"}:
        if not row:
            logger.info("approval webhook matched no stored request")
        return
    lock_key = f"{row.get('run_id') or ''}:{row.get('approval_id') or approval_id or ticket_id}"
    lock = _settle_locks.setdefault(lock_key, asyncio.Lock())
    async with lock:
        current = db.get_approval(
            str(row.get("approval_id")),
            row.get("ticket_id"),
            str(row.get("run_id") or "") or None,
        )
        if not current or str(current.get("status")) in {"settled", "rejected"}:
            return
        try:
            action = json.loads(current.get("action_json") or "{}")
        except json.JSONDecodeError:
            action = {}
        if not isinstance(action, dict):
            action = {}
        if action.get("source") == "larkspur":
            from src.executor import settle_larkspur_approval

            await settle_larkspur_approval(db, current, action, normalized == "approved")
            db.set_approval_status(
                str(current["approval_id"]),
                "settled" if normalized == "approved" else "rejected",
                str(current.get("run_id") or "") or None,
            )
            return
        ticket = str(current.get("ticket_id") or action.get("ticket_id") or "")
        amount = action.get("refund_amount")
        amount_value = float(amount) if isinstance(amount, (int, float)) and not isinstance(amount, bool) else None
        if normalized == "rejected":
            decision = Decision(
                action="deny",
                summary=(
                    f"Ticket {ticket}: A manager declined this refund."
                    if ticket
                    else "A manager declined this refund."
                ),
                reason="a manager declined the refund",
                refund_amount=amount_value,
                ticket_id=ticket or None,
                order_id=str(action.get("order_id")) if action.get("order_id") else None,
                money_action="deny",
            )
        else:
            money_action = str(action.get("money_action") or "refund")
            if money_action not in {"refund", "credit", "replacement"}:
                money_action = "refund"
            shown = f"{amount_value:.2f}" if amount_value is not None else "the approved amount"
            noun = "store credit" if money_action == "credit" else money_action
            decision = Decision(
                action=money_action,
                summary=(
                    f"Ticket {ticket}: Approved a {noun} of {shown} because a manager approved it."
                    if ticket
                    else f"Approved a {noun} of {shown} because a manager approved it."
                ),
                reason="a manager approved it",
                refund_amount=amount_value,
                ticket_id=ticket or None,
                order_id=str(action.get("order_id")) if action.get("order_id") else None,
                money_action=money_action,
            )
        if not isinstance(decision.details, dict):
            decision.details = {}
        decision.details["money_lines"] = action.get("money_lines") or []
        if action.get("customer"):
            decision.details["customer"] = action.get("customer")
        order = _harness_order(db, current) or {}
        world: dict[str, Any] = {}
        if order.get("world_json"):
            try:
                parsed = json.loads(order["world_json"])
            except json.JSONDecodeError:
                parsed = {}
            if isinstance(parsed, dict):
                world = parsed
        url = str(world.get("mcp_url") or "")
        if url.startswith("https://"):
            run_id = str(order.get("run_id") or "")
            client = await open_world_client(url, world, role="delivery", run_id=run_id)
            try:
                tools = cached_run_tools(run_id) or await _cached_tools(client, url, "app")
                settled_mold: dict[str, Any] = {}
                if order.get("mold_json"):
                    try:
                        parsed_mold = json.loads(order["mold_json"])
                    except json.JSONDecodeError:
                        parsed_mold = {}
                    if isinstance(parsed_mold, dict):
                        settled_mold = parsed_mold
                await _apply_side_effects(
                    client,
                    tools,
                    decision,
                    db,
                    order,
                    world,
                    channel=approval_channel(settled_mold),
                )
            except Exception:
                logger.exception("approval settlement failed for %s", lock_key)
                return
            finally:
                await release_world_client(client)
        db.set_approval_status(
            str(current["approval_id"]),
            "settled" if normalized == "approved" else "rejected",
            str(current.get("run_id") or "") or None,
        )
