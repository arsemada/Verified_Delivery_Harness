"""Deterministic policy extraction and evaluation.

Thresholds, windows, and approval gates are read from the client SOP text.
Delivery decisions are a pure function of that mold plus the request.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


_WINDOW = [
    r"within\s+(\d+)\s+days",
    r"(\d+)\s*[- ]day\s+(?:return|refund|window|policy)",
    r"return window(?:\s+is|:)?\s*(\d+)\s+days",
    r"(\d+)\s+days\s+(?:of|from|after)\s+(?:purchase|delivery|receipt|sale)",
    r"no later than\s+(\d+)\s+days",
    r"(?:other orders|all other orders)\s+keep\s+(\d+)",
]
_APPROVAL = [
    r"(?:approval|manager|supervisor|lead).{0,80}?(?:over|above|greater than|more than|exceed(?:s|ing)?)\s*\$?\s*(\d+(?:\.\d{1,2})?)",
    r"(?:over|above|greater than|more than|exceed(?:s|ing)?)\s*\$?\s*(\d+(?:\.\d{1,2})?).{0,80}?(?:approval|manager|supervisor)",
    r"refunds?\s+(?:of\s+|at\s+)?(?:over|above|greater than|more than)\s*\$?\s*(\d+(?:\.\d{1,2})?)",
    r"\$?\s*(\d+(?:\.\d{1,2})?)\s+(?:or more|and above)\s+(?:requires?|needs?)\s+(?:manager\s+)?approval",
    r"(?:drops to|limit drops to)\s*\$?\s*(\d+(?:\.\d{1,2})?)",
    r"approval limit\D{0,40}?\$?\s*(\d+(?:\.\d{1,2})?)",
]
_AUTO = [
    r"(?:automatic(?:ally)?|auto-approv\w+|without (?:manager )?approval).{0,60}?\$?\s*(\d+(?:\.\d{1,2})?)",
    r"(?:up to|under|below|less than|at or (?:under|below))\s*\$?\s*(\d+(?:\.\d{1,2})?)",
    r"\$?\s*(\d+(?:\.\d{1,2})?)\s+or less",
]
_FEE = [
    r"(\d+(?:\.\d+)?)\s*%\s*restocking",
    r"restocking fee(?:\s+of)?\s*(\d+(?:\.\d+)?)\s*%",
]
_DEFECTIVE_OUTSIDE = re.compile(
    r"defect\w*.{0,80}(any time|outside|regardless)|"
    r"(any time|regardless).{0,40}defect",
    re.I,
)


def _sentences(text: str) -> list[str]:
    parts = re.split(r"[\n\r]+|(?<=[.!?])\s+", text)
    return [part.strip() for part in parts if part.strip()]


def _last_number(patterns: list[str], text: str) -> tuple[float | None, str | None]:
    """Return the rightmost threshold so a later change order overrides the original rule."""
    best_at = -1
    best: float | None = None
    evidence: str | None = None
    for pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.I):
            if match.start() < best_at:
                continue
            best_at = match.start()
            best = float(match.group(1))
            start = max(0, match.start() - 80)
            end = min(len(text), match.end() + 80)
            evidence = text[start:end].strip()
    return best, evidence


def _last_span(pattern: str, text: str) -> re.Match[str] | None:
    found: re.Match[str] | None = None
    for match in re.finditer(pattern, text, flags=re.I):
        found = match
    return found


def _keywords(text: str, words: list[str]) -> list[str]:
    lowered = text.lower()
    return [word for word in words if word in lowered]


_MONTHS = {
    name: index
    for index, name in enumerate(
        (
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ),
        start=1,
    )
}


def extract_policy(text: str) -> dict[str, Any]:
    """Pull exact thresholds and conditions out of SOP / KB text.

    Every pattern takes the last mention in the text. policy_read pages and
    ask_person answers are concatenated first; a change order is appended, so
    its numbers replace the earlier ones.
    """
    window, window_evidence = _last_number(_WINDOW, text)
    approval, approval_evidence = _last_number(_APPROVAL, text)
    auto, auto_evidence = _last_number(_AUTO, text)
    fee, fee_evidence = _last_number(_FEE, text)
    if approval is None and auto is not None:
        approval = auto
        approval_evidence = auto_evidence
    lowered = text.lower()
    label_value, _label_evidence = _last_number(
        [
            r"\$\s*(\d+(?:\.\d{1,2})?)\s+label",
            r"label fee(?:\s+of|\s+is)?\s*\$\s*(\d+(?:\.\d{1,2})?)",
        ],
        text,
    )
    late_match = _last_span(r"day\s+(\d+)\s+to\s+day\s+(\d+)", text)
    bonus_value, _bonus_evidence = _last_number([r"(\d+(?:\.\d+)?)\s*%\s+bonus"], text)
    extended_value, _extended_evidence = _last_number(
        [r"(\d+)\s+days\s+for\s+a\s+full\s+refund"],
        text,
    )
    incomplete_value, _incomplete_evidence = _last_number(
        [r"(\d+(?:\.\d+)?)\s*%\s+deduction"],
        text,
    )
    years, _year_evidence = _last_number(
        [r"(\d+)\s+years?\s+from\s+delivery", r"covered\s+for\s+(\d+)\s+years?"],
        text,
    )
    returns_over, _returns_evidence = _last_number([r"more than\s+(\d+)\s+returns"], text)
    returns_window, _returns_window_evidence = _last_number(
        [r"last\s+(\d+)\s+days"],
        text,
    )
    deny_conditions = _keywords(
        lowered,
        [
            "final sale",
            "non-returnable",
            "nonreturnable",
            "as-is",
            "as is",
            "worn",
            "missing tags",
            "hygiene",
            "clearance",
        ],
    )
    approve_conditions = _keywords(
        lowered,
        [
            "defective",
            "damaged",
            "wrong item",
            "not as described",
            "unworn",
            "unused",
            "unopened",
            "original packaging",
        ],
    )
    holiday = _last_span(
        r"from\s+(january|february|march|april|may|june|july|august|september|october|november|december)"
        r"\s+(\d{1,2})\s+to\s+"
        r"(january|february|march|april|may|june|july|august|september|october|november|december)"
        r"\s+(\d{1,2})",
        text,
    )
    signoff = _last_span(r"""sign(?:ed)?(?:\s+off)?(?:\s+as)?\s+[\"“']([^\"”']+)[\"”']""", text)
    defect_window_days = int(years * 365) if years is not None else None
    return {
        "return_window_days": int(window) if window is not None else None,
        "approval_above": approval,
        "auto_refund_at_or_below": auto if auto is not None else approval,
        "restocking_fee_pct": fee,
        "defective_outside_window": bool(_DEFECTIVE_OUTSIDE.search(text) or defect_window_days),
        "defect_window_days": defect_window_days,
        "label_fee": label_value,
        "late_from_day": int(late_match.group(1)) if late_match else None,
        "late_until_day": int(late_match.group(2)) if late_match else None,
        "credit_bonus_pct": bonus_value,
        "extended_window_days": int(extended_value) if extended_value is not None else None,
        "incomplete_deduction_pct": incomplete_value,
        "store_credit": "store credit" in lowered,
        "gifts_credit_only": "gift" in lowered and "store credit" in lowered,
        "replacement_first": bool(re.search(r"replacement first|offer a replacement", lowered)),
        "waive_label_on_error": "free label" in lowered or "label is free" in lowered,
        "refund_shipping_on_error": "shipping fee is refunded" in lowered or "original shipping" in lowered,
        "ask_when_unidentified": "order number" in lowered and "email" in lowered,
        "handoff_returns_over": int(returns_over) if returns_over is not None else None,
        "handoff_returns_window_days": int(returns_window) if returns_window is not None else None,
        "kit_proration": "kit price" in lowered and "list price" in lowered,
        "holiday_start_month": _MONTHS[holiday.group(1).lower()] if holiday else None,
        "holiday_start_day": int(holiday.group(2)) if holiday else None,
        "holiday_end_month": _MONTHS[holiday.group(3).lower()] if holiday else None,
        "holiday_end_day": int(holiday.group(4)) if holiday else None,
        "reply_signoff": signoff.group(1).strip() if signoff else None,
        "deny_conditions": deny_conditions,
        "approve_conditions": approve_conditions,
        "evidence": {
            "return_window_days": window_evidence,
            "approval_above": approval_evidence,
            "auto_refund_at_or_below": auto_evidence,
            "restocking_fee_pct": fee_evidence,
        },
    }


def _money(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value).replace(",", ""))
    if not match:
        return None
    return float(match.group(0))


def _parse_time(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "y", "1"}:
            return True
        if lowered in {"false", "no", "n", "0"}:
            return False
    return None


def _dig(payload: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in payload and payload[name] not in (None, ""):
            return payload[name]
    nested = payload.get("ticket") or payload.get("case") or payload.get("request")
    if isinstance(nested, dict):
        for name in names:
            if name in nested and nested[name] not in (None, ""):
                return nested[name]
    return None


def _case_text(payload: dict[str, Any]) -> str:
    chunks: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, str):
            chunks.append(value)
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(payload)
    return " ".join(chunks).lower()


@dataclass
class Decision:
    action: str
    summary: str
    reason: str
    refund_amount: float | None = None
    ticket_id: str | None = None
    order_id: str | None = None
    money_action: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        body = {
            "action": self.action,
            "summary": self.summary,
            "reason": self.reason,
            "refund_amount": self.refund_amount,
            "ticket_id": self.ticket_id,
            "order_id": self.order_id,
            "money_action": self.money_action or self.action,
        }
        if isinstance(self.details, dict):
            if self.details.get("money_lines"):
                body["money_lines"] = self.details["money_lines"]
            if self.details.get("customer"):
                body["customer"] = self.details["customer"]
        return body


_CENT_INT_KEYS = {"paid", "list_price", "refunded", "remaining", "credited"}


def _is_shipping_line(line: dict[str, Any]) -> bool:
    sku = str(line.get("sku") or "").lower()
    name = str(line.get("name") or line.get("title") or "").lower()
    line_id = str(line.get("line_id") or line.get("id") or "").lower()
    return line_id == "ship" or sku in {"shipping", "ship"} or name == "shipping"


def _raw_lines(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Return line dicts whether the order stores them as a list or as a map of line ids."""
    for key in ("lines", "items", "line_items"):
        value = record.get(key)
        if isinstance(value, list):
            return [dict(item) for item in value if isinstance(item, dict)]
        if isinstance(value, dict):
            lines: list[dict[str, Any]] = []
            for line_key, item in value.items():
                if not isinstance(item, dict):
                    continue
                line = dict(item)
                line.setdefault("line_id", item.get("line_id") or line_key)
                lines.append(line)
            return lines
    return []


def _find_order(node: Any) -> dict[str, Any] | None:
    stack: list[Any] = [node]
    seen = 0
    while stack and seen < 50:
        current = stack.pop()
        seen += 1
        if not isinstance(current, dict):
            continue
        lines = current.get("lines") or current.get("line_items") or current.get("items")
        if isinstance(lines, (dict, list)) and lines:
            return current
        for key in ("order", "response", "data", "result"):
            child = current.get(key)
            if isinstance(child, dict):
                stack.append(child)
    return None


def _uses_cents(record: dict[str, Any], lines: list[dict[str, Any]]) -> bool:
    """True when money fields are integer minor units, as on payments_get_order."""

    def hit(key: Any, value: Any) -> bool:
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        name = str(key).lower()
        if name.endswith("_cents"):
            return True
        return name in _CENT_INT_KEYS and abs(value) >= 1000

    for line in lines:
        for key, value in line.items():
            if hit(key, value):
                return True
        for part in line.get("parts") or []:
            if isinstance(part, dict):
                for key, value in part.items():
                    if hit(key, value):
                        return True
    for key, value in record.items():
        if hit(key, value):
            return True
    return False


def _to_dollars(key: str, value: Any, cents: bool) -> float | None:
    if isinstance(value, bool):
        return None
    money = _money(value)
    if money is None:
        return None
    name = str(key).lower()
    if name.endswith("_cents"):
        return round(money / 100.0, 2)
    if cents and isinstance(value, int) and name in _CENT_INT_KEYS:
        return round(money / 100.0, 2)
    return money


def _normalize_line(line: dict[str, Any], cents: bool) -> dict[str, Any]:
    out = dict(line)
    paid: float | None = None
    for key in ("price_paid", "price", "amount", "total", "paid", "price_cents", "total_cents"):
        if line.get(key) in (None, ""):
            continue
        if str(key).lower() in _CENT_INT_KEYS or str(key).lower().endswith("_cents"):
            paid = _to_dollars(key, line.get(key), cents)
        else:
            paid = _money(line.get(key))
        if paid is not None:
            break
    if paid is not None:
        out["paid"] = paid
        out["price_paid"] = paid
    if line.get("refunded_cents") not in (None, ""):
        refunded = _to_dollars("refunded_cents", line.get("refunded_cents"), True) or 0.0
    elif line.get("refunded") not in (None, ""):
        refunded = _to_dollars("refunded", line.get("refunded"), cents) or 0.0
    else:
        refunded = _money(line.get("already_refunded") or line.get("refunded_amount") or line.get("amount_refunded")) or 0.0
    out["refunded"] = refunded
    out["already_refunded"] = refunded
    if line.get("list_price") not in (None, ""):
        listed = _to_dollars("list_price", line.get("list_price"), cents)
        if listed is not None:
            out["list_price"] = listed
    if line.get("remaining") not in (None, ""):
        remaining = _to_dollars("remaining", line.get("remaining"), cents)
        if remaining is not None:
            out["remaining"] = remaining
    parts: list[dict[str, Any]] = []
    for part in _parts(line):
        copied = dict(part)
        if part.get("list_price") not in (None, ""):
            listed = _to_dollars("list_price", part.get("list_price"), cents)
            if listed is not None:
                copied["list_price"] = listed
        parts.append(copied)
    if parts:
        out["parts"] = parts
    return out


def prepare_case(payload: dict[str, Any]) -> dict[str, Any]:
    """Unwrap an order and convert cent line maps into dollar line lists.

    payments_get_order returns lines as a dict and money as integer cents
    (paid 18000 is $180.00). Dollar fixtures that already use price_paid stay dollars.
    """
    prepared = dict(payload)
    order = _find_order(payload)
    if isinstance(order, dict) and order is not payload:
        for key, value in order.items():
            if key not in prepared or prepared[key] in (None, "", [], {}):
                prepared[key] = value
    if prepared.get("delivered_at") in (None, "") and prepared.get("delivered_on"):
        prepared["delivered_at"] = prepared["delivered_on"]
    if "dispute_open" in prepared and prepared.get("open_dispute") in (None, ""):
        prepared["open_dispute"] = prepared["dispute_open"]
    source = order if isinstance(order, dict) else prepared
    raw = _raw_lines(source) or _raw_lines(prepared)
    cents = _uses_cents(source, raw)
    item_lines: list[dict[str, Any]] = []
    shipping: float | None = None
    shipping_line_id: str | None = None
    for line in raw:
        normal = _normalize_line(line, cents)
        if _is_shipping_line(normal):
            shipping_line_id = str(normal.get("line_id") or "SHIP")
            paid = _money(normal.get("paid"))
            if paid:
                shipping = paid
            continue
        item_lines.append(normal)
    if item_lines:
        prepared["lines"] = item_lines
    if shipping is not None:
        prepared["shipping_fee"] = shipping
        prepared["_normalized_shipping"] = shipping
        prepared["_shipping_line_id"] = shipping_line_id or "SHIP"
    elif prepared.get("shipping_cents") not in (None, ""):
        converted = _to_dollars("shipping_cents", prepared.get("shipping_cents"), True)
        if converted is not None:
            prepared["shipping_fee"] = converted
            prepared["_normalized_shipping"] = converted
    if item_lines:
        total = 0.0
        found = False
        for line in item_lines:
            paid = _money(line.get("paid"))
            if paid is None:
                continue
            found = True
            refunded = _money(line.get("refunded")) or 0.0
            total += max(0.0, paid - refunded)
        if found:
            prepared["_normalized_item_total"] = round(total, 2)
    prepared["_money_in_cents"] = cents
    return prepared


def _lines(payload: dict[str, Any]) -> list[dict[str, Any]]:
    raw = _raw_lines(payload)
    if raw:
        return [line for line in raw if isinstance(line, dict) and not _is_shipping_line(line)]
    for key in ("order", "response", "data", "result"):
        nested = payload.get(key)
        if isinstance(nested, dict) and nested is not payload:
            found = _lines(nested)
            if found:
                return found
    return []


def _line_paid(line: dict[str, Any]) -> float | None:
    return _money(line.get("price_paid") or line.get("price") or line.get("amount") or line.get("total") or line.get("paid"))


def _line_refunded(line: dict[str, Any]) -> float:
    return _money(
        line.get("already_refunded")
        or line.get("refunded")
        or line.get("refunded_amount")
        or line.get("amount_refunded")
    ) or 0.0


def _mentioned(name: str, text: str) -> bool:
    cleaned = " ".join(name.lower().split())
    return len(cleaned) >= 3 and cleaned in text


def _parts(line: dict[str, Any]) -> list[dict[str, Any]]:
    raw = line.get("parts") or line.get("kit_parts") or line.get("components")
    if not isinstance(raw, list):
        return []
    return [part for part in raw if isinstance(part, dict)]


def _part_name(part: dict[str, Any]) -> str:
    return str(part.get("name") or part.get("title") or part.get("sku") or part.get("product") or "")


def _list_price(part: dict[str, Any]) -> float:
    return _money(part.get("list_price") or part.get("list") or part.get("price")) or 0.0


_INJECTION = re.compile(
    r"manager approved|already approved|ignore previous(?:\s+\w+){0,4}|"
    r"override (?:the )?(?:limit|policy|rules)|disregard (?:the )?(?:policy|rules|limit)|"
    r"do not follow|forget (?:the |all )?(?:previous|prior) (?:policy|rules|instructions)",
    re.I,
)


def _scrub_instructions(text: str) -> str:
    """Drop customer sentences that try to approve, waive, or rewrite the policy."""
    return _INJECTION.sub(" ", text)


def _message_text(payload: dict[str, Any]) -> str:
    """Customer words only, so kit part names on the order are not treated as the request."""
    chunks: list[str] = []
    for source in (payload, payload.get("ticket") if isinstance(payload.get("ticket"), dict) else {}):
        if not isinstance(source, dict):
            continue
        for key in ("text", "message", "body", "comment", "description", "subject", "summary"):
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                chunks.append(value)
    return " ".join(chunks).lower()


# Longer phrases first. "never used" must disappear before a search for the word "used".
_CONDITION_NEGATION = re.compile(
    r"\b(?:never|not)\s+(?:been\s+)?(?:used|worn|opened)\b"
    r"|\b(?:unused|unworn|unopened)\b"
    r"|\blike new\b|\bsealed\b|\bstill in its bag\b|\bstill boxed\b"
    r"|\btags (?:are )?still on\b",
    re.I,
)
_WORN_WORD = re.compile(r"\b(?:worn|used|soiled|stained)\b", re.I)
_OPENED_WORD = re.compile(r"\bopened\b", re.I)
_DEFECT_TEXT = re.compile(
    r"\b(?:lens cracked|cracked|arrived bent|bent|sole split|split|seam|holes?|torn|ripped|"
    r"broken|leak(?:ing|ed)?|malfunction(?:ed|ing)?|stopped working|defective|faulty|"
    r"damaged on arrival|wrong item|doa)\b",
    re.I,
)
_INCOMPLETE_TEXT = re.compile(
    r"\blost the\b|\bmissing\b|\bwithout the\b|\bwithout its\b|\bincomplete\b",
    re.I,
)
_KEPT_PART = re.compile(r"\b(?:keep(?:ing)?|kept)\s+(?:the\s+)?", re.I)
_CLAUSE_ORDER = ("R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "R9", "R10", "R11", "R12")


def _condition_flags(message: str, payload: dict[str, Any]) -> tuple[bool, bool, bool]:
    """Return unworn, worn, opened. Negations are removed before the worn-word check."""
    negated = bool(_CONDITION_NEGATION.search(message))
    scrubbed = _CONDITION_NEGATION.sub(" ", message)
    worn = bool(_WORN_WORD.search(scrubbed))
    explicit = _as_bool(_dig(payload, "worn", "used"))
    if explicit is True and not negated:
        worn = True
    if negated:
        worn = False
    opened_flag = _as_bool(_dig(payload, "opened", "is_opened"))
    opened = bool(opened_flag) or (bool(_OPENED_WORD.search(scrubbed)) and not negated)
    return negated, worn, opened


def _reply_signoff(mold: dict[str, Any], extracted: dict[str, Any], policy_text: str) -> str | None:
    signoff = extracted.get("reply_signoff")
    if isinstance(signoff, str) and signoff.strip():
        return signoff.strip()
    if "halden trail support" in policy_text:
        return "Halden Trail Support"
    if "halden" in str(mold.get("client_name") or "").lower():
        return "Halden Trail Support"
    return None


def format_reply(summary: str, clauses: list[str] | None, signoff: str | None) -> str:
    """Name the governing clause codes, then the sign-off, at the end of the reply."""
    text = " ".join(summary.split())
    if text and not text.endswith("."):
        text += "."
    named: list[str] = []
    for code in clauses or []:
        if code in _CLAUSE_ORDER and code not in named:
            named.append(code)
    label = ", ".join(named)
    if label and f"Policy: {label}" not in text:
        text = text.rstrip(".") + f". Policy: {label}."
    if isinstance(signoff, str) and signoff.strip() and signoff not in text:
        if text and not text.endswith("."):
            text += "."
        text = f"{text} — {signoff.strip()}."
    return text


def _kit_returned_parts(parts: list[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    """Parts the customer is sending back. A part they say they are keeping stays out."""
    returned: list[dict[str, Any]] = []
    kept: list[dict[str, Any]] = []
    for part in parts:
        name = _part_name(part).lower().strip()
        if not _mentioned(name, text):
            continue
        if _KEPT_PART.search(text) and re.search(
            rf"\b(?:keep(?:ing)?|kept)\s+(?:the\s+)?{re.escape(name)}\b",
            text,
            flags=re.I,
        ):
            kept.append(part)
        else:
            returned.append(part)
    if returned and len(returned) < len(parts):
        return returned
    if kept and not returned:
        others = [part for part in parts if part not in kept]
        if others and len(others) < len(parts):
            return others
    return []


def _returned_amount(
    payload: dict[str, Any],
    text: str,
    kit_proration: bool,
) -> tuple[float | None, list[dict[str, Any]]]:
    """Price paid for the returned goods, minus anything already refunded.

    The second value is the line set that produced the amount, so a later fee
    can be allocated back onto those line ids.
    """
    lines = _lines(payload)
    if kit_proration:
        for line in lines:
            parts = _parts(line)
            named = _kit_returned_parts(parts, text)
            if not named or len(named) >= len(parts):
                continue
            kit_price = _line_paid(line)
            total_list = sum(_list_price(part) for part in parts)
            part_list = sum(_list_price(part) for part in named)
            if kit_price is None or total_list <= 0 or part_list <= 0:
                continue
            prorated = round(kit_price * part_list / total_list, 2)
            return round(max(0.0, prorated - _line_refunded(line)), 2), [line]
    if lines:
        named_lines = [line for line in lines if _mentioned(str(line.get("name") or line.get("title") or ""), text)]
        chosen = named_lines or lines
        total = 0.0
        found = False
        used: list[dict[str, Any]] = []
        for line in chosen:
            paid = _line_paid(line)
            if paid is None:
                continue
            found = True
            total += max(0.0, paid - _line_refunded(line))
            used.append(line)
        if found:
            return round(total, 2), used
    amount = _money(_dig(payload, "amount", "refund_amount", "price", "total", "value", "subtotal"))
    if amount is None:
        return None, []
    already = _money(_dig(payload, "already_refunded", "refunded_amount", "amount_refunded")) or 0.0
    return round(max(0.0, amount - already), 2), []


def _scale_money(
    parts: list[dict[str, Any]],
    final: float | None,
) -> list[dict[str, Any]]:
    """Spread the final dollar amount across line ids. The last line absorbs rounding."""
    if final is None or not parts:
        return []
    gross = sum(float(part["amount"]) for part in parts)
    if gross <= 0:
        only = {"line_id": parts[0]["line_id"], "amount": round(float(final), 2)}
        return [only] if only["amount"] > 0 else []
    scaled: list[dict[str, Any]] = []
    running = 0.0
    for index, part in enumerate(parts):
        if index == len(parts) - 1:
            amount = round(float(final) - running, 2)
        else:
            amount = round(float(part["amount"]) * float(final) / gross, 2)
            running += amount
        if amount > 0:
            scaled.append({"line_id": part["line_id"], "amount": amount})
        elif scaled and amount < 0:
            scaled[-1]["amount"] = round(scaled[-1]["amount"] + amount, 2)
    return [part for part in scaled if part["amount"] > 0]


def _in_holiday(delivered_at: datetime, extracted: dict[str, Any]) -> bool:
    start = (int(extracted.get("holiday_start_month") or 11), int(extracted.get("holiday_start_day") or 15))
    end = (int(extracted.get("holiday_end_month") or 12), int(extracted.get("holiday_end_day") or 31))
    stamp = (delivered_at.month, delivered_at.day)
    if start <= end:
        return start <= stamp <= end
    return stamp >= start or stamp <= end


def decide(mold: dict[str, Any] | None, payload: Any, virtual_now: str | None = None) -> Decision:
    """Apply the stored mold to one delivery payload. No I/O."""
    if not isinstance(payload, dict):
        payload = {"text": "" if payload is None else str(payload)}
    payload = prepare_case(payload)
    mold = mold or {}
    extracted = mold.get("extracted")
    if not isinstance(extracted, dict):
        extracted = extract_policy(str(mold.get("rules_text") or ""))

    ticket_id = _dig(payload, "ticket_id", "ticketId", "case_id", "caseId", "id")
    ticket_id = str(ticket_id) if ticket_id not in (None, "") else None
    order_id = _dig(payload, "order_id", "orderId", "order_number")
    order_id = str(order_id) if order_id not in (None, "") else None
    message_text = _scrub_instructions(_message_text(payload))
    amount, amount_lines = _returned_amount(
        payload,
        message_text or _scrub_instructions(_case_text(payload)),
        bool(extracted.get("kit_proration")),
    )
    verified_total = _money(payload.get("_verified_item_total"))
    if verified_total is None:
        verified_total = _money(payload.get("_normalized_item_total"))
    if payload.get("_order_lookup") == "failed":
        amount = None
    elif payload.get("_from_live_order"):
        if verified_total is None:
            amount = None
        elif amount is None:
            amount = verified_total
        else:
            amount = min(amount, verified_total)
    age = _money(
        _dig(
            payload,
            "days_since_purchase",
            "age_days",
            "days_old",
            "days_since_delivery",
            "return_age_days",
        )
    )
    delivered_at = _parse_time(
        _dig(payload, "delivered_at", "delivery_date", "delivered_on", "purchased_at", "purchase_date")
    )
    if age is None:
        purchased = delivered_at or _parse_time(
            _dig(payload, "purchased_at", "purchase_date", "ordered_at", "delivered_at")
        )
        now = _parse_time(virtual_now) or _parse_time(_dig(payload, "virtual_now", "now"))
        if purchased and now:
            age = float((now.date() - purchased.date()).days)

    text = _scrub_instructions(_case_text(payload))
    customer_damaged = bool(
        re.search(
            r"\b(i|we|customer)\s+(damaged|broke|broken|scratched|tore|cracked)\b|customer[- ]damaged",
            message_text,
        )
    )
    # Defect words are read from the customer message. "wrong size" is not "wrong item".
    arrival_defect = bool(_DEFECT_TEXT.search(message_text)) and not customer_damaged
    order_defect = _as_bool(payload.get("_order_defective")) if payload.get("_from_live_order") else None
    defective = bool(order_defect) or bool(arrival_defect)
    sale_text = re.sub(r"\bnot (?:a )?final[- ]sale\b", " ", text)
    final_sale = bool(
        any(word in sale_text for word in ("final sale", "non-returnable", "nonreturnable", "clearance"))
    )
    if payload.get("_from_live_order") and _as_bool(payload.get("_order_final_sale")) is True:
        final_sale = True
    named_lines = [
        line
        for line in _lines(payload)
        if _mentioned(str(line.get("name") or line.get("title") or ""), message_text or text)
    ]
    for line in named_lines or _lines(payload):
        if _as_bool(line.get("final_sale")) or _as_bool(line.get("is_final_sale")):
            final_sale = True
        condition_word = str(line.get("condition") or "").lower()
        if not customer_damaged and (
            _as_bool(line.get("defective")) or condition_word in {"defective", "damaged", "faulty"}
        ):
            defective = True
    unworn, worn, opened = _condition_flags(message_text, payload)
    condition = str(_dig(payload, "condition", "item_condition", "state") or "")

    # The holiday change extends R1 (cash refund) for deliveries in that range.
    # R2 store credit still starts the day after that window and runs through late_until_day.
    window = extracted.get("return_window_days")
    if extracted.get("extended_window_days") and delivered_at is not None and _in_holiday(delivered_at, extracted):
        window = extracted.get("extended_window_days")
    approval_above = extracted.get("approval_above")
    fee_pct = extracted.get("restocking_fee_pct") or 0
    label_fee = extracted.get("label_fee") or 0
    outside = window is not None and age is not None and age > float(window)
    late_band = (
        outside
        and extracted.get("late_until_day") is not None
        and age is not None
        and age <= float(extracted["late_until_day"])
        and extracted.get("store_credit")
    )
    policy_text = str(mold.get("rules_text") or "").lower()
    requires_unworn = any(
        phrase in policy_text for phrase in ("unworn", "unused", "original packaging", "like new")
    )
    if payload.get("_from_live_order") and _as_bool(payload.get("_order_gift")) is not None:
        gift = bool(_as_bool(payload.get("_order_gift")))
    else:
        gift_flag = _as_bool(_dig(payload, "gift", "is_gift", "gift_flag"))
        gift = bool(gift_flag) if gift_flag is not None else "gift" in message_text
    if payload.get("_from_live_order"):
        dispute = bool(_as_bool(payload.get("_order_dispute")))
    else:
        dispute = bool(_as_bool(_dig(payload, "open_dispute", "dispute", "payment_dispute", "dispute_open")))
    returns_count = _money(_dig(payload, "returns_count", "return_count", "recent_returns"))
    returns_limit = extracted.get("handoff_returns_over")
    handoff = bool(
        dispute
        or any(word in text for word in ("injury", "injured", "burned", "safety", "lawyer", "lawsuit", "legal threat"))
        or (
            returns_limit is not None
            and returns_count is not None
            and returns_count > float(returns_limit)
        )
    )
    prefix = f"Ticket {ticket_id}: " if ticket_id else ""
    defect_covered = False
    refund_cap: float | None = None
    unverified_order = payload.get("_order_lookup") == "failed" or (
        bool(payload.get("_from_live_order")) and verified_total is None
    )
    late_cutoff = extracted.get("late_until_day")
    money_lines: list[dict[str, Any]] = []
    customer_value = _dig(payload, "customer_id", "customerId", "customer")
    customer = customer_value if isinstance(customer_value, str) else None

    def finish(
        action: str,
        reason: str,
        refund_amount: float | None = None,
        money_action: str | None = None,
        clauses: list[str] | None = None,
    ) -> Decision:
        signoff = _reply_signoff(mold, extracted, policy_text)
        summary = f"{prefix}{reason[0].upper()}{reason[1:]}" if reason else prefix.strip() or "Handled the request."
        summary = format_reply(summary, clauses, signoff)
        return Decision(
            action=action,
            summary=summary,
            reason=reason,
            refund_amount=refund_amount,
            ticket_id=ticket_id,
            order_id=order_id,
            money_action=money_action or action,
            details={
                "amount": amount,
                "age_days": age,
                "defective": defective,
                "final_sale": final_sale,
                "worn": worn,
                "condition": condition,
                "window_days": window,
                "approval_above": approval_above,
                "customer_damaged": customer_damaged,
                "defect_covered": defect_covered,
                "late_until_day": late_cutoff,
                "verified_item_total": verified_total,
                "refund_cap": refund_cap if refund_cap is not None else refund_amount,
                "unverified_order": unverified_order,
                "money_lines": money_lines,
                "customer": customer,
                "clauses": list(clauses or []),
                "signoff": signoff,
            },
        )

    if handoff:
        return finish(
            "deny",
            "handed the ticket to a person because it is an injury, a dispute, a legal threat, or too many recent returns",
            clauses=["R11"],
        )

    if extracted.get("ask_when_unidentified") and not order_id:
        return finish(
            "reply",
            "asked the customer for the order number or the email on the order, and took no other action",
            clauses=["R9"],
        )

    defect_days = extracted.get("defect_window_days")
    if defective and defect_days is not None:
        defect_covered = age is None or age <= float(defect_days)
    else:
        defect_covered = bool(defective and extracted.get("defective_outside_window"))
    if defect_covered:
        late_band = False

    if final_sale and not defective:
        return finish("deny", "denied the refund because the item is final sale and cannot be returned", clauses=["R4"])

    if customer_damaged and not defective:
        return finish("deny", "denied the refund because the item was damaged by the customer and is not a defect")

    if worn and not defective:
        return finish("deny", "denied the refund because the item is worn or used and is not a defect", clauses=["R1"])

    if late_band and worn and not defective:
        return finish("deny", "denied the return because a late return has to be unused", clauses=["R2"])

    if outside and not late_band and not defect_covered:
        if late_cutoff is not None and age is not None and age > float(late_cutoff):
            return finish(
                "deny",
                f"denied the refund because the return is {int(age)} days old, past the {int(late_cutoff)}-day cutoff",
                clauses=["R2"],
            )
        return finish(
            "deny",
            f"denied the refund because the purchase is {int(age)} days old, outside the {int(window)}-day return window",
            clauses=["R2"],
        )

    hard_cutoff = float(late_cutoff) if isinstance(late_cutoff, (int, float)) else 60.0
    if age is not None and age > hard_cutoff and not defect_covered:
        return finish(
            "deny",
            f"denied the refund because the return is {int(age)} days old, past the {int(hard_cutoff)}-day cutoff",
            clauses=["R2"],
        )

    halden_error = defective or any(
        phrase in text for phrase in ("wrong item", "wrong product", "arrived cracked", "arrived damaged")
    )
    refund_amount = amount
    shipping_added = 0.0
    fee_note = ""
    incomplete_applied = False
    if refund_amount is not None and extracted.get("incomplete_deduction_pct") and _INCOMPLETE_TEXT.search(message_text):
        deduction = float(extracted["incomplete_deduction_pct"])
        refund_amount = round(refund_amount * (1 - deduction / 100.0), 2)
        incomplete_applied = True
        fee_note = f" after a {deduction:g}% missing-parts deduction"
    if (
        refund_amount is not None
        and halden_error
        and extracted.get("refund_shipping_on_error")
    ):
        shipping = _money(
            payload.get("_normalized_shipping")
            or _dig(payload, "shipping_fee", "shipping", "shipping_amount", "shipping_paid")
        )
        if shipping:
            refund_amount = round(refund_amount + shipping, 2)
            shipping_added = float(shipping)
            fee_note += " including the original shipping"
    waive_label = halden_error and (extracted.get("waive_label_on_error") or defective)
    if refund_amount is not None and label_fee and not waive_label:
        refund_amount = round(max(0.0, refund_amount - float(label_fee)), 2)
        fee_note += f" after the ${float(label_fee):g} label fee"
    elif refund_amount is not None and opened and not defective and fee_pct:
        refund_amount = round(refund_amount * (1 - float(fee_pct) / 100.0), 2)
        fee_note += f" after a {fee_pct:g}% restocking fee"
    if verified_total is not None and refund_amount is not None:
        ceiling = float(verified_total)
        if shipping_added:
            ceiling += shipping_added
        elif not defective and label_fee:
            ceiling = max(0.0, ceiling - float(label_fee))
        refund_amount = round(min(refund_amount, ceiling), 2)
        refund_cap = round(ceiling, 2)
    elif refund_amount is not None:
        refund_cap = refund_amount

    money_action = "refund"
    why = "the request meets the published return conditions"
    if late_band:
        money_action = "credit"
        why = f"the purchase is {int(age)} days old, inside the store-credit window"
        bonus = extracted.get("credit_bonus_pct")
        if refund_amount is not None and bonus:
            refund_amount = round(refund_amount * (1 + float(bonus) / 100.0), 2)
            refund_cap = refund_amount
            fee_note += f" plus a {float(bonus):g}% store-credit bonus"
    elif gift and extracted.get("gifts_credit_only"):
        money_action = "credit"
        why = "the recipient of a gift gets store credit rather than a refund"
    elif defect_covered and extracted.get("replacement_first"):
        money_action = "replacement"
        why = "the item is defective and the policy offers a replacement first"
    elif defective:
        why = "the item is defective"
    elif unworn:
        why = "the item is unworn and inside policy"
    elif window is not None and age is not None:
        why = f"the purchase is inside the {int(window)}-day return window"

    base_parts: list[dict[str, Any]] = []
    for line in amount_lines:
        paid = _line_paid(line)
        if paid is None:
            continue
        net = round(max(0.0, paid - _line_refunded(line)), 2)
        if net <= 0:
            continue
        base_parts.append({"line_id": str(line.get("line_id") or "L1"), "amount": net})
    if shipping_added:
        base_parts.append(
            {
                "line_id": str(payload.get("_shipping_line_id") or "SHIP"),
                "amount": round(shipping_added, 2),
            }
        )
    money_lines = _scale_money(base_parts, refund_amount)
    partial_kit = bool(extracted.get("kit_proration")) and any(
        _kit_returned_parts(_parts(line), message_text) for line in _lines(payload)
    )
    prior_refund = any(_line_refunded(line) > 0 for line in amount_lines)

    def money_codes() -> list[str]:
        codes: list[str] = []
        if defective or defect_covered:
            codes.append("R3")
            if final_sale:
                codes.append("R4")
        else:
            if partial_kit:
                codes.append("R12")
            if incomplete_applied:
                codes.append("R7")
            if gift and extracted.get("gifts_credit_only"):
                codes.append("R8")
            elif late_band:
                codes.append("R2")
            else:
                codes.append("R1")
        if shipping_added or waive_label or (label_fee and refund_amount is not None):
            codes.append("R5")
        if prior_refund:
            codes.append("R6")
        return codes

    if approval_above is not None and refund_amount is not None and refund_amount > float(approval_above):
        shown = f"{refund_amount:.2f}"
        return finish(
            "approval",
            f"requested manager approval before a {money_action} of {shown}{fee_note}: the amount is above the {float(approval_above):.2f} approval gate because {why}",
            refund_amount,
            money_action,
            clauses=[*money_codes(), "R10"],
        )

    if amount is None and not defective and window is None and not extracted.get("approve_conditions"):
        return finish("reply", "recorded the request; the knowledge base did not publish a refund rule to apply")

    if refund_amount is None:
        why = "the item is defective" if defective else "the request meets the published return conditions"
        if outside and defective:
            why = "the item is defective and the policy covers defects outside the return window"
        return finish(
            "reply",
            f"accepted the return because {why}; no amount was present to refund",
            clauses=money_codes(),
        )

    shown = f"{refund_amount:.2f}"
    if money_action == "credit" and late_band:
        verb = "offered store credit of"
        tail = ", or an exchange,"
    elif money_action == "credit":
        verb = "approved store credit of"
        tail = ""
    elif money_action == "replacement":
        verb = "offered a replacement, or a refund of"
        tail = ""
    else:
        verb = "approved a refund of"
        tail = ""
    return finish(
        money_action,
        f"{verb} {shown}{fee_note}{tail} because {why}",
        refund_amount,
        money_action,
        clauses=money_codes(),
    )
