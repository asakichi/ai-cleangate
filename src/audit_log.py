"""SQLite による監査ログ記録（生データ本文は一切記録しない）."""

from __future__ import annotations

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
        return sqlite3.connect(str(self.db_path))

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    file_sha256 TEXT NOT NULL,
                    action TEXT NOT NULL,
                    status TEXT NOT NULL,
                    entity_counts_json TEXT NOT NULL,
                    recheck_warnings_count INTEGER NOT NULL DEFAULT 0,
                    processing_ms INTEGER NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.commit()

    def log_event(
        self,
        *,
        filename: str,
        file_sha256: str,
        action: str,
        status: str,
        entity_counts: dict[str, int] | None = None,
        recheck_warnings_count: int = 0,
        processing_ms: int = 0,
        note: str = "",
    ) -> None:
        now = datetime.now(JST).isoformat(timespec="seconds")
        counts_json = json.dumps(entity_counts or {}, ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (
                    timestamp, filename, file_sha256, action, status,
                    entity_counts_json, recheck_warnings_count, processing_ms, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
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
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]
