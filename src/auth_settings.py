"""アプリ動作設定（app_settings テーブル）の永続化ストア."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import sqlite3

from src.common import (
    connect_sqlite,
    format_iso as _format_iso,
    now_jst as _now_jst,
    sqlite_immediate_tx,
)
from src.config import (
    IDLE_TIMEOUT_DEFAULT_MINUTES,
    IDLE_TIMEOUT_MAX_MINUTES,
    IDLE_TIMEOUT_MIN_MINUTES,
)

DEFAULT_SCORE_THRESHOLD = 0.5
MIN_SCORE_THRESHOLD = 0.10
MAX_SCORE_THRESHOLD = 0.95
DEFAULT_DELETE_USB_SOURCE = False


@dataclass(frozen=True)
class AppSettings:
    """管理者のみ変更可能なアプリ動作設定（app_settings テーブル）."""

    idle_timeout_minutes: int = IDLE_TIMEOUT_DEFAULT_MINUTES
    score_threshold: float = DEFAULT_SCORE_THRESHOLD
    delete_usb_source: bool = DEFAULT_DELETE_USB_SOURCE


class AppSettingsStore:
    """audit.db 内 app_settings テーブルの読み書きを担う設定ストア."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self._ensure_schema()

    def _connect(self, *, manual_tx: bool = False) -> sqlite3.Connection:
        return connect_sqlite(self.db_path, timeout=5.0, manual_tx=manual_tx)

    def _ensure_schema(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    updated_by TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def get_settings(self) -> AppSettings:
        """永続化されている管理者設定を読み込む（未設定項目は既定値）."""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
        raw = {str(r["key"]): str(r["value"]) for r in rows}

        try:
            idle_min = int(raw.get("idle_timeout_minutes", IDLE_TIMEOUT_DEFAULT_MINUTES))
        except ValueError:
            idle_min = IDLE_TIMEOUT_DEFAULT_MINUTES
        idle_min = max(IDLE_TIMEOUT_MIN_MINUTES, min(IDLE_TIMEOUT_MAX_MINUTES, idle_min))

        try:
            threshold = float(raw.get("score_threshold", DEFAULT_SCORE_THRESHOLD))
        except ValueError:
            threshold = DEFAULT_SCORE_THRESHOLD
        threshold = max(MIN_SCORE_THRESHOLD, min(MAX_SCORE_THRESHOLD, threshold))

        delete_src_str = raw.get("delete_usb_source", "0").strip().lower()
        delete_src = delete_src_str in {"1", "true", "yes", "on"}

        return AppSettings(
            idle_timeout_minutes=idle_min,
            score_threshold=threshold,
            delete_usb_source=delete_src,
        )

    def update_settings(
        self,
        *,
        idle_timeout_minutes: int | None = None,
        score_threshold: float | None = None,
        delete_usb_source: bool | None = None,
        actor_id: str = "SYSTEM",
        now: datetime | None = None,
    ) -> AppSettings:
        """管理者詳細オプションを検証して永続化する."""
        updates: dict[str, str] = {}
        if idle_timeout_minutes is not None:
            if not isinstance(idle_timeout_minutes, int) or isinstance(idle_timeout_minutes, bool):
                raise ValueError("無操作自動ロック時間は整数（分）で指定してください。")
            if not (IDLE_TIMEOUT_MIN_MINUTES <= idle_timeout_minutes <= IDLE_TIMEOUT_MAX_MINUTES):
                raise ValueError(
                    f"無操作自動ロック時間は {IDLE_TIMEOUT_MIN_MINUTES}〜{IDLE_TIMEOUT_MAX_MINUTES} 分の範囲で指定してください。"
                )
            updates["idle_timeout_minutes"] = str(idle_timeout_minutes)

        if score_threshold is not None:
            val = float(score_threshold)
            if not (MIN_SCORE_THRESHOLD <= val <= MAX_SCORE_THRESHOLD):
                raise ValueError(
                    f"AI 検出感度は {MIN_SCORE_THRESHOLD:.2f}〜{MAX_SCORE_THRESHOLD:.2f} の範囲で指定してください。"
                )
            updates["score_threshold"] = f"{val:.2f}"

        if delete_usb_source is not None:
            updates["delete_usb_source"] = "1" if bool(delete_usb_source) else "0"

        if updates:
            now_iso = _format_iso(_now_jst(now))
            clean_actor = (actor_id or "SYSTEM").strip() or "SYSTEM"
            with closing(self._connect(manual_tx=True)) as conn:
                with sqlite_immediate_tx(conn):
                    for key, val in updates.items():
                        conn.execute(
                            """
                            INSERT INTO app_settings (key, value, updated_at, updated_by)
                            VALUES (?, ?, ?, ?)
                            ON CONFLICT(key) DO UPDATE SET
                                value = excluded.value,
                                updated_at = excluded.updated_at,
                                updated_by = excluded.updated_by
                            """,
                            (key, val, now_iso, clean_actor),
                        )

        return self.get_settings()
