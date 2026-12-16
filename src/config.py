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
