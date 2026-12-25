"""故障 BCP・5 年後リプレイス用 まるごと暗号化バックアップ／復元モジュール（audit_and_auth_spec.md §8.5）.

- Python 標準 sqlite3.Connection.backup() による一貫性オンラインスナップショット取得
- audit.db / dictionary.db / config / backup_manifest.json を AES-256-GCM でパスフレーズ暗号化し
  USB:/バックアップ_出力/ へ .cgbackup ＋ .sha256 として出力（BACKUP_EXPORT 記録）
- 復元 6 ステップ:
  ① .sha256 整合性検証 → ② パスフレーズ復号 → ③ manifest 全ファイル照合 →
  ④ 復元元 audit.db 全件ハッシュチェーン検証（改ざん 0 件必須）＆ SQLite integrity_check →
  ⑤ 既存ローカル DB 自動退避のうえ復元適用（既存 plan_policy.json は案A②に基づき原則保護）→
  ⑥ 復元完了イベント BACKUP_RESTORE を復元済み audit.db のハッシュチェーン末尾へ追記
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
import hmac
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
from typing import Any, Sequence

from src.audit_log import (
    CLOCK_UNTRUSTED_MARKER,
    FUTURE_JUMP_GUARD_DAYS,
    AuditLogger,
    AuditVerificationResult,
    ClockAnomalyError,
    PlanPolicy,
    _format_iso,
    _now_jst,
    _parse_iso,
    load_plan_policy,
)
from src.auth import AuthStore, has_permission
from src.clock_guard import find_release_floor
from src.config import (
    APP_VERSION,
    DEFAULT_PATHS,
    LOCAL_DICT_PATH,
    LOCAL_RELEASE_INFO_PATH,
    PLAN_POLICY_PATH,
    USB_BACKUP_EXPORT_DIRNAME,
    DataPaths,
    find_usb_mounts,
)
from src.crypto_archive import (
    CryptoArchiveError,
    compute_file_sha256,
    decrypt_archive_to_directory,
    encrypt_directory_to_archive,
    validate_passphrase,
)
from src.dictionary import LocalDictionary

MANIFEST_FILENAME = "backup_manifest.json"
MANIFEST_FORMAT_VERSION = 1


@dataclass(frozen=True)
class BcpExportResult:
    """まるごと暗号化 BCP バックアップ作成の実行結果."""

    ok: bool
    message: str
    dest_dir: Path | None = None
    archive_path: Path | None = None
    sha256_path: Path | None = None
    archive_sha256: str = ""
    archive_size: int = 0
    audit_rows_count: int = 0
    dictionary_terms_count: int = 0
    users_count: int = 0
    verification: AuditVerificationResult | None = None
    auth_failed: bool = False


@dataclass(frozen=True)
class BcpInspectResult:
    """BCP バックアップアーカイブの事前検証（①〜④）結果."""

    ok: bool
    message: str
    archive_path: Path
    archive_sha256: str = ""
    created_at: str = ""
    created_by_id: str = ""
    created_by_name: str = ""
    app_version: str = ""
    counts: dict[str, int] | None = None
    dictionary_sha256: str = ""
    verification: AuditVerificationResult | None = None
    active_admins: tuple[tuple[str, str], ...] = ()
    backup_plan_policy: dict[str, Any] | None = None
    local_plan_policy: PlanPolicy | None = None
    plan_policy_differs: bool = False
    restored_trusted_latest_iso: str = ""


@dataclass(frozen=True)
class BcpRestoreResult:
    """BCP バックアップ復元（①〜⑥）の実行結果."""

    ok: bool
    message: str
    archive_sha256: str = ""
    pre_restore_backup_dir: Path | None = None
    restored_audit_rows: int = 0
    restored_dict_terms: int = 0
    policy_preserved: bool = True
    plan_policy_differs: bool = False
    post_verification: AuditVerificationResult | None = None
    restored_actor_id: str = ""
    restored_actor_name: str = ""
    auth_failed: bool = False
    requires_clock_confirmation: bool = False


def _sqlite_online_backup(src_db: Path, dst_db: Path, *, finalize_delete_journal: bool = False) -> None:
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
    _verify_sqlite_integrity(dst)


def _finalize_snapshot_journal(db_path: Path) -> None:
    """ステージング DB を単一ファイル自己完結状態（DELETE ジャーナル）へ確定させ残骸ファイルを除去する."""
    with closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("PRAGMA journal_mode=DELETE;")
        conn.commit()
    for ext in ("-wal", "-shm", "-journal"):
        Path(f"{db_path}{ext}").unlink(missing_ok=True)


def _verify_required_tables(db_path: Path, required_tables: tuple[str, ...]) -> None:
    """復元前ステージング DB に必須テーブルが存在することを事前検証する."""
    with closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
        existing = {
            str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    missing = [t for t in required_tables if t not in existing]
    if missing:
        raise ValueError(
            f"バックアップ内 DB（{Path(db_path).name}）に必須テーブルが不足しています: {', '.join(missing)}"
        )


def _verify_sqlite_integrity(db_path: Path) -> None:
    with closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
        row = conn.execute("PRAGMA integrity_check;").fetchone()
    if row is None or str(row[0]).strip().lower() != "ok":
        raise ValueError(f"SQLite データベース整合性検査に失敗しました: {Path(db_path).name}")


def _unique_path(dest_dir: Path, stem: str, suffix: str) -> Path:
    candidate = dest_dir / f"{stem}{suffix}"
    if not candidate.exists():
        return candidate
    idx = 2
    while True:
        candidate = dest_dir / f"{stem}_{idx}{suffix}"
        if not candidate.exists():
            return candidate
        idx += 1


def _collect_db_counts(audit_db: Path, dict_db: Path) -> dict[str, int]:
    counts: dict[str, int] = {
        "users": 0,
        "active_admins": 0,
        "audit_logs": 0,
        "dictionary_terms": 0,
        "active_dictionary_terms": 0,
        "dictionary_packs": 0,
    }
    with closing(sqlite3.connect(str(audit_db), timeout=5.0)) as aconn:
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

    with closing(sqlite3.connect(str(dict_db), timeout=5.0)) as dconn:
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


def create_bcp_backup(
    usb_mount: Path,
    logger: AuditLogger,
    auth_store: AuthStore,
    *,
    passphrase: str,
    admin_pin: str,
    operator_id: str,
    operator_name: str,
    operator_role: str = "admin",
    paths: DataPaths = DEFAULT_PATHS,
    plan_policy_path: Path = PLAN_POLICY_PATH,
    local_dict_path: Path | None = LOCAL_DICT_PATH,
    now: datetime | None = None,
) -> BcpExportResult:
    """audit.db / dictionary.db / 設定一式をオンラインスナップショット＋暗号化アーカイブとして USB 出力する."""
    if not has_permission(operator_role, "manage_backup"):
        raise PermissionError("BCP バックアップの作成は管理者のみ実行できます。")

    now_dt = _now_jst(now)

    # 1. 管理者 PIN 再認証 ＋ DB 実ロール再検証
    auth_res = auth_store.verify_pin(operator_id, admin_pin, now=now_dt)
    if not auth_res.ok:
        fail_status = "BLOCKED" if auth_res.locked_remaining_seconds > 0 else "WARN"
        note_parts = [f"target_id={operator_id}", "context=bcp_export_reauth"]
        if auth_res.locked_remaining_seconds > 0:
            note_parts.append(f"locked_sec={auth_res.locked_remaining_seconds}")
        logger.log_event(
            action="LOGIN_FAIL",
            status=fail_status,
            note="; ".join(note_parts),
            operator_id=operator_id,
            operator_name=operator_name,
            operator_role=operator_role,
            timestamp=now_dt,
        )
        return BcpExportResult(
            ok=False,
            message=auth_res.error or "管理者 PIN の再認証に失敗しました。",
            auth_failed=True,
        )
    if (
        auth_res.user is None
        or not auth_res.user.is_active
        or not has_permission(auth_res.user.role, "manage_backup")
    ):
        raise PermissionError("BCP バックアップの作成は有効な管理者アカウントのみ実行できます。")

    # 2. 時刻異常ガード
    logger.assert_clock_safe(
        now=now_dt,
        operator_id=auth_res.user.operator_id,
        operator_name=auth_res.user.display_name,
        operator_role=auth_res.user.role,
    )

    try:
        validate_passphrase(passphrase)
    except CryptoArchiveError as exc:
        return BcpExportResult(ok=False, message=str(exc))

    # DB 未初期化のケースに備えて dictionary.db の存在を保証
    if not paths.audit_db.is_file():
        return BcpExportResult(ok=False, message=f"監査ログ DB が見つかりません: {paths.audit_db}")
    if not paths.dictionary_db.is_file():
        LocalDictionary(paths.dictionary_db, seed_json_path=local_dict_path)

    with tempfile.TemporaryDirectory(prefix="cleangate_bcp_exp_") as tmp_str:
        stage_dir = Path(tmp_str)
        staged_audit = stage_dir / "db" / "audit.db"
        staged_dict = stage_dir / "db" / "dictionary.db"

        # 3. sqlite3.Connection.backup() によるトランザクション一貫スナップショット取得
        _sqlite_online_backup(paths.audit_db, staged_audit)
        _sqlite_online_backup(paths.dictionary_db, staged_dict)

        # スナップショット時点のハッシュチェーン全件検証（改ざんがある場合は作成中止）
        snap_logger = AuditLogger(staged_audit, policy_path=plan_policy_path, enforce_clock_guard=False)
        verification = snap_logger.verify_chain(record_audit=False, now=now_dt)
        if not verification.ok:
            return BcpExportResult(
                ok=False,
                message=(
                    f"監査ログのハッシュチェーンに不整合（{len(verification.tampered_ids)} 件）が検知されたため、"
                    "バックアップ作成を中止しました。先に監査ログの整合性検証を確認してください。"
                ),
                verification=verification,
            )

        snap_dict = LocalDictionary(staged_dict, seed_json_path=None)
        dict_sha256 = snap_dict.dictionary_sha256
        counts = _collect_db_counts(staged_audit, staged_dict)

        # ステージング DB の検証アクセス後に単一ファイル（DELETE ジャーナル）へ確定させ -wal/-shm を排除
        _finalize_snapshot_journal(staged_audit)
        _finalize_snapshot_journal(staged_dict)
        _verify_sqlite_integrity(staged_audit)
        _verify_sqlite_integrity(staged_dict)

        # 設定ファイル同梱
        staged_policy_obj: dict[str, Any] | None = None
        if plan_policy_path.is_file():
            dst_policy = stage_dir / "config" / "plan_policy.json"
            dst_policy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(plan_policy_path, dst_policy)
            try:
                loaded_p = json.loads(dst_policy.read_text(encoding="utf-8"))
                if isinstance(loaded_p, dict):
                    staged_policy_obj = loaded_p
            except (OSError, ValueError):
                staged_policy_obj = None

        if local_dict_path is not None and local_dict_path.is_file():
            dst_seed = stage_dir / "config" / "local_dictionary.json"
            dst_seed.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(local_dict_path, dst_seed)

        # 4. backup_manifest.json 生成（同梱全ファイルの SHA-256・サイズを記録）
        files_manifest: dict[str, dict[str, Any]] = {}
        for fpath in sorted(stage_dir.rglob("*")):
            if not fpath.is_file() or fpath.name.endswith(("-wal", "-shm", "-journal")):
                continue
            rel = fpath.relative_to(stage_dir).as_posix()
            files_manifest[rel] = {
                "sha256": compute_file_sha256(fpath),
                "size": fpath.stat().st_size,
            }

        policy_info = load_plan_policy(plan_policy_path)
        manifest = {
            "format_version": MANIFEST_FORMAT_VERSION,
            "app_version": APP_VERSION,
            "created_at": _format_iso(now_dt),
            "created_by_id": auth_res.user.operator_id,
            "created_by_name": auth_res.user.display_name,
            "plan_policy": staged_policy_obj
            or {
                "plan": policy_info.plan,
                "audit_retention_days": policy_info.audit_retention_days,
                "description": policy_info.description,
            },
            "counts": counts,
            "dictionary_sha256": dict_sha256,
            "audit_verification": {
                "ok": verification.ok,
                "total_rows": verification.total_rows,
                "verified_rows": verification.verified_rows,
                "legacy_rows": verification.legacy_rows,
                "tampered_ids": list(verification.tampered_ids),
                "checked_at": verification.checked_at,
            },
            "files": files_manifest,
        }
        (stage_dir / MANIFEST_FILENAME).write_bytes(
            (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        )

        # 5. USB:/バックアップ_出力/ へ AES-256-GCM 暗号化アーカイブ＋.sha256 を出力
        dest_dir = Path(usb_mount) / USB_BACKUP_EXPORT_DIRNAME
        dest_dir.mkdir(parents=True, exist_ok=True)
        stamp = now_dt.strftime("%Y%m%d_%H%M%S")
        archive_target = _unique_path(dest_dir, f"cleangate_backup_{stamp}", ".cgbackup")
        enc_res = encrypt_directory_to_archive(
            stage_dir,
            archive_target,
            passphrase,
            archive_type="bcp_backup",
        )

    # 6. ライブ audit.db へ BACKUP_EXPORT を追記記録
    logger.log_event(
        action="BACKUP_EXPORT",
        status="PASS",
        filename=enc_res.archive_path.name,
        output_sha256=enc_res.archive_sha256,
        dictionary_sha256=dict_sha256,
        note=(
            f"audit_rows={counts['audit_logs']}; dict_terms={counts['dictionary_terms']}; "
            f"users={counts['users']}; verify_ok={int(verification.ok)}; "
            f"archive_size={enc_res.archive_size}"
        ),
        operator_id=auth_res.user.operator_id,
        operator_name=auth_res.user.display_name,
        operator_role=auth_res.user.role,
        timestamp=now_dt,
    )
    return BcpExportResult(
        ok=True,
        message=f"暗号化 BCP バックアップを作成しました：{enc_res.archive_path.name}",
        dest_dir=dest_dir,
        archive_path=enc_res.archive_path,
        sha256_path=enc_res.sha256_path,
        archive_sha256=enc_res.archive_sha256,
        archive_size=enc_res.archive_size,
        audit_rows_count=counts["audit_logs"],
        dictionary_terms_count=counts["dictionary_terms"],
        users_count=counts["users"],
        verification=verification,
    )


def _stage_and_verify_backup(
    archive_path: Path,
    passphrase: str,
    stage_dir: Path,
    *,
    local_plan_policy_path: Path = PLAN_POLICY_PATH,
    expected_sha256: str | None = None,
) -> tuple[str, dict[str, Any], AuditVerificationResult, dict[str, int], tuple[tuple[str, str], ...], str, PlanPolicy, bool]:
    """復元ステップ ①〜④（.sha256 検証 → 復号 → manifest 照合 → audit.db 全件ハッシュチェーン検証）を実行する."""
    # ① .sha256 整合性検証 ＋ ② パスフレーズ復号・安全展開
    archive_sha256, extracted = decrypt_archive_to_directory(
        archive_path,
        stage_dir,
        passphrase,
        expected_archive_type="bcp_backup",
        verify_sidecar=True,
        expected_sha256=expected_sha256,
    )

    # ③ backup_manifest.json 解析・全同梱ファイルの SHA-256 / サイズ照合
    manifest_path = stage_dir / MANIFEST_FILENAME
    if not manifest_path.is_file():
        raise ValueError("バックアップ内に backup_manifest.json が見つかりません。")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("manifest root is not dict")
    except (OSError, ValueError) as exc:
        raise ValueError(f"backup_manifest.json の読み込みに失敗しました: {exc}") from exc

    if int(manifest.get("format_version", -1)) != MANIFEST_FORMAT_VERSION:
        raise ValueError("未対応のバックアップマニフェスト版数です。")

    files_spec = manifest.get("files")
    if not isinstance(files_spec, dict) or not files_spec:
        raise ValueError("backup_manifest.json の files 定義が不正です。")

    for required_rel in ("db/audit.db", "db/dictionary.db"):
        if required_rel not in files_spec:
            raise ValueError(f"必須データベース（{required_rel}）がマニフェストに含まれていません。")

    extracted_non_manifest = {rel for rel in extracted if rel != MANIFEST_FILENAME}
    expected_rels = set(files_spec.keys())
    if extracted_non_manifest != expected_rels:
        raise ValueError("アーカイブ同梱ファイル構成が backup_manifest.json と一致しません。")

    for rel, meta in files_spec.items():
        fpath = stage_dir / rel
        if not fpath.is_file() or not isinstance(meta, dict):
            raise ValueError(f"マニフェスト記載ファイルが欠損しています: {rel}")
        exp_sha = str(meta.get("sha256", "")).strip().lower()
        exp_size = int(meta.get("size", -1))
        if fpath.stat().st_size != exp_size:
            raise ValueError(f"ファイルサイズがマニフェストと一致しません: {rel}")
        actual_sha = compute_file_sha256(fpath)
        if not hmac.compare_digest(actual_sha, exp_sha):
            raise ValueError(f"ファイルハッシュがマニフェストと一致しません（改ざん・破損疑い）: {rel}")

    staged_audit = stage_dir / "db" / "audit.db"
    staged_dict = stage_dir / "db" / "dictionary.db"

    # ④ SQLite integrity_check ＋ 必須テーブル検証 ＋ audit.db 全件ハッシュチェーン検証（改ざん 0 件必須）
    _verify_sqlite_integrity(staged_audit)
    _verify_sqlite_integrity(staged_dict)
    _verify_required_tables(staged_audit, ("users", "audit_logs"))
    _verify_required_tables(staged_dict, ("dictionary_terms", "dictionary_packs"))

    expected_dict_sha = str(manifest.get("dictionary_sha256", "")).strip().lower()
    if expected_dict_sha:
        actual_dict_sha = LocalDictionary(staged_dict, seed_json_path=None).dictionary_sha256.lower()
        if not hmac.compare_digest(actual_dict_sha, expected_dict_sha):
            raise ValueError("バックアップ内辞書の正規化ハッシュが backup_manifest.json と一致しません。")

    staged_logger = AuditLogger(staged_audit, enforce_clock_guard=False)
    verification = staged_logger.verify_chain(record_audit=False)
    if not verification.ok:
        ids_str = ", ".join(str(i) for i in verification.tampered_ids[:10])
        raise ValueError(
            f"バックアップ内の監査ログに改ざん・不整合を検知したため復元できません（{len(verification.tampered_ids)} 件 / ID: {ids_str}）。"
        )

    counts = _collect_db_counts(staged_audit, staged_dict)
    staged_auth = AuthStore(staged_audit)
    active_admins = tuple(
        (u.operator_id, u.display_name) for u in staged_auth.list_active_users() if u.is_admin
    )
    if not active_admins:
        raise ValueError("バックアップ内に有効な管理者アカウントが存在しないため復元できません。")

    ref_state = staged_logger.get_clock_reference_state()
    ref_iso = _format_iso(ref_state.trusted_latest_ts) if ref_state.trusted_latest_ts is not None else ""

    local_policy = load_plan_policy(local_plan_policy_path)
    backup_policy = manifest.get("plan_policy") if isinstance(manifest.get("plan_policy"), dict) else {}
    policy_differs = bool(
        local_plan_policy_path.is_file()
        and backup_policy
        and (
            str(backup_policy.get("plan", "")) != local_policy.plan
            or int(backup_policy.get("audit_retention_days", local_policy.audit_retention_days))
            != local_policy.audit_retention_days
        )
    )

    return (
        archive_sha256,
        manifest,
        verification,
        counts,
        active_admins,
        ref_iso,
        local_policy,
        policy_differs,
    )


def inspect_bcp_backup(
    archive_path: Path,
    passphrase: str,
    *,
    local_plan_policy_path: Path = PLAN_POLICY_PATH,
    expected_sha256: str | None = None,
) -> BcpInspectResult:
    """バックアップアーカイブを既存 DB へ一切触れずに事前検証（①〜④）し、メタ情報を返す."""
    path = Path(archive_path)
    try:
        with tempfile.TemporaryDirectory(prefix="cleangate_bcp_chk_") as tmp_str:
            stage_dir = Path(tmp_str)
            (
                archive_sha256,
                manifest,
                verification,
                counts,
                active_admins,
                ref_iso,
                local_policy,
                policy_differs,
            ) = _stage_and_verify_backup(
                path,
                passphrase,
                stage_dir,
                local_plan_policy_path=local_plan_policy_path,
                expected_sha256=expected_sha256,
            )
    except (CryptoArchiveError, ValueError, OSError, sqlite3.Error) as exc:
        return BcpInspectResult(ok=False, message=str(exc), archive_path=path)

    return BcpInspectResult(
        ok=True,
        message="整合性検証 PASS（.sha256・復号・マニフェスト・監査ログハッシュチェーン 改ざん 0 件）",
        archive_path=path,
        archive_sha256=archive_sha256,
        created_at=str(manifest.get("created_at", "")),
        created_by_id=str(manifest.get("created_by_id", "")),
        created_by_name=str(manifest.get("created_by_name", "")),
        app_version=str(manifest.get("app_version", "")),
        counts=counts,
        dictionary_sha256=str(manifest.get("dictionary_sha256", "")),
        verification=verification,
        active_admins=active_admins,
        backup_plan_policy=manifest.get("plan_policy") if isinstance(manifest.get("plan_policy"), dict) else None,
        local_plan_policy=local_policy,
        plan_policy_differs=policy_differs,
        restored_trusted_latest_iso=ref_iso,
    )


def restore_bcp_backup(
    archive_path: Path,
    passphrase: str,
    *,
    admin_operator_id: str,
    admin_pin: str,
    is_initial_setup: bool = False,
    operator_role: str = "admin",
    paths: DataPaths = DEFAULT_PATHS,
    plan_policy_path: Path = PLAN_POLICY_PATH,
    local_dict_path: Path | None = LOCAL_DICT_PATH,
    local_release_info: Path | None = LOCAL_RELEASE_INFO_PATH,
    expected_sha256: str | None = None,
    now: datetime | None = None,
) -> BcpRestoreResult:
    """BCP バックアップを 6 ステップ検証・自動退避のうえ復元し BACKUP_RESTORE を追記記録する."""
    now_dt = _now_jst(now)
    path = Path(archive_path)
    paths.ensure_dirs()

    # 通常運用時の復元は現行端末の有効管理者＋PIN 再認証＋時刻異常ガードを検証
    live_auth_store: AuthStore | None = None
    live_logger: AuditLogger | None = None
    actor_id = ""
    actor_name = ""

    if is_initial_setup:
        if paths.audit_db.is_file() and AuthStore(paths.audit_db).has_any_active_admin():
            return BcpRestoreResult(
                ok=False,
                message="この端末にはすでに管理者が登録されています。管理者でログインして設定画面から復元してください。",
            )
    else:
        if not has_permission(operator_role, "manage_backup"):
            raise PermissionError("BCP バックアップの復元は管理者のみ実行できます。")
        live_auth_store = AuthStore(paths.audit_db)
        live_logger = AuditLogger(paths.audit_db, policy_path=plan_policy_path, enforce_clock_guard=True)
        live_auth_res = live_auth_store.verify_pin(admin_operator_id, admin_pin, now=now_dt)
        if not live_auth_res.ok:
            target_u = live_auth_store.get_user(admin_operator_id)
            fail_status = "BLOCKED" if live_auth_res.locked_remaining_seconds > 0 else "WARN"
            live_logger.log_event(
                action="LOGIN_FAIL",
                status=fail_status,
                note=f"target_id={admin_operator_id}; context=bcp_restore_reauth",
                operator_id=admin_operator_id,
                operator_name=target_u.display_name if target_u else admin_operator_id,
                operator_role=target_u.role if target_u else "unknown",
                timestamp=now_dt,
            )
            return BcpRestoreResult(
                ok=False,
                message=live_auth_res.error or "管理者 PIN の再認証に失敗しました。",
                auth_failed=True,
            )
        if (
            live_auth_res.user is None
            or not live_auth_res.user.is_active
            or not has_permission(live_auth_res.user.role, "manage_backup")
        ):
            raise PermissionError("BCP バックアップの復元は有効な管理者アカウントのみ実行できます。")
        actor_id = live_auth_res.user.operator_id
        actor_name = live_auth_res.user.display_name

        # 稼働中端末が時刻異常中の場合は復元を拒否（先に時刻点検・校正を要求）
        try:
            live_logger.assert_clock_safe(
                now=now_dt,
                operator_id=actor_id,
                operator_name=actor_name,
                operator_role="admin",
            )
        except ClockAnomalyError as exc:
            return BcpRestoreResult(ok=False, message=str(exc))

    # ①〜④ ステージング検証（失敗時は既存 DB へ一切触れない）
    with tempfile.TemporaryDirectory(prefix="cleangate_bcp_rst_") as tmp_str:
        stage_dir = Path(tmp_str)
        try:
            (
                archive_sha256,
                manifest,
                verification,
                counts,
                _,
                _,
                local_policy,
                policy_differs,
            ) = _stage_and_verify_backup(
                path,
                passphrase,
                stage_dir,
                local_plan_policy_path=plan_policy_path,
                expected_sha256=expected_sha256,
            )
        except (CryptoArchiveError, ValueError, OSError, sqlite3.Error) as exc:
            return BcpRestoreResult(ok=False, message=str(exc))

        staged_audit = stage_dir / "db" / "audit.db"
        staged_dict = stage_dir / "db" / "dictionary.db"

        # 初期セットアップ復元（案A③）：復元元 audit.db に登録済みの有効管理者 ID・PIN を照合
        if is_initial_setup:
            staged_auth = AuthStore(staged_audit)
            staged_auth_res = staged_auth.verify_pin(admin_operator_id, admin_pin, now=now_dt)
            if not staged_auth_res.ok:
                return BcpRestoreResult(
                    ok=False,
                    message=staged_auth_res.error or "バックアップ内管理者の ID または PIN が一致しません。",
                    auth_failed=True,
                )
            if (
                staged_auth_res.user is None
                or not staged_auth_res.user.is_active
                or not has_permission(staged_auth_res.user.role, "manage_backup")
            ):
                return BcpRestoreResult(
                    ok=False,
                    message="指定されたアカウントはバックアップ内の有効な管理者ではありません。",
                    auth_failed=True,
                )
            actor_id = staged_auth_res.user.operator_id
            actor_name = staged_auth_res.user.display_name

        # 復元先端末の時計が下限（バックアップ最新ログ・作成日時・リリース日時）より過去なら安全停止
        staged_ref = AuditLogger(staged_audit, enforce_clock_guard=False).get_clock_reference_state()
        lower_candidates: list[tuple[datetime, str]] = []
        if staged_ref.trusted_latest_ts is not None:
            lower_candidates.append((staged_ref.trusted_latest_ts, "バックアップ内の最新監査記録"))
        created_dt = _parse_iso(str(manifest.get("created_at", "")))
        if created_dt is not None:
            lower_candidates.append((created_dt, "バックアップ作成日時"))
        floor_info = find_release_floor(
            usb_mounts=[],
            local_release_info=local_release_info,
        )
        if floor_info is not None:
            lower_candidates.append((floor_info.built_at, "配布パッケージ作成日時"))

        for lb_dt, lb_label in lower_candidates:
            if now_dt < lb_dt:
                return BcpRestoreResult(
                    ok=False,
                    message=(
                        f"この端末の現在時刻（{_format_iso(now_dt)}）が{lb_label}"
                        f"（{_format_iso(lb_dt)}）より過去になっています。"
                        "先に端末の時刻を合わせてから復元を実行してください。"
                    ),
                )

        # バックアップ最新ログから 30 日超進んでいる場合は、復元直後の自動ローテーションによる
        # 過去監査ログ誤消去を防ぐため BACKUP_RESTORE へ clock_untrusted=1 を付与し、
        # ログイン後の管理者時刻確認（TIME_CHECK / TIME_ADJUST）を要求する
        requires_clock_confirmation = bool(
            staged_ref.trusted_latest_ts is not None
            and (now_dt - staged_ref.trusted_latest_ts) > timedelta(days=FUTURE_JUMP_GUARD_DAYS)
        )

        # ⑤ 既存ローカル DB の自動退避（DATA/db/_pre_restore_backups/）
        pre_restore_dir: Path | None = None
        had_audit_db = paths.audit_db.is_file()
        had_dict_db = paths.dictionary_db.is_file()
        had_policy_file = plan_policy_path.is_file()
        had_seed_file = bool(local_dict_path is not None and local_dict_path.is_file())

        try:
            if had_audit_db or had_dict_db:
                stamp = now_dt.strftime("%Y%m%d_%H%M%S")
                pre_restore_dir = _unique_path(paths.pre_restore_backup_dir, f"pre_restore_{stamp}", "")
                pre_restore_dir.mkdir(parents=True, exist_ok=True)
                if had_audit_db:
                    _sqlite_online_backup(paths.audit_db, pre_restore_dir / "audit.db", finalize_delete_journal=True)
                if had_dict_db:
                    _sqlite_online_backup(
                        paths.dictionary_db,
                        pre_restore_dir / "dictionary.db",
                        finalize_delete_journal=True,
                    )
                if had_policy_file:
                    shutil.copy2(plan_policy_path, pre_restore_dir / "plan_policy.json")
        except (OSError, sqlite3.Error, ValueError) as exc:
            return BcpRestoreResult(
                ok=False,
                message=f"復元前の既存データ退避に失敗したため復元を中止しました: {exc}",
                archive_sha256=archive_sha256,
                pre_restore_backup_dir=pre_restore_dir,
            )

        # ⑤後半〜⑥ 復元適用＋BACKUP_RESTORE 追記（途中失敗時は退避先から自動ロールバック）
        policy_preserved = True
        created_policy_file = False
        created_seed_file = False

        def _rollback_live_dbs() -> None:
            if pre_restore_dir is not None:
                if had_audit_db and (pre_restore_dir / "audit.db").is_file():
                    try:
                        _sqlite_online_backup(pre_restore_dir / "audit.db", paths.audit_db)
                    except Exception:
                        pass
                if had_dict_db and (pre_restore_dir / "dictionary.db").is_file():
                    try:
                        _sqlite_online_backup(pre_restore_dir / "dictionary.db", paths.dictionary_db)
                    except Exception:
                        pass
            if created_policy_file and not had_policy_file:
                plan_policy_path.unlink(missing_ok=True)
            if created_seed_file and local_dict_path is not None and not had_seed_file:
                local_dict_path.unlink(missing_ok=True)

        try:
            _sqlite_online_backup(staged_audit, paths.audit_db)
            _sqlite_online_backup(staged_dict, paths.dictionary_db)

            # 案A②: 復元先端末に既存の plan_policy.json がある場合は上書きせず保護（未存在時のみ復元）
            staged_policy_file = stage_dir / "config" / "plan_policy.json"
            if staged_policy_file.is_file() and not had_policy_file:
                plan_policy_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(staged_policy_file, plan_policy_path)
                policy_preserved = False
                created_policy_file = True

            staged_seed_file = stage_dir / "config" / "local_dictionary.json"
            if local_dict_path is not None and staged_seed_file.is_file() and not had_seed_file:
                local_dict_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(staged_seed_file, local_dict_path)
                created_seed_file = True

            # ⑥ 復元済み audit.db のハッシュチェーン末尾へ BACKUP_RESTORE を追記し連続性を確定検証
            restored_dict = LocalDictionary(paths.dictionary_db, seed_json_path=None)
            restored_logger = AuditLogger(
                paths.audit_db,
                policy_path=plan_policy_path,
                enforce_clock_guard=False,
            )
            pre_dir_name = pre_restore_dir.name if pre_restore_dir is not None else "none"
            note_parts = [
                f"source_created_at={manifest.get('created_at', '')}",
                f"audit_rows={counts['audit_logs']}",
                f"dict_terms={counts['dictionary_terms']}",
                f"verify_ok={int(verification.ok)}",
                f"initial_setup={int(is_initial_setup)}",
                f"policy_preserved={int(policy_preserved)}",
                f"pre_restore={pre_dir_name}",
            ]
            if requires_clock_confirmation:
                note_parts.append(CLOCK_UNTRUSTED_MARKER)

            restored_logger.log_event(
                action="BACKUP_RESTORE",
                status="PASS",
                filename=path.name,
                input_sha256=archive_sha256,
                dictionary_sha256=restored_dict.dictionary_sha256,
                note="; ".join(note_parts),
                operator_id=actor_id,
                operator_name=actor_name,
                operator_role="admin",
                timestamp=now_dt,
            )
            post_verify = restored_logger.verify_chain(record_audit=False, now=now_dt)
            if not post_verify.ok:
                _rollback_live_dbs()
                return BcpRestoreResult(
                    ok=False,
                    message="復元後の監査ログ整合性確認に失敗したため、元の状態へロールバックしました。",
                    archive_sha256=archive_sha256,
                    pre_restore_backup_dir=pre_restore_dir,
                    post_verification=post_verify,
                )
        except (OSError, sqlite3.Error, ValueError) as exc:
            _rollback_live_dbs()
            return BcpRestoreResult(
                ok=False,
                message=f"復元処理中にエラーが発生したため元の状態へロールバックしました: {exc}",
                archive_sha256=archive_sha256,
                pre_restore_backup_dir=pre_restore_dir,
            )

    msg_parts = [
        f"バックアップを復元しました（監査ログ {counts['audit_logs']} 件・辞書 {counts['dictionary_terms']} 件・ハッシュチェーン連続性 PASS）。"
    ]
    if policy_preserved and policy_differs:
        msg_parts.append(f"※端末固定の保持ポリシー（{local_policy.plan}）を維持しました。")
    if requires_clock_confirmation:
        msg_parts.append(
            "※前回の記録から 30 日以上経過しているため、ログイン後に「時刻点検・校正」で現在時刻の確認（TIME_CHECK）を行ってください。"
        )

    return BcpRestoreResult(
        ok=True,
        message=" ".join(msg_parts),
        archive_sha256=archive_sha256,
        pre_restore_backup_dir=pre_restore_dir,
        restored_audit_rows=counts["audit_logs"],
        restored_dict_terms=counts["dictionary_terms"],
        policy_preserved=policy_preserved,
        plan_policy_differs=policy_differs,
        post_verification=post_verify,
        restored_actor_id=actor_id,
        restored_actor_name=actor_name,
        requires_clock_confirmation=requires_clock_confirmation,
    )


def discover_usb_bcp_backups(
    *,
    usb_mounts: Sequence[Path] | None = None,
) -> list[Path]:
    """マウント中 USB（読み取り専用含む）から .cgbackup ファイルを新しい順で自動検出する."""
    mounts = list(find_usb_mounts(require_writable=False)) if usb_mounts is None else list(usb_mounts)
    found: list[Path] = []
    seen: set[Path] = set()
    for mount in mounts:
        mount_path = Path(mount)
        for sub in (USB_BACKUP_EXPORT_DIRNAME, ""):
            search_dir = mount_path / sub if sub else mount_path
            if not search_dir.is_dir():
                continue
            try:
                entries = sorted(search_dir.iterdir(), reverse=True)
            except OSError:
                continue
            for entry in entries:
                if not entry.is_file() or entry.suffix.lower() != ".cgbackup":
                    continue
                resolved = entry.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)
                found.append(entry)
    return found
