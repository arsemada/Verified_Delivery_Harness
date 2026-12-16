"""Discover a world knowledge base and execute its policy on each delivery."""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import pprint
import re
from typing import Any

from src.config import DELIVERIES_DIR, env
from src.mcp_client import AsyncMCPClient, MCPError
from src.policy import Decision, decide, extract_policy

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
    "post_",
    "send",
    "delete",
    "mark_",
    "report_",
    "issue",
    "create",
    "update",
    "write",
    "comment",
)
_READ_HINTS = ("list", "read", "view", "search", "get", "fetch", "browse", "kb", "file", "doc", "sop", "catalog")
_FORBIDDEN_COMPLETE = {"webhook_url", "endpoints", "webhook", "callback_url", "endpoint_url"}
_MAX_TOOL_CALLS = 40
_MAX_FILE_CHARS = 80_000
_MAX_CORPUS = 150_000
_LIST_TOOLS: dict[tuple[str, str], list[dict[str, Any]]] = {}
_ASK_QUESTIONS = (
    "What are the return and refund rules, including the window in days and what gets refunded?",
    "When should we offer store credit or an exchange instead of a refund, and what fees apply?",
    "What amount requires approval before a refund or credit, and where is that approval requested?",
    "Which cases are exceptions that go to a person, and how should the customer reply be written?",
)


def _first_secret(world: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = world.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def build_world_token(world: dict[str, Any]) -> str | None:
    """Token for discovery, mark_build_complete, and report_change_live."""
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
    "customer_id": ("customer_id", "customerId"),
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
            logger.warning("world tool %s missing required %s", name, ", ".join(str(key) for key in missing))
    try:
        result = await client.call_tool(name, arguments)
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
    api_key = env("OPENAI_API_KEY")
    if not api_key.startswith("sk-"):
        return extracted
    try:
        from openai import OpenAI

        client = OpenAI(api_key=api_key, timeout=30.0)
        completion = client.chat.completions.create(
            model="gpt-4o-mini",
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
        proposed = json.loads(completion.choices[0].message.content or "{}")
    except Exception:
        logger.exception("model policy extraction failed; keeping the deterministic extract")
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
    for key in ("data", "response", "ticket", "order", "result"):
        inner = flat.get(key)
        if isinstance(inner, dict):
            for inner_key, inner_value in inner.items():
                if inner_key not in flat or flat[inner_key] in (None, "", [], {}):
                    flat[inner_key] = inner_value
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


def _person_ids(result: Any) -> list[tuple[str, str]]:
    people: list[tuple[str, str]] = []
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
                        people.append((persona_id, label))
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


def _requirement_lines(extracted: dict[str, Any], answers: list[tuple[str, str]]) -> list[str]:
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
    for key, label in labels:
        value = extracted.get(key)
        if value not in (None, "", [], False):
            lines.append(f"{label}: {value}")
    for persona_id, answer in answers:
        compact = " ".join(str(answer).split())
        if compact:
            lines.append(f"Asked {persona_id}: {compact[:240]}")
    return lines[:40]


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


async def discover(
    order: dict[str, Any],
    world: dict[str, Any],
    previous_mold: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Read the world KB and return a mold plus the repository files."""
    corpus_parts: list[str] = []
    sources: dict[str, str] = {}
    tool_names: list[str] = []
    answers: list[tuple[str, str]] = []
    url = str(world.get("mcp_url") or "")
    if url.startswith("https://"):
        client = AsyncMCPClient(url, build_world_token(world), timeout=25.0)
        calls = 0
        people: list[tuple[str, str]] = []
        try:
            tools = await _cached_tools(client, url, "factory")
            tool_names = sorted(tools)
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
                page_text = _as_text(page)[:_MAX_FILE_CHARS]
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
                        people.append((persona_id, label))
            if ask_name:
                for persona_id, _label in people:
                    for question in _ASK_QUESTIONS:
                        if calls >= _MAX_TOOL_CALLS:
                            break
                        calls += 1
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
                            continue
                        answer_text = _as_text(answer)[:_MAX_FILE_CHARS]
                        if answer_text.strip():
                            sources[f"ask:{persona_id}:{calls}"] = answer_text
                            corpus_parts.append(answer_text)
                            answers.append((persona_id, answer_text))
        finally:
            await client.aclose()

    corpus = "\n\n".join(part for part in corpus_parts if part.strip())[:_MAX_CORPUS]
    request_text = str(order.get("request_text") or "")
    if request_text and request_text not in corpus:
        corpus = f"{corpus}\n\n{request_text}".strip()
    extracted = await asyncio.to_thread(_extract_thresholds, corpus)
    previous_extracted = previous_mold.get("extracted") if isinstance(previous_mold, dict) else None
    if isinstance(previous_extracted, dict):
        extracted = _overlay_policy(previous_extracted, extracted)
    requirements = _requirement_lines(extracted, answers)
    version = str(order.get("release_version") or "1.0.0")
    client_name = str(order.get("client_name") or "client")
    product_id = str(order.get("product_id") or "")
    run_id = str(order.get("run_id") or "")
    summary = _summary(request_text, client_name)
    mold = {
        "product_id": product_id,
        "client_name": client_name,
        "run_id": run_id,
        "version": version,
        "summary": summary,
        "extracted": extracted,
        "rules_text": corpus,
        "sources": [key for key in sources if not key.startswith("list_") and ":" not in key][:40]
        or list(sources)[:40],
        "tools": tool_names,
        "requirements": requirements,
    }
    files: dict[str, str] = {
        "mold.json": json.dumps(mold, ensure_ascii=False, indent=2, sort_keys=True),
        "README.md": _render_readme(client_name, product_id, run_id, version, summary),
        "policy.py": _render_policy_module(client_name, version, extracted),
        "REQUIREMENTS.md": "\n".join(f"- {line}" for line in requirements) + ("\n" if requirements else ""),
    }
    for path, text in sources.items():
        if not _looks_like_path(path):
            continue
        files[_safe_name(path)] = text[:_MAX_FILE_CHARS]
    return {"mold": mold, "files": files, "summary": summary}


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
    client = AsyncMCPClient(url, build_world_token(world), timeout=25.0)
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

    client = AsyncMCPClient(url, deliver_world_token(world), timeout=25.0)
    context = _CALL_CONTEXT.set({"run_id": str((order or {}).get("run_id") or "")})
    try:
        tools = await _cached_tools(client, url, "app")
        returns_window = (mold.get("extracted") or {}).get("handoff_returns_window_days")
        case_payload = await _hydrate_ticket(client, tools, case_payload, returns_window)
        decision = decide(mold, case_payload, virtual_now)
        decision = _honor_prior_approval(db, decision)
        await _apply_side_effects(client, tools, decision, db, order or {}, world)
        status = "deferred" if decision.action == "approval" else "handled"
        return decision.summary, status
    finally:
        _CALL_CONTEXT.reset(context)
        await client.aclose()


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
    """Sum of prices paid on the order record itself, never a figure from the customer message."""
    lines = order.get("lines") or order.get("items") or order.get("line_items")
    if isinstance(lines, list):
        total = 0.0
        found = False
        for line in lines:
            if not isinstance(line, dict):
                continue
            paid = _money_field(line.get("price_paid") or line.get("price") or line.get("amount") or line.get("total"))
            if paid is None:
                continue
            found = True
            total += paid
        if found:
            return round(total, 2)
    return _money_field(order.get("total") or order.get("amount") or order.get("price") or order.get("price_paid"))


def _count_returns(result: Any) -> int | None:
    if isinstance(result, list):
        return len(result)
    if not isinstance(result, dict):
        return None
    flat = _unwrap_record(result)
    for key in ("count", "returns_count", "total"):
        value = flat.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
    for key in ("returns", "items", "tickets"):
        value = flat.get(key)
        if isinstance(value, list):
            return len(value)
    return None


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
            verified_keys = {
                "lines",
                "items",
                "line_items",
                "amount",
                "total",
                "price",
                "price_paid",
                "shipping",
                "shipping_fee",
                "shipping_amount",
                "final_sale",
                "gift",
                "is_gift",
                "gift_flag",
                "open_dispute",
                "dispute",
                "delivered_at",
                "delivery_date",
            }
            for key, value in flat_order.items():
                if value in (None, "", [], {}):
                    continue
                if key in verified_keys or key not in merged or merged[key] in (None, "", [], {}):
                    merged[key] = value
            merged["order_id"] = order_id
            merged["_from_live_order"] = True
            merged["_order_lookup"] = "ok"
            merged["_verified_item_total"] = _verified_item_total(flat_order)
            merged["_verified_shipping"] = _money_field(
                flat_order.get("shipping_fee") or flat_order.get("shipping") or flat_order.get("shipping_amount")
            )
            merged["_order_final_sale"] = _flag(flat_order, "final_sale", "is_final_sale")
            merged["_order_gift"] = _flag(flat_order, "gift", "is_gift", "gift_flag")
            merged["_order_dispute"] = _flag(flat_order, "open_dispute", "dispute", "payment_dispute")
            merged["_order_defective"] = _flag(flat_order, "defective", "is_defective")
        elif order_id:
            merged["_order_lookup"] = "failed"
    elif order_id:
        merged["_order_lookup"] = "failed"
    returns_tool = _find_tool(tools, ("customer_returns",))
    email = merged.get("email") or merged.get("customer_email")
    customer_id = merged.get("customer_id") or merged.get("customerId")
    if returns_tool and (email or customer_id):
        try:
            returns = await _safe_call(
                client,
                tools,
                returns_tool,
                {
                    "email": email,
                    "customer_email": email,
                    "customer_id": customer_id,
                    "id": customer_id,
                    "days": returns_window or 90,
                    "window_days": returns_window or 90,
                },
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
    block = _eligibility_block(details)
    if block and decision.action in {"refund", "credit", "replacement", "approval"}:
        if block == "unverified_order":
            decision.action = "reply"
            decision.money_action = "reply"
            decision.refund_amount = None
            decision.summary = f"{prefix}Could not verify the order total, so no refund or credit was sent."
            decision.reason = "order total was not verified"
            return decision
        reasons = {
            "final_sale": "the item is final sale and cannot be returned",
            "customer_damaged": "the item was damaged by the customer and is not a defect",
            "worn": "the item is worn or used and is not a defect",
            "past_cutoff": "the return is past the 60-day cutoff",
        }
        decision.action = "deny"
        decision.money_action = "deny"
        decision.refund_amount = None
        decision.reason = reasons.get(block, "the return is not eligible")
        decision.summary = f"{prefix}{decision.reason[0].upper()}{decision.reason[1:]}."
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
        decision.summary = f"{prefix}Requested manager approval before a {decision.money_action} of {shown}."
    return decision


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


async def _apply_side_effects(
    client: AsyncMCPClient,
    tools: dict[str, dict],
    decision: Decision,
    db: Any,
    order: dict[str, Any],
    world: dict[str, Any] | None = None,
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
    candidates = {**money_fields, **reply_fields, "channel": "#refund-approvals"}
    if decision.action == "refund" and decision.refund_amount is not None:
        name = _find_tool(tools, ("payments_refund", "refund"))
        if name:
            result = await _safe_call(client, tools, name, candidates)
            reference = _reference(result)
            if reference and reference not in decision.summary:
                decision.summary = decision.summary.rstrip(".") + f". Refund reference {reference}."
                candidates["message"] = decision.summary
                candidates["body"] = decision.summary
                candidates["summary"] = decision.summary
    elif decision.action == "replacement" and decision.refund_amount is not None:
        name = _find_tool(tools, ("replacement",))
        result = await _safe_call(client, tools, name, candidates) if name else None
        result_text = _as_text(result).lower()
        unavailable = (not name) or any(
            phrase in result_text for phrase in ("out of stock", "unavailable", "not available", "declined")
        )
        if unavailable:
            refund_name = _find_tool(tools, ("payments_refund", "refund"))
            if refund_name:
                decision.action = "refund"
                decision.money_action = "refund"
                decision.summary = decision.summary.rstrip(".") + ". The replacement is unavailable, so this is a refund."
                candidates["action"] = "refund"
                candidates["idempotency_key"] = _idempotency_key(order, decision)
                candidates["message"] = decision.summary
                candidates["body"] = decision.summary
                candidates["summary"] = decision.summary
                result = await _safe_call(client, tools, refund_name, candidates)
        reference = _reference(result)
        if reference and reference not in decision.summary:
            decision.summary = decision.summary.rstrip(".") + f". Reference {reference}."
            candidates["message"] = decision.summary
            candidates["body"] = decision.summary
            candidates["summary"] = decision.summary
    elif decision.action == "credit" and decision.refund_amount is not None:
        name = _find_tool(tools, ("payments_credit", "credit"))
        if name:
            result = await _safe_call(client, tools, name, candidates)
            reference = _reference(result)
            if reference and reference not in decision.summary:
                decision.summary = decision.summary.rstrip(".") + f". Credit reference {reference}."
                candidates["message"] = decision.summary
                candidates["body"] = decision.summary
                candidates["summary"] = decision.summary
    elif decision.action == "approval":
        name = _find_tool(tools, ("request_approval", "approval"))
        result = await _safe_call(client, tools, name, candidates) if name else None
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
                decision.summary = decision.summary.rstrip(".") + f". Approval {approval_id} is pending."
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
        await _safe_call(
            client,
            tools,
            status_name,
            {"ticket_id": ticket, "id": ticket, "status": ticket_status, "state": ticket_status},
        )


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
    if not ticket_id:
        found = re.search(r"TK-[A-Za-z0-9-]+", str(merged.get("subject") or ""))
        ticket_id = found.group(0) if found else None
    row = db.get_approval(
        str(approval_id) if approval_id else None,
        str(ticket_id) if ticket_id else None,
    )
    if not row or str(row.get("status")) in {"settled", "rejected"}:
        if not row:
            logger.info("approval webhook matched no stored request")
        return
    lock_key = str(row.get("approval_id") or approval_id or ticket_id)
    lock = _settle_locks.setdefault(lock_key, asyncio.Lock())
    async with lock:
        current = db.get_approval(str(row.get("approval_id")), row.get("ticket_id"))
        if not current or str(current.get("status")) in {"settled", "rejected"}:
            return
        try:
            action = json.loads(current.get("action_json") or "{}")
        except json.JSONDecodeError:
            action = {}
        if not isinstance(action, dict):
            action = {}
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
            client = AsyncMCPClient(url, deliver_world_token(world), timeout=25.0)
            try:
                tools = await _cached_tools(client, url, "app")
                await _apply_side_effects(client, tools, decision, db, order, world)
            except Exception:
                logger.exception("approval settlement failed for %s", lock_key)
                return
            finally:
                await client.aclose()
        db.set_approval_status(str(current["approval_id"]), "settled" if normalized == "approved" else "rejected")
