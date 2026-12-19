"""Policy and persona text is unwrapped, and stated approval amounts replace the default."""

from __future__ import annotations

from src.discovery_and_policy import _persona_rules, _split_tools, unwrap_tool_text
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
_DECLAN = (
    "Each delivery day has a packing cutoff in Irish time: Tuesday boxes close Sunday 18:00, "
    "Thursday boxes Tuesday 18:00, Saturday boxes Thursday 18:00. A change after the cutoff "
    "applies to the following week. The 'Changing your box' page saying 48 hours is out of date."
)
_AOIFE_MEALS = (
    "Missing items are refunded to the card at the meal's price. Spoiled items get store credit "
    "for the meal, and only with a photo; without a photo ask for one and move no money."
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
    dirty = {
        "data": {
            "page_id": "changes",
            "text": 'Missing or damaged items are refunded to your card; contact us within 7 days.",',
        }
    }
    assert unwrap_tool_text(dirty) == "Missing or damaged items are refunded to your card; contact us within 7 days."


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


def test_declan_cutoffs_override_stale_hours_and_office_channel_stays_separate() -> None:
    extracted = extract_thresholds("\n".join((_DECLAN, _TOMAS, _POLICY, _AOIFE_MEALS)))
    assert extracted["packing_cutoffs"]["timezone"] == "Europe/Dublin"
    assert extracted["packing_cutoffs"]["after_cutoff"] == "following_week"
    assert extracted["packing_cutoffs"]["cutoffs"] == {
        "tuesday": "sunday 18:00",
        "thursday": "tuesday 18:00",
        "saturday": "thursday 18:00",
    }
    assert "change_cutoff_hours" not in extracted
    assert extracted["office_approval_channel"] == "office-orders"
    assert extracted.get("approval_channel") != "office-orders"


def test_write_tools_include_subscription_and_packing_report() -> None:
    names = [
        "helpdesk_get_ticket",
        "helpdesk_search",
        "kitchen_file_packing_report",
        "kitchen_get_cutoffs",
        "subscription_skip",
        "subscription_pause",
        "subscription_cancel",
        "subscription_swap",
        "helpdesk_set_status",
        "helpdesk_merge",
        "teamchat_post",
        "orders_get",
    ]
    read_tools, write_tools = _split_tools(names)
    for name in (
        "subscription_skip",
        "subscription_pause",
        "subscription_cancel",
        "subscription_swap",
        "helpdesk_set_status",
        "helpdesk_merge",
        "teamchat_post",
        "kitchen_file_packing_report",
    ):
        assert name in write_tools
    assert "kitchen_file_packing_report" not in read_tools
    assert "kitchen_get_cutoffs" in read_tools


def test_persona_rules_drop_repeated_statements() -> None:
    rules = _persona_rules(
        [
            ("declan", f"cutoffs\n{_DECLAN}"),
            ("declan", f"box\n{_DECLAN}"),
            ("aoife", f"limits\n{_AOIFE_MEALS}"),
            ("aoife", f"missing\n{_AOIFE_MEALS}"),
        ]
    )
    statements = [rule["statement"] for rule in rules]
    assert statements.count(_DECLAN) == 1
    assert statements.count(_AOIFE_MEALS) == 1
