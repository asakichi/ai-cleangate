"""BCP バックアップ／復元用の SQLite スナップショット・整合性検査・ロールバック基盤."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import sqlite3

from src.config import DataPaths


@dataclass(frozen=True)
class PreRestoreSnapshot:
    """復元前の既存ローカル DB・設定ファイルの退避状態."""

    pre_restore_dir: Path | None
    had_audit_db: bool
    had_dict_db: bool
    had_policy_file: bool
    had_seed_file: bool


def connect_readonly(db_path: Path) -> sqlite3.Connection:
    """ステージング DB 検証用の読み取り専用 SQLite 接続を開く（不要な WAL/SHM 生成を防止）."""
    uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=5.0)


def verify_sqlite_integrity(db_path: Path) -> None:
    """PRAGMA integrity_check で SQLite ファイルの物理破損を検証する."""
    with closing(connect_readonly(db_path)) as conn:
        row = conn.execute("PRAGMA integrity_check;").fetchone()
    if row is None or str(row[0]).strip().lower() != "ok":
        raise ValueError(f"SQLite データベース整合性検査に失敗しました: {Path(db_path).name}")


def verify_required_tables(db_path: Path, required_tables: tuple[str, ...]) -> None:
    """復元前ステージング DB に必須テーブルが存在することを読み取り専用で事前検証する."""
    with closing(connect_readonly(db_path)) as conn:
        existing = {
            str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    missing = [t for t in required_tables if t not in existing]
    if missing:
        raise ValueError(
            f"バックアップ内 DB（{Path(db_path).name}）に必須テーブルが不足しています: {', '.join(missing)}"
        )


def sqlite_online_backup(src_db: Path, dst_db: Path, *, finalize_delete_journal: bool = False) -> None:
    """sqlite3.Connection.backup() で稼働中 DB の整合性スナップショットを安全に複製する."""
    src = Path(src_db)
    dst = Path(dst_db)
    if not src.is_file():
        raise FileNotFoundError(f"SQLite DB が見つかりません: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(src), timeout=10.0)) as src_conn:
        src_conn.execute("PRAGMA busy_timeout=10000;")
        with closing(sqlite3.connect(str(dst), timeout=10.0)) as dst_conn:
            dst_conn.execute("PRAGMA busy_timeout=10000;")
            src_conn.backup(dst_conn)
            dst_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            if finalize_delete_journal:
                dst_conn.execute("PRAGMA journal_mode=DELETE;")
            dst_conn.commit()
    verify_sqlite_integrity(dst)


def finalize_snapshot_journal(db_path: Path) -> None:
    """ステージング DB を単一ファイル自己完結状態（DELETE ジャーナル）へ確定させ残骸ファイルを除去する."""
    with closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("PRAGMA journal_mode=DELETE;")
        conn.commit()
    for ext in ("-wal", "-shm", "-journal"):
        Path(f"{db_path}{ext}").unlink(missing_ok=True)


def collect_db_counts(audit_db: Path, dict_db: Path) -> dict[str, int]:
    """audit.db / dictionary.db の主要テーブル件数を読み取り専用で集計する."""
    counts: dict[str, int] = {
        "users": 0,
        "active_admins": 0,
        "audit_logs": 0,
        "dictionary_terms": 0,
        "active_dictionary_terms": 0,
        "dictionary_packs": 0,
    }
    with closing(connect_readonly(audit_db)) as aconn:
        tables = {
            str(r[0]) for r in aconn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "users" in tables:
            counts["users"] = int(aconn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
            counts["active_admins"] = int(
                aconn.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1").fetchone()[0]
            )
        if "audit_logs" in tables:
            counts["audit_logs"] = int(aconn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0])

    with closing(connect_readonly(dict_db)) as dconn:
        tables = {
            str(r[0]) for r in dconn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "dictionary_terms" in tables:
            counts["dictionary_terms"] = int(dconn.execute("SELECT COUNT(*) FROM dictionary_terms").fetchone()[0])
            counts["active_dictionary_terms"] = int(
                dconn.execute("SELECT COUNT(*) FROM dictionary_terms WHERE is_active=1").fetchone()[0]
            )
        if "dictionary_packs" in tables:
            counts["dictionary_packs"] = int(dconn.execute("SELECT COUNT(*) FROM dictionary_packs").fetchone()[0])
    return counts


def rollback_live_dbs(
    *,
    paths: DataPaths,
    pre_snapshot: PreRestoreSnapshot,
    plan_policy_path: Path,
    local_dict_path: Path | None,
    created_policy_file: bool,
    created_seed_file: bool,
    backup_fn: Callable[[Path, Path], None] = sqlite_online_backup,
) -> list[str]:
    """復元途中失敗時に 2DB および新規配置設定を復元前状態へロールバックし、発生エラー一覧を返す."""
    rollback_errors: list[str] = []
    pre_restore_dir = pre_snapshot.pre_restore_dir

    def _remove_sqlite_with_sidecars(db_path: Path, label: str) -> None:
        for candidate in (
            db_path,
            Path(f"{db_path}-wal"),
            Path(f"{db_path}-shm"),
            Path(f"{db_path}-journal"),
        ):
            try:
                candidate.unlink(missing_ok=True)
            except OSError as rb_exc:
                rollback_errors.append(f"{label} 掃除失敗 ({candidate.name}): {rb_exc}")

    if pre_snapshot.had_audit_db:
        if pre_restore_dir is not None and (pre_restore_dir / "audit.db").is_file():
            try:
                backup_fn(pre_restore_dir / "audit.db", paths.audit_db)
            except (OSError, sqlite3.Error, ValueError) as rb_exc:
                rollback_errors.append(f"audit.db 復元失敗: {rb_exc}")
    else:
        # 初期セットアップ復元など元々 audit.db がなかった場合は途中作成物を完全撤去（端末ブリック防止）
        _remove_sqlite_with_sidecars(paths.audit_db, "audit.db")

    if pre_snapshot.had_dict_db:
        if pre_restore_dir is not None and (pre_restore_dir / "dictionary.db").is_file():
            try:
                backup_fn(pre_restore_dir / "dictionary.db", paths.dictionary_db)
            except (OSError, sqlite3.Error, ValueError) as rb_exc:
                rollback_errors.append(f"dictionary.db 復元失敗: {rb_exc}")
    else:
        _remove_sqlite_with_sidecars(paths.dictionary_db, "dictionary.db")

    if created_policy_file and not pre_snapshot.had_policy_file:
        try:
            plan_policy_path.unlink(missing_ok=True)
        except OSError as rb_exc:
            rollback_errors.append(f"plan_policy.json 掃除失敗: {rb_exc}")
    if created_seed_file and local_dict_path is not None and not pre_snapshot.had_seed_file:
        try:
            local_dict_path.unlink(missing_ok=True)
        except OSError as rb_exc:
            rollback_errors.append(f"local_dictionary.json 掃除失敗: {rb_exc}")
    return rollback_errors
