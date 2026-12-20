"""SQLite state, idempotency, and audit store."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.config import DB_PATH


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else DB_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._create_tables()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _create_tables(self) -> None:
        self._migrate_order_key()
        self._migrate_delivery_key()
        self._migrate_approval_key()
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS inbox_replies (
                message_id TEXT PRIMARY KEY,
                output_json TEXT,
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS orders (
                run_id TEXT NOT NULL,
                order_id TEXT NOT NULL,
                kind TEXT,
                product_id TEXT,
                client_name TEXT,
                request_text TEXT,
                world_json TEXT,
                virtual_now TEXT,
                state TEXT,
                stage TEXT,
                note TEXT,
                release_version TEXT,
                repo_url TEXT,
                commit_sha TEXT,
                mold_json TEXT,
                response_json TEXT,
                created_at TEXT,
                updated_at TEXT,
                PRIMARY KEY (run_id, order_id)
            );
            CREATE TABLE IF NOT EXISTS deliveries (
                run_id TEXT NOT NULL,
                request_id TEXT NOT NULL,
                product_id TEXT,
                kind TEXT,
                virtual_now TEXT,
                payload_json TEXT,
                status TEXT,
                served_by_version TEXT,
                summary TEXT,
                response_json TEXT,
                latency_ms REAL,
                created_at TEXT,
                PRIMARY KEY (run_id, request_id)
            );
            CREATE TABLE IF NOT EXISTS webhooks_seen (
                webhook_id TEXT PRIMARY KEY,
                event_type TEXT,
                processed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS pending_approvals (
                run_id TEXT NOT NULL,
                approval_id TEXT NOT NULL,
                ticket_id TEXT,
                order_id TEXT,
                action_json TEXT,
                status TEXT,
                created_at TEXT,
                PRIMARY KEY (run_id, approval_id)
            );
            CREATE INDEX IF NOT EXISTS idx_orders_product
                ON orders(product_id, updated_at);
            CREATE INDEX IF NOT EXISTS idx_orders_order_id
                ON orders(order_id, updated_at);
            """
        )
        self._conn.commit()

    def _migrate_order_key(self) -> None:
        """Move orders from PRIMARY KEY(order_id) to PRIMARY KEY(run_id, order_id)."""
        exists = self._conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'orders'"
        ).fetchone()
        if not exists:
            return
        columns = self._conn.execute("PRAGMA table_info(orders)").fetchall()
        primary = [row["name"] for row in sorted(columns, key=lambda item: item["pk"]) if row["pk"]]
        if primary == ["run_id", "order_id"]:
            return
        self._conn.executescript(
            """
            DROP TABLE IF EXISTS orders_v2;
            CREATE TABLE orders_v2 (
                run_id TEXT NOT NULL,
                order_id TEXT NOT NULL,
                kind TEXT,
                product_id TEXT,
                client_name TEXT,
                request_text TEXT,
                world_json TEXT,
                virtual_now TEXT,
                state TEXT,
                stage TEXT,
                note TEXT,
                release_version TEXT,
                repo_url TEXT,
                commit_sha TEXT,
                mold_json TEXT,
                response_json TEXT,
                created_at TEXT,
                updated_at TEXT,
                PRIMARY KEY (run_id, order_id)
            );
            INSERT INTO orders_v2 (
                run_id, order_id, kind, product_id, client_name, request_text,
                world_json, virtual_now, state, stage, note, release_version,
                repo_url, commit_sha, mold_json, response_json, created_at, updated_at
            )
            SELECT
                COALESCE(NULLIF(run_id, ''), order_id),
                order_id, kind, product_id, client_name, request_text,
                world_json, virtual_now, state, stage, note, release_version,
                repo_url, commit_sha, mold_json, response_json, created_at, updated_at
            FROM orders;
            DROP TABLE orders;
            ALTER TABLE orders_v2 RENAME TO orders;
            CREATE INDEX IF NOT EXISTS idx_orders_product
                ON orders(product_id, updated_at);
            CREATE INDEX IF NOT EXISTS idx_orders_order_id
                ON orders(order_id, updated_at);
            """
        )
        self._conn.commit()

    def _migrate_delivery_key(self) -> None:
        """Move deliveries from PRIMARY KEY(request_id) to PRIMARY KEY(run_id, request_id)."""
        exists = self._conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'deliveries'"
        ).fetchone()
        if not exists:
            return
        columns = self._conn.execute("PRAGMA table_info(deliveries)").fetchall()
        primary = [row["name"] for row in sorted(columns, key=lambda item: item["pk"]) if row["pk"]]
        if primary == ["run_id", "request_id"]:
            return
        self._conn.executescript(
            """
            DROP TABLE IF EXISTS deliveries_v2;
            CREATE TABLE deliveries_v2 (
                run_id TEXT NOT NULL,
                request_id TEXT NOT NULL,
                product_id TEXT,
                kind TEXT,
                virtual_now TEXT,
                payload_json TEXT,
                status TEXT,
                served_by_version TEXT,
                summary TEXT,
                response_json TEXT,
                latency_ms REAL,
                created_at TEXT,
                PRIMARY KEY (run_id, request_id)
            );
            INSERT INTO deliveries_v2 (
                run_id, request_id, product_id, kind, virtual_now, payload_json,
                status, served_by_version, summary, response_json, latency_ms, created_at
            )
            SELECT
                COALESCE(NULLIF(run_id, ''), ''),
                request_id, product_id, kind, virtual_now, payload_json,
                status, served_by_version, summary, response_json, latency_ms, created_at
            FROM deliveries;
            DROP TABLE deliveries;
            ALTER TABLE deliveries_v2 RENAME TO deliveries;
            """
        )
        self._conn.commit()

    def _migrate_approval_key(self) -> None:
        """Move pending_approvals from PRIMARY KEY(approval_id) to PRIMARY KEY(run_id, approval_id)."""
        exists = self._conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'pending_approvals'"
        ).fetchone()
        if not exists:
            return
        columns = self._conn.execute("PRAGMA table_info(pending_approvals)").fetchall()
        primary = [row["name"] for row in sorted(columns, key=lambda item: item["pk"]) if row["pk"]]
        if primary == ["run_id", "approval_id"]:
            return
        self._conn.executescript(
            """
            DROP TABLE IF EXISTS pending_approvals_v2;
            CREATE TABLE pending_approvals_v2 (
                run_id TEXT NOT NULL,
                approval_id TEXT NOT NULL,
                ticket_id TEXT,
                order_id TEXT,
                action_json TEXT,
                status TEXT,
                created_at TEXT,
                PRIMARY KEY (run_id, approval_id)
            );
            INSERT INTO pending_approvals_v2 (
                run_id, approval_id, ticket_id, order_id, action_json, status, created_at
            )
            SELECT
                COALESCE(NULLIF(run_id, ''), ''),
                approval_id, ticket_id, order_id, action_json, status, created_at
            FROM pending_approvals;
            DROP TABLE pending_approvals;
            ALTER TABLE pending_approvals_v2 RENAME TO pending_approvals;
            """
        )
        self._conn.commit()

    def get_reply(self, message_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT output_json FROM inbox_replies WHERE message_id = ?",
                (message_id,),
            ).fetchone()
        if not row or not row["output_json"]:
            return None
        return json.loads(row["output_json"])

    def save_reply(self, message_id: str, output: dict[str, Any]) -> None:
        payload = json.dumps(output, ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO inbox_replies (message_id, output_json, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(message_id) DO UPDATE SET
                    output_json = excluded.output_json
                """,
                (message_id, payload, utc_now()),
            )
            self._conn.commit()

    def get_order(self, order_id: str, run_id: str | None = None) -> dict[str, Any] | None:
        if run_id:
            sql = "SELECT * FROM orders WHERE order_id = ? AND run_id = ?"
            params: tuple[Any, ...] = (order_id, run_id)
        else:
            sql = "SELECT * FROM orders WHERE order_id = ? ORDER BY updated_at DESC LIMIT 1"
            params = (order_id,)
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def latest_order(
        self, product_id: str, live_only: bool = False
    ) -> dict[str, Any] | None:
        sql = "SELECT * FROM orders WHERE product_id = ?"
        params: list[Any] = [product_id]
        if live_only:
            sql += " AND state = 'live'"
        sql += " ORDER BY updated_at DESC LIMIT 1"
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def insert_order(self, row: dict[str, Any]) -> bool:
        """Insert an order. Return False when (run_id, order_id) already exists."""
        now = utc_now()
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO orders (
                        order_id, run_id, kind, product_id, client_name, request_text,
                        world_json, virtual_now, state, stage, note, release_version,
                        repo_url, commit_sha, mold_json, response_json, created_at, updated_at
                    ) VALUES (
                        :order_id, :run_id, :kind, :product_id, :client_name, :request_text,
                        :world_json, :virtual_now, :state, :stage, :note, :release_version,
                        :repo_url, :commit_sha, :mold_json, :response_json, :created_at, :updated_at
                    )
                    """,
                    {
                        "order_id": row["order_id"],
                        "run_id": row.get("run_id"),
                        "kind": row.get("kind"),
                        "product_id": row.get("product_id"),
                        "client_name": row.get("client_name"),
                        "request_text": row.get("request_text"),
                        "world_json": row.get("world_json"),
                        "virtual_now": row.get("virtual_now"),
                        "state": row.get("state"),
                        "stage": row.get("stage"),
                        "note": row.get("note"),
                        "release_version": row.get("release_version"),
                        "repo_url": row.get("repo_url"),
                        "commit_sha": row.get("commit_sha"),
                        "mold_json": row.get("mold_json"),
                        "response_json": row.get("response_json"),
                        "created_at": now,
                        "updated_at": now,
                    },
                )
                self._conn.commit()
                return True
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return False

    def replace_order(self, row: dict[str, Any]) -> None:
        """Overwrite one (run_id, order_id) so a failed build can start again."""
        now = utc_now()
        with self._lock:
            self._conn.execute(
                """
                UPDATE orders SET
                    kind = :kind,
                    product_id = :product_id,
                    client_name = :client_name,
                    request_text = :request_text,
                    world_json = :world_json,
                    virtual_now = :virtual_now,
                    state = :state,
                    stage = :stage,
                    note = :note,
                    release_version = :release_version,
                    repo_url = :repo_url,
                    commit_sha = :commit_sha,
                    mold_json = :mold_json,
                    response_json = :response_json,
                    updated_at = :updated_at
                WHERE order_id = :order_id AND run_id = :run_id
                """,
                {
                    "order_id": row["order_id"],
                    "run_id": row.get("run_id"),
                    "kind": row.get("kind"),
                    "product_id": row.get("product_id"),
                    "client_name": row.get("client_name"),
                    "request_text": row.get("request_text"),
                    "world_json": row.get("world_json"),
                    "virtual_now": row.get("virtual_now"),
                    "state": row.get("state"),
                    "stage": row.get("stage"),
                    "note": row.get("note"),
                    "release_version": row.get("release_version"),
                    "repo_url": row.get("repo_url"),
                    "commit_sha": row.get("commit_sha"),
                    "mold_json": row.get("mold_json"),
                    "response_json": row.get("response_json"),
                    "updated_at": now,
                },
            )
            self._conn.commit()

    def delete_order(self, order_id: str, run_id: str | None = None) -> int:
        with self._lock:
            if run_id:
                cursor = self._conn.execute(
                    "DELETE FROM orders WHERE order_id = ? AND run_id = ?",
                    (order_id, run_id),
                )
            else:
                cursor = self._conn.execute(
                    "DELETE FROM orders WHERE order_id = ?",
                    (order_id,),
                )
            self._conn.commit()
            return cursor.rowcount

    def promote_live(self, product_id: str, run_id: str, order_id: str) -> None:
        """Make one order the live version and retire the previous live row in one commit."""
        now = utc_now()
        with self._lock:
            self._conn.execute(
                """
                UPDATE orders
                SET state = 'superseded', updated_at = ?
                WHERE product_id = ? AND state = 'live'
                  AND NOT (run_id = ? AND order_id = ?)
                """,
                (now, product_id, run_id, order_id),
            )
            self._conn.execute(
                """
                UPDATE orders
                SET state = 'live', stage = 'complete', updated_at = ?
                WHERE run_id = ? AND order_id = ?
                """,
                (now, run_id, order_id),
            )
            self._conn.commit()

    def update_order(self, order_id: str, run_id: str | None = None, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = utc_now()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        values = list(fields.values())
        if run_id:
            sql = f"UPDATE orders SET {assignments} WHERE order_id = ? AND run_id = ?"
            values.extend([order_id, run_id])
        else:
            sql = f"UPDATE orders SET {assignments} WHERE order_id = ?"
            values.append(order_id)
        with self._lock:
            self._conn.execute(sql, values)
            self._conn.commit()

    def get_delivery(self, request_id: str, run_id: str | None = None) -> dict[str, Any] | None:
        """Return the cached delivery for this run. A request_id from another run is ignored."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM deliveries WHERE run_id = ? AND request_id = ?",
                (run_id or "", request_id),
            ).fetchone()
        return dict(row) if row else None

    def insert_delivery(self, row: dict[str, Any]) -> bool:
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO deliveries (
                        request_id, run_id, product_id, kind, virtual_now, payload_json,
                        status, served_by_version, summary, response_json, latency_ms, created_at
                    ) VALUES (
                        :request_id, :run_id, :product_id, :kind, :virtual_now, :payload_json,
                        :status, :served_by_version, :summary, :response_json, :latency_ms, :created_at
                    )
                    """,
                    {
                        "request_id": row["request_id"],
                        "run_id": row.get("run_id") or "",
                        "product_id": row.get("product_id"),
                        "kind": row.get("kind"),
                        "virtual_now": row.get("virtual_now"),
                        "payload_json": row.get("payload_json"),
                        "status": row.get("status"),
                        "served_by_version": row.get("served_by_version"),
                        "summary": row.get("summary"),
                        "response_json": row.get("response_json"),
                        "latency_ms": row.get("latency_ms"),
                        "created_at": utc_now(),
                    },
                )
                self._conn.commit()
                return True
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return False

    def webhook_seen(self, webhook_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT webhook_id FROM webhooks_seen WHERE webhook_id = ?",
                (webhook_id,),
            ).fetchone()
        return row is not None

    def mark_webhook(self, webhook_id: str, event_type: str) -> bool:
        """Return True when this webhook_id is recorded for the first time."""
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO webhooks_seen (webhook_id, event_type, processed_at)
                    VALUES (?, ?, ?)
                    """,
                    (webhook_id, event_type, utc_now()),
                )
                self._conn.commit()
                return True
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return False

    def save_approval(
        self,
        approval_id: str,
        ticket_id: str | None,
        order_id: str | None,
        run_id: str | None,
        action: dict[str, Any],
        status: str = "pending",
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO pending_approvals (
                    run_id, approval_id, ticket_id, order_id, action_json, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, approval_id) DO UPDATE SET
                    status = excluded.status,
                    action_json = excluded.action_json,
                    ticket_id = excluded.ticket_id,
                    order_id = excluded.order_id
                """,
                (
                    run_id or "",
                    approval_id,
                    ticket_id,
                    order_id,
                    json.dumps(action, ensure_ascii=False),
                    status,
                    utc_now(),
                ),
            )
            self._conn.commit()

    def resolve_approval(
        self,
        approval_id: str | None,
        ticket_id: str | None,
        status: str,
        run_id: str | None = None,
    ) -> None:
        with self._lock:
            if approval_id:
                self._conn.execute(
                    """
                    INSERT INTO pending_approvals (
                        run_id, approval_id, ticket_id, order_id, action_json, status, created_at
                    ) VALUES (?, ?, ?, NULL, '{}', ?, ?)
                    ON CONFLICT(run_id, approval_id) DO UPDATE SET
                        status = excluded.status,
                        ticket_id = COALESCE(excluded.ticket_id, pending_approvals.ticket_id)
                    """,
                    (run_id or "", approval_id, ticket_id, status, utc_now()),
                )
            if ticket_id:
                if run_id:
                    self._conn.execute(
                        """
                        UPDATE pending_approvals SET status = ?
                        WHERE ticket_id = ? AND run_id = ? AND status = 'pending'
                        """,
                        (status, ticket_id, run_id),
                    )
                else:
                    self._conn.execute(
                        """
                        UPDATE pending_approvals SET status = ?
                        WHERE ticket_id = ? AND status = 'pending'
                        """,
                        (status, ticket_id),
                    )
            self._conn.commit()

    def get_approval(
        self,
        approval_id: str | None,
        ticket_id: str | None,
        run_id: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            if approval_id and run_id:
                row = self._conn.execute(
                    """
                    SELECT * FROM pending_approvals
                    WHERE run_id = ? AND approval_id = ?
                    """,
                    (run_id, approval_id),
                ).fetchone()
                if row:
                    return dict(row)
            if approval_id:
                row = self._conn.execute(
                    """
                    SELECT * FROM pending_approvals
                    WHERE approval_id = ?
                    ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END, created_at DESC
                    LIMIT 1
                    """,
                    (approval_id,),
                ).fetchone()
                if row:
                    return dict(row)
            if ticket_id and run_id:
                row = self._conn.execute(
                    """
                    SELECT * FROM pending_approvals
                    WHERE ticket_id = ? AND run_id = ?
                    ORDER BY created_at DESC LIMIT 1
                    """,
                    (ticket_id, run_id),
                ).fetchone()
                if row:
                    return dict(row)
            if ticket_id:
                row = self._conn.execute(
                    """
                    SELECT * FROM pending_approvals
                    WHERE ticket_id = ?
                    ORDER BY created_at DESC LIMIT 1
                    """,
                    (ticket_id,),
                ).fetchone()
                if row:
                    return dict(row)
        return None

    def set_approval_status(self, approval_id: str, status: str, run_id: str | None = None) -> None:
        with self._lock:
            if run_id:
                self._conn.execute(
                    """
                    UPDATE pending_approvals SET status = ?
                    WHERE approval_id = ? AND run_id = ?
                    """,
                    (status, approval_id, run_id),
                )
            else:
                self._conn.execute(
                    "UPDATE pending_approvals SET status = ? WHERE approval_id = ?",
                    (status, approval_id),
                )
            self._conn.commit()

    def approval_status(
        self,
        ticket_id: str | None,
        approval_id: str | None,
        run_id: str | None = None,
    ) -> str | None:
        with self._lock:
            if approval_id and run_id:
                row = self._conn.execute(
                    """
                    SELECT status FROM pending_approvals
                    WHERE approval_id = ? AND run_id = ?
                    """,
                    (approval_id, run_id),
                ).fetchone()
                if row:
                    return row["status"]
            if approval_id:
                row = self._conn.execute(
                    """
                    SELECT status FROM pending_approvals
                    WHERE approval_id = ?
                    ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END, created_at DESC
                    LIMIT 1
                    """,
                    (approval_id,),
                ).fetchone()
                if row:
                    return row["status"]
            if ticket_id and run_id:
                row = self._conn.execute(
                    """
                    SELECT status FROM pending_approvals
                    WHERE ticket_id = ? AND run_id = ?
                    ORDER BY created_at DESC LIMIT 1
                    """,
                    (ticket_id, run_id),
                ).fetchone()
                if row:
                    return row["status"]
            if ticket_id:
                row = self._conn.execute(
                    """
                    SELECT status FROM pending_approvals
                    WHERE ticket_id = ?
                    ORDER BY created_at DESC LIMIT 1
                    """,
                    (ticket_id,),
                ).fetchone()
                if row:
                    return row["status"]
        return None


_db: Database | None = None
_db_lock = threading.Lock()


def get_db() -> Database:
    global _db
    if _db is None:
        with _db_lock:
            if _db is None:
                _db = Database()
    return _db
