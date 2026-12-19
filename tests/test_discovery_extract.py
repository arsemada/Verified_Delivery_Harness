"""Policy and persona text is unwrapped, and stated approval amounts replace the default."""

from __future__ import annotations

from src.discovery_and_policy import unwrap_tool_text
from src.mold import build_mold, extract_thresholds


_AOIFE = "Refunds of €300.00 or more need my approval in #accounts before money moves."
_TOMAS = (
    "Office customers (customer ids starting office-) are mine: any refund or change "
    "on an office order needs my approval in #office-orders first."
)
_POLICY = (
    "You can skip, pause or change your box up to 48 hours before your delivery day. "
    "Missing or damaged items are refunded to your card; contact us within 7 days. "
    "Tell us your allergens in your account; we never pack a meal containing one of them."
)


def test_unwrap_ask_person_and_policy_read_wrappers() -> None:
    ask = {
        "data": {"persona_id": "aoife", "reply": _AOIFE},
        "error": None,
        "grade": None,
        "ok": True,
    }
    page = {
        "data": {"page_id": "changes", "text": _POLICY},
        "error": None,
        "ok": True,
    }
    assert unwrap_tool_text(ask) == _AOIFE
    assert unwrap_tool_text(page) == _POLICY
    assert unwrap_tool_text(__import__("json").dumps(ask)) == _AOIFE


def test_stated_approval_and_policy_rules_replace_defaults() -> None:
    corpus = "\n".join((_AOIFE, _TOMAS, _POLICY))
    extracted = extract_thresholds(corpus)
    assert extracted["approval_above"] == 300.0
    assert extracted["approval_channel"] == "accounts"
    assert extracted["office_approval_channel"] == "office-orders"
    assert extracted["office_customer_prefix"] == "office-"
    assert extracted["change_cutoff_hours"] == 48
    assert extracted["window_days"] == 7

    mold = build_mold(
        product_id="prod-larkspur",
        client_name="Larkspur Pantry",
        run_id="run-extract",
        version="1.0.0",
        summary="Box desk",
        request_text="Handle skips and refunds.",
        personas=[],
        tools=[],
        read_tools=[],
        write_tools=[],
        policy_pages=[("changes", _POLICY)],
        persona_rules=[
            {"id": "persona-aoife-limits", "persona_id": "aoife", "topic": "limits", "statement": _AOIFE},
            {"id": "persona-tomas-office", "persona_id": "tomas", "topic": "office", "statement": _TOMAS},
        ],
        corpus=corpus,
    )
    assert mold["extracted"]["approval_above"] == 300.0
    assert mold["extracted"]["approval_channel"] == "accounts"
    statements = " ".join(rule["statement"] for rule in mold["rules"])
    assert "48 hours" in statements
    assert "within 7 days" in statements
    assert "allergens" in statements
    assert '"replayed"' not in statements
    assert not any(
        rule["source"] == "default" and "250.00" in rule["statement"] for rule in mold["rules"]
    )
