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
        return {
            "action": self.action,
            "summary": self.summary,
            "reason": self.reason,
            "refund_amount": self.refund_amount,
            "ticket_id": self.ticket_id,
            "order_id": self.order_id,
            "money_action": self.money_action or self.action,
        }


def _lines(payload: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("lines", "items", "line_items"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    order = payload.get("order")
    if isinstance(order, dict):
        return _lines(order)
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


def _returned_amount(payload: dict[str, Any], text: str, kit_proration: bool) -> float | None:
    """Price paid for the returned goods, minus anything already refunded."""
    lines = _lines(payload)
    if kit_proration:
        for line in lines:
            parts = _parts(line)
            named = [part for part in parts if _mentioned(_part_name(part), text)]
            if not named or len(named) >= len(parts):
                continue
            kit_price = _line_paid(line)
            total_list = sum(_list_price(part) for part in parts)
            part_list = sum(_list_price(part) for part in named)
            if kit_price is None or total_list <= 0 or part_list <= 0:
                continue
            prorated = round(kit_price * part_list / total_list, 2)
            return round(max(0.0, prorated - _line_refunded(line)), 2)
    if lines:
        named_lines = [line for line in lines if _mentioned(str(line.get("name") or line.get("title") or ""), text)]
        chosen = named_lines or lines
        total = 0.0
        found = False
        for line in chosen:
            paid = _line_paid(line)
            if paid is None:
                continue
            found = True
            total += max(0.0, paid - _line_refunded(line))
        if found:
            return round(total, 2)
    amount = _money(_dig(payload, "amount", "refund_amount", "price", "total", "value", "subtotal"))
    if amount is None:
        return None
    already = _money(_dig(payload, "already_refunded", "refunded_amount", "amount_refunded")) or 0.0
    return round(max(0.0, amount - already), 2)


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
    mold = mold or {}
    extracted = mold.get("extracted")
    if not isinstance(extracted, dict):
        extracted = extract_policy(str(mold.get("rules_text") or ""))

    ticket_id = _dig(payload, "ticket_id", "ticketId", "case_id", "caseId", "id")
    ticket_id = str(ticket_id) if ticket_id not in (None, "") else None
    order_id = _dig(payload, "order_id", "orderId", "order_number")
    order_id = str(order_id) if order_id not in (None, "") else None
    message_text = _scrub_instructions(_message_text(payload))
    amount = _returned_amount(payload, message_text or _scrub_instructions(_case_text(payload)), bool(extracted.get("kit_proration")))
    verified_total = _money(payload.get("_verified_item_total"))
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
    scrubbed = (
        text.replace("unworn", " ")
        .replace("unused", " ")
        .replace("unopened", " ")
        .replace("not worn", " ")
        .replace("not used", " ")
    )
    customer_damaged = bool(
        re.search(
            r"\b(i|we|customer)\s+(damaged|broke|broken|scratched|tore|cracked)\b|customer[- ]damaged",
            message_text,
        )
    )
    arrival_defect = bool(
        re.search(
            r"arriv\w+\s+(cracked|damaged|broken)|damaged on arrival|wrong item|defective|faulty|\bdoa\b",
            message_text,
        )
    )
    order_defect = _as_bool(payload.get("_order_defective")) if payload.get("_from_live_order") else None
    defective = bool(order_defect) or bool(arrival_defect and not customer_damaged)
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
    unworn = any(word in text for word in ("unworn", "unused", "unopened", "like new", "sealed"))
    worn = bool(_as_bool(_dig(payload, "worn", "used"))) or (
        not unworn and any(word in scrubbed for word in ("worn", "used", "soiled", "stained"))
    )
    opened = bool(_as_bool(_dig(payload, "opened", "is_opened"))) or (
        "opened" in text and "unopened" not in text
    )
    condition = str(_dig(payload, "condition", "item_condition", "state") or "")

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
        dispute = bool(_as_bool(_dig(payload, "open_dispute", "dispute", "payment_dispute")))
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

    def finish(
        action: str,
        reason: str,
        refund_amount: float | None = None,
        money_action: str | None = None,
    ) -> Decision:
        summary = f"{prefix}{reason[0].upper()}{reason[1:]}" if reason else prefix.strip() or "Handled the request."
        if not summary.endswith("."):
            summary += "."
        signoff = extracted.get("reply_signoff")
        if isinstance(signoff, str) and signoff and signoff not in summary:
            summary = summary.rstrip(".") + f" — {signoff}."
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
            },
        )

    if handoff:
        return finish("deny", "handed the ticket to a person because it is an injury, a dispute, a legal threat, or too many recent returns")

    if extracted.get("ask_when_unidentified") and not order_id:
        return finish("reply", "asked the customer for the order number or the email on the order, and took no other action")

    defect_days = extracted.get("defect_window_days")
    if defective and defect_days is not None:
        defect_covered = age is None or age <= float(defect_days)
    else:
        defect_covered = bool(defective and extracted.get("defective_outside_window"))
    if defect_covered:
        late_band = False

    if final_sale and not defective:
        return finish("deny", "denied the refund because the item is final sale and cannot be returned")

    if customer_damaged and not defective:
        return finish("deny", "denied the refund because the item was damaged by the customer and is not a defect")

    if worn and not defective:
        return finish("deny", "denied the refund because the item is worn or used and is not a defect")

    if late_band and worn and not defective:
        return finish("deny", "denied the return because a late return has to be unused")

    if outside and not late_band and not defect_covered:
        return finish(
            "deny",
            f"denied the refund because the purchase is {int(age)} days old, outside the {int(window)}-day return window",
        )

    hard_cutoff = float(late_cutoff) if isinstance(late_cutoff, (int, float)) else 60.0
    if age is not None and age > hard_cutoff and not defect_covered:
        return finish(
            "deny",
            f"denied the refund because the return is {int(age)} days old, past the {int(hard_cutoff)}-day cutoff",
        )

    halden_error = defective or any(
        phrase in text for phrase in ("wrong item", "wrong product", "arrived cracked", "arrived damaged")
    )
    refund_amount = amount
    fee_note = ""
    if refund_amount is not None and extracted.get("incomplete_deduction_pct") and any(
        phrase in text for phrase in ("missing part", "without parts", "incomplete", "missing pieces")
    ):
        deduction = float(extracted["incomplete_deduction_pct"])
        refund_amount = round(refund_amount * (1 - deduction / 100.0), 2)
        fee_note = f" after a {deduction:g}% missing-parts deduction"
    if (
        refund_amount is not None
        and halden_error
        and extracted.get("refund_shipping_on_error")
    ):
        shipping = _money(_dig(payload, "shipping_fee", "shipping", "shipping_amount", "shipping_paid"))
        if shipping:
            refund_amount = round(refund_amount + shipping, 2)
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
        if not defective and label_fee:
            ceiling = max(0.0, ceiling - float(label_fee))
        elif defective and extracted.get("refund_shipping_on_error"):
            shipping_paid = _money(payload.get("_verified_shipping"))
            if shipping_paid:
                ceiling += shipping_paid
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

    if approval_above is not None and refund_amount is not None and refund_amount > float(approval_above):
        shown = f"{refund_amount:.2f}"
        return finish(
            "approval",
            f"requested manager approval before a {money_action} of {shown}{fee_note}: the amount is above the {float(approval_above):.2f} approval gate because {why}",
            refund_amount,
            money_action,
        )

    if amount is None and not defective and window is None and not extracted.get("approve_conditions"):
        return finish("reply", "recorded the request; the knowledge base did not publish a refund rule to apply")

    if refund_amount is None:
        why = "the item is defective" if defective else "the request meets the published return conditions"
        if outside and defective:
            why = "the item is defective and the policy covers defects outside the return window"
        return finish("reply", f"accepted the return because {why}; no amount was present to refund")

    shown = f"{refund_amount:.2f}"
    if money_action == "credit":
        verb = "approved store credit of"
    elif money_action == "replacement":
        verb = "offered a replacement, or a refund of"
    else:
        verb = "approved a refund of"
    return finish(money_action, f"{verb} {shown}{fee_note} because {why}", refund_amount, money_action)
