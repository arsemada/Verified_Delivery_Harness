"""Environment and on-disk locations. Secrets come only from the environment."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
load_dotenv()

DATA_DIR = Path(os.environ.get("HARNESS_DATA_DIR", str(ROOT)))
DB_PATH = DATA_DIR / "harness.db"
WORKSPACES = DATA_DIR / "workspaces"
DELIVERIES_DIR = DATA_DIR / "deliveries"
LEDGER_PATH = DATA_DIR / "ledger" / "ledger.jsonl"


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def require_env(name: str) -> str:
    value = env(name)
    if not value:
        raise RuntimeError(f"Missing environment variable {name}")
    return value


def model_name() -> str:
    """OPENAI_MODEL when set. OpenRouter defaults to the namespaced mini model."""
    chosen = env("OPENAI_MODEL")
    if chosen:
        return chosen
    if "openrouter.ai" in env("OPENAI_BASE_URL"):
        return "openai/gpt-4o-mini"
    return "gpt-4o-mini"


def openai_client():
    """OpenAI SDK client. OpenRouter keys start with sk-or-v1- and still count."""
    key = env("OPENAI_API_KEY")
    if not key.startswith("sk-"):
        return None
    from openai import OpenAI

    kwargs: dict[str, object] = {"api_key": key, "timeout": 30.0}
    base_url = env("OPENAI_BASE_URL")
    if base_url:
        kwargs["base_url"] = base_url
    return OpenAI(**kwargs)


# openai/gpt-4o-mini list price. OpenRouter calls are estimated with the same rates.
_INPUT_USD_PER_TOKEN = 0.15 / 1_000_000
_OUTPUT_USD_PER_TOKEN = 0.60 / 1_000_000


def estimate_cost_usd(prompt_tokens: int, completion_tokens: int) -> float:
    return round(
        prompt_tokens * _INPUT_USD_PER_TOKEN + completion_tokens * _OUTPUT_USD_PER_TOKEN,
        8,
    )


def record_model_stage(
    *,
    product_id: str,
    run_id: str,
    version: str,
    stage: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    duration_ms: float,
    outcome: str,
) -> None:
    """One ledger stage row for a model call. Older rows stay readable."""
    import json
    from datetime import datetime, timezone

    row = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "product_id": product_id,
        "run_id": run_id,
        "version": version,
        "stage": stage,
        "harness": "hybrid-deterministic-builder",
        "model": model,
        "tokens": int(prompt_tokens) + int(completion_tokens),
        "prompt_tokens": int(prompt_tokens),
        "completion_tokens": int(completion_tokens),
        "cost_usd": estimate_cost_usd(prompt_tokens, completion_tokens),
        "duration_ms": round(duration_ms, 3),
        "outcome": outcome,
        "commit_sha": None,
    }
    LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
