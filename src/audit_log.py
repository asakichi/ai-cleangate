"""SQLite による監査ログ記録（生データ本文は一切記録しない）."""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

JST = timezone(timedelta(hours=9))


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class AuditLogger:
    """匿名化処理・再検査・目視承認の監査ログを管理する."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    operator_id TEXT NOT NULL DEFAULT 'SYSTEM',
                    operator_name TEXT NOT NULL DEFAULT 'システム',
                    operator_role TEXT NOT NULL DEFAULT 'system',
                    filename TEXT NOT NULL DEFAULT '',
                    file_sha256 TEXT NOT NULL DEFAULT '',
                    action TEXT NOT NULL,
                    status TEXT NOT NULL,
                    entity_counts_json TEXT NOT NULL DEFAULT '{}',
                    recheck_warnings_count INTEGER NOT NULL DEFAULT 0,
                    processing_ms INTEGER NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT ''
                )
                """
            )
            existing_cols = {
                row[1] for row in conn.execute("PRAGMA table_info(audit_logs)").fetchall()
            }
            for col_name, col_def in (
                ("operator_id", "TEXT NOT NULL DEFAULT 'SYSTEM'"),
                ("operator_name", "TEXT NOT NULL DEFAULT 'システム'"),
                ("operator_role", "TEXT NOT NULL DEFAULT 'system'"),
            ):
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE audit_logs ADD COLUMN {col_name} {col_def}")
            conn.commit()

    def log_event(
        self,
        *,
        filename: str = "",
        file_sha256: str = "",
        action: str,
        status: str,
        entity_counts: dict[str, int] | None = None,
        recheck_warnings_count: int = 0,
        processing_ms: int = 0,
        note: str = "",
        operator_id: str = "SYSTEM",
        operator_name: str = "システム",
        operator_role: str = "system",
    ) -> None:
        now = datetime.now(JST).isoformat(timespec="seconds")
        counts_json = json.dumps(entity_counts or {}, ensure_ascii=False)
        op_id = (operator_id or "SYSTEM").strip() or "SYSTEM"
        op_name = (operator_name or ("システム" if op_id == "SYSTEM" else op_id)).strip()
        op_role = (operator_role or "system").strip() or "system"
        with closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (
                    timestamp, operator_id, operator_name, operator_role,
                    filename, file_sha256, action, status,
                    entity_counts_json, recheck_warnings_count, processing_ms, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    op_id,
                    op_name,
                    op_role,
                    filename,
                    file_sha256,
                    action,
                    status,
                    counts_json,
                    recheck_warnings_count,
                    processing_ms,
                    note,
                ),
            )
            conn.commit()

    def fetch_recent(self, limit: int = 100) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]
