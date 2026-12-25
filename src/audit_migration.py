"""監査ログ DB スキーマ定義・旧スキーマ／旧 DB 非破壊マイグレーションモジュール."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
from typing import Any

from src.common import format_iso, now_jst

LEGACY_MARKER = "LEGACY"


def create_audit_logs_table_sql(table_name: str = "audit_logs") -> str:
    """audit_logs テーブル作成 DDL を返す."""
    return f"""
        CREATE TABLE IF NOT EXISTS {table_name} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            operator_id TEXT NOT NULL DEFAULT 'SYSTEM',
            operator_name TEXT NOT NULL DEFAULT 'システム',
            operator_role TEXT NOT NULL DEFAULT 'system',
            action TEXT NOT NULL,
            status TEXT NOT NULL,
            filename TEXT NOT NULL DEFAULT '',
            input_sha256 TEXT NOT NULL DEFAULT '',
            output_sha256 TEXT NOT NULL DEFAULT '',
            dictionary_sha256 TEXT NOT NULL DEFAULT '',
            entity_counts_json TEXT NOT NULL DEFAULT '{{}}',
            recheck_warnings_count INTEGER NOT NULL DEFAULT 0,
            manual_edited INTEGER NOT NULL DEFAULT 0,
            processing_ms INTEGER NOT NULL DEFAULT 0,
            note TEXT NOT NULL DEFAULT '',
            prev_hash TEXT NOT NULL,
            entry_hash TEXT NOT NULL
        )
    """


def migrate_inplace_schema(conn: sqlite3.Connection, existing_cols: set[str]) -> None:
    """Step A 以前の旧スキーマ audit_logs を非破壊で新スキーマ（LEGACY 引き継ぎ）へ移行する."""
    conn.execute("ALTER TABLE audit_logs RENAME TO audit_logs_legacy_tmp")
    conn.execute(create_audit_logs_table_sql("audit_logs"))

    op_id_expr = "COALESCE(operator_id, 'SYSTEM')" if "operator_id" in existing_cols else "'SYSTEM'"
    op_name_expr = (
        "COALESCE(operator_name, 'システム')" if "operator_name" in existing_cols else "'システム'"
    )
    op_role_expr = (
        "COALESCE(operator_role, 'system')" if "operator_role" in existing_cols else "'system'"
    )
    if "input_sha256" in existing_cols:
        in_hash_expr = "COALESCE(input_sha256, '')"
    elif "file_sha256" in existing_cols:
        in_hash_expr = "COALESCE(file_sha256, '')"
    else:
        in_hash_expr = "''"

    out_hash_expr = "COALESCE(output_sha256, '')" if "output_sha256" in existing_cols else "''"
    dict_hash_expr = (
        "COALESCE(dictionary_sha256, '')" if "dictionary_sha256" in existing_cols else "''"
    )
    manual_expr = "COALESCE(manual_edited, 0)" if "manual_edited" in existing_cols else "0"
    counts_expr = (
        "COALESCE(entity_counts_json, '{}')" if "entity_counts_json" in existing_cols else "'{}'"
    )
    warn_expr = (
        "COALESCE(recheck_warnings_count, 0)"
        if "recheck_warnings_count" in existing_cols
        else "0"
    )
    proc_expr = "COALESCE(processing_ms, 0)" if "processing_ms" in existing_cols else "0"
    note_expr = "COALESCE(note, '')" if "note" in existing_cols else "''"
    fname_expr = "COALESCE(filename, '')" if "filename" in existing_cols else "''"

    conn.execute(
        f"""
        INSERT INTO audit_logs (
            id, timestamp, operator_id, operator_name, operator_role,
            action, status, filename, input_sha256, output_sha256,
            dictionary_sha256, entity_counts_json, recheck_warnings_count,
            manual_edited, processing_ms, note, prev_hash, entry_hash
        )
        SELECT
            id, timestamp, {op_id_expr}, {op_name_expr}, {op_role_expr},
            action, status, {fname_expr}, {in_hash_expr}, {out_hash_expr},
            {dict_hash_expr}, {counts_expr}, {warn_expr},
            {manual_expr}, {proc_expr}, {note_expr}, ?, ?
        FROM audit_logs_legacy_tmp
        ORDER BY id ASC
        """,
        (LEGACY_MARKER, LEGACY_MARKER),
    )
    conn.execute("DROP TABLE audit_logs_legacy_tmp")
    conn.execute(
        "INSERT OR REPLACE INTO audit_meta (key, value) VALUES ('schema_migrated_at', ?)",
        (format_iso(now_jst()),),
    )


def maybe_migrate_legacy_db(
    conn: sqlite3.Connection,
    db_path: Path,
    legacy_path: Path,
) -> None:
    """旧 DATA/02_Processing/audit_log.db が存在し未移行の場合、先頭 LEGACY ブロックとしてコピー移行する."""
    try:
        if legacy_path.resolve() == db_path.resolve():
            return
    except OSError:
        if legacy_path == db_path:
            return

    if not legacy_path.is_file():
        return

    already = conn.execute(
        "SELECT value FROM audit_meta WHERE key = 'legacy_db_migrated'"
    ).fetchone()
    if already is not None:
        return

    existing_rows = [
        dict(r) for r in conn.execute("SELECT * FROM audit_logs ORDER BY id ASC").fetchall()
    ]
    # すでにハッシュチェーン行が存在する場合は先頭挿入による ID・チェーン不整合を避けるためスキップ
    has_chained_rows = any(
        str(r["prev_hash"]) != LEGACY_MARKER or str(r["entry_hash"]) != LEGACY_MARKER
        for r in existing_rows
    )
    if has_chained_rows:
        conn.execute(
            "INSERT OR REPLACE INTO audit_meta (key, value) VALUES ('legacy_db_migrated', ?)",
            (f"skipped_chained_non_empty:{format_iso(now_jst())}",),
        )
        return

    with closing(sqlite3.connect(str(legacy_path), timeout=5.0)) as legacy_conn:
        legacy_conn.row_factory = sqlite3.Row
        has_table = (
            legacy_conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'audit_logs'"
            ).fetchone()
            is not None
        )
        if not has_table:
            conn.execute(
                "INSERT OR REPLACE INTO audit_meta (key, value) VALUES ('legacy_db_migrated', ?)",
                (f"empty_source:{format_iso(now_jst())}",),
            )
            return

        legacy_cols = {
            str(r["name"]) for r in legacy_conn.execute("PRAGMA table_info(audit_logs)").fetchall()
        }
        legacy_rows = legacy_conn.execute("SELECT * FROM audit_logs ORDER BY id ASC").fetchall()

    # 既存行がすべて LEGACY（MVP -> Step A -> Step B 連続移行直後）の場合は旧 DB 行を先頭へ統合する
    if existing_rows and legacy_rows:
        conn.execute("DELETE FROM audit_logs")

    def _insert_legacy_dict(row_dict: dict[str, Any], *, from_legacy_db: bool) -> None:
        if from_legacy_db:
            raw_in = (
                row_dict.get("input_sha256")
                if "input_sha256" in legacy_cols
                else row_dict.get("file_sha256")
            )
        else:
            raw_in = row_dict.get("input_sha256")
        conn.execute(
            """
            INSERT INTO audit_logs (
                timestamp, operator_id, operator_name, operator_role,
                action, status, filename, input_sha256, output_sha256,
                dictionary_sha256, entity_counts_json, recheck_warnings_count,
                manual_edited, processing_ms, note, prev_hash, entry_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(row_dict.get("timestamp") or ""),
                str(row_dict.get("operator_id") or "SYSTEM"),
                str(row_dict.get("operator_name") or "システム"),
                str(row_dict.get("operator_role") or "system"),
                str(row_dict.get("action") or "LEGACY"),
                str(row_dict.get("status") or "INFO"),
                str(row_dict.get("filename") or ""),
                str(raw_in or ""),
                str(row_dict.get("output_sha256") or ""),
                str(row_dict.get("dictionary_sha256") or ""),
                str(row_dict.get("entity_counts_json") or "{}"),
                int(row_dict.get("recheck_warnings_count") or 0),
                int(row_dict.get("manual_edited") or 0),
                int(row_dict.get("processing_ms") or 0),
                str(row_dict.get("note") or ""),
                LEGACY_MARKER,
                LEGACY_MARKER,
            ),
        )

    migrated = 0
    for row in legacy_rows:
        _insert_legacy_dict(dict(row), from_legacy_db=True)
        migrated += 1

    if existing_rows and legacy_rows:
        for ex_row in existing_rows:
            _insert_legacy_dict(ex_row, from_legacy_db=False)

    conn.execute(
        "INSERT OR REPLACE INTO audit_meta (key, value) VALUES ('legacy_db_migrated', ?)",
        (format_iso(now_jst()),),
    )
    conn.execute(
        "INSERT OR REPLACE INTO audit_meta (key, value) VALUES ('legacy_db_migrated_count', ?)",
        (str(migrated),),
    )
