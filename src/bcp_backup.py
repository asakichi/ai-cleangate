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
    load_plan_policy,
)
from src.auth import AuthStore, has_permission, verify_admin_reauth
from src.clock_guard import find_release_floor
from src.common import format_iso, iter_usb_candidate_files, now_jst, parse_iso, unique_path
from src.config import (
    APP_VERSION,
    DEFAULT_PATHS,
    LOCAL_DICT_PATH,
    LOCAL_RELEASE_INFO_PATH,
    PLAN_POLICY_PATH,
    USB_BACKUP_EXPORT_DIRNAME,
    DataPaths,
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


@dataclass(frozen=True)
class _StagedBackupContext:
    """復元ステップ ①〜④（検証済みステージング領域）の構造化コンテキスト."""

    archive_sha256: str
    manifest: dict[str, Any]
    verification: AuditVerificationResult
    counts: dict[str, int]
    active_admins: tuple[tuple[str, str], ...]
    restored_trusted_latest_iso: str
    local_policy: PlanPolicy
    plan_policy_differs: bool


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


def _connect_readonly(db_path: Path) -> sqlite3.Connection:
    """ステージング DB 検証用の読み取り専用 SQLite 接続を開く（不要な WAL/SHM 生成を防止）."""
    uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=5.0)


def _verify_required_tables(db_path: Path, required_tables: tuple[str, ...]) -> None:
    """復元前ステージング DB に必須テーブルが存在することを読み取り専用で事前検証する."""
    with closing(_connect_readonly(db_path)) as conn:
        existing = {
            str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    missing = [t for t in required_tables if t not in existing]
    if missing:
        raise ValueError(
            f"バックアップ内 DB（{Path(db_path).name}）に必須テーブルが不足しています: {', '.join(missing)}"
        )


def _verify_sqlite_integrity(db_path: Path) -> None:
    with closing(_connect_readonly(db_path)) as conn:
        row = conn.execute("PRAGMA integrity_check;").fetchone()
    if row is None or str(row[0]).strip().lower() != "ok":
        raise ValueError(f"SQLite データベース整合性検査に失敗しました: {Path(db_path).name}")


def _collect_db_counts(audit_db: Path, dict_db: Path) -> dict[str, int]:
    counts: dict[str, int] = {
        "users": 0,
        "active_admins": 0,
        "audit_logs": 0,
        "dictionary_terms": 0,
        "active_dictionary_terms": 0,
        "dictionary_packs": 0,
    }
    with closing(_connect_readonly(audit_db)) as aconn:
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

    with closing(_connect_readonly(dict_db)) as dconn:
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


@dataclass(frozen=True)
class _LiveDbSnapshot:
    """バックアップ作成時のオンラインスナップショット検証結果."""

    verification: AuditVerificationResult
    dictionary_sha256: str
    counts: dict[str, int]


@dataclass(frozen=True)
class _PreRestoreSnapshot:
    """復元前の既存ローカル DB・設定ファイルの退避状態."""

    pre_restore_dir: Path | None
    had_audit_db: bool
    had_dict_db: bool
    had_policy_file: bool
    had_seed_file: bool


def _snapshot_and_verify_live_dbs(
    paths: DataPaths,
    stage_dir: Path,
    *,
    plan_policy_path: Path,
    now_dt: datetime,
) -> tuple[_LiveDbSnapshot | None, BcpExportResult | None]:
    """稼働中 2DB のオンラインスナップショット取得・ハッシュチェーン検証・DELETE ジャーナル確定を行う."""
    staged_audit = stage_dir / "db" / "audit.db"
    staged_dict = stage_dir / "db" / "dictionary.db"

    _sqlite_online_backup(paths.audit_db, staged_audit)
    _sqlite_online_backup(paths.dictionary_db, staged_dict)

    snap_logger = AuditLogger(staged_audit, policy_path=plan_policy_path, enforce_clock_guard=False)
    verification = snap_logger.verify_chain(record_audit=False, now=now_dt)
    if not verification.ok:
        return None, BcpExportResult(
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
    return _LiveDbSnapshot(
        verification=verification,
        dictionary_sha256=dict_sha256,
        counts=counts,
    ), None


def _stage_config_files(
    stage_dir: Path,
    *,
    plan_policy_path: Path,
    local_dict_path: Path | None,
) -> dict[str, Any] | None:
    """保持ポリシー・初期辞書シード設定をステージング領域へ同梱し、読み込んだポリシー辞書を返す."""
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

    return staged_policy_obj


def _write_backup_manifest(
    stage_dir: Path,
    *,
    now_dt: datetime,
    actor_id: str,
    actor_name: str,
    plan_policy_path: Path,
    staged_policy_obj: dict[str, Any] | None,
    snapshot: _LiveDbSnapshot,
) -> dict[str, Any]:
    """同梱全ファイルの SHA-256・サイズを記録した backup_manifest.json を書き出す."""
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
    verification = snapshot.verification
    manifest = {
        "format_version": MANIFEST_FORMAT_VERSION,
        "app_version": APP_VERSION,
        "created_at": format_iso(now_dt),
        "created_by_id": actor_id,
        "created_by_name": actor_name,
        "plan_policy": staged_policy_obj
        or {
            "plan": policy_info.plan,
            "audit_retention_days": policy_info.audit_retention_days,
            "description": policy_info.description,
        },
        "counts": snapshot.counts,
        "dictionary_sha256": snapshot.dictionary_sha256,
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
    return manifest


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

    now_dt = now_jst(now)

    # 1. 管理者 PIN 再認証 ＋ DB 実ロール再検証
    reauth = verify_admin_reauth(
        auth_store,
        logger,
        operator_id=operator_id,
        admin_pin=admin_pin,
        required_permission="manage_backup",
        context="bcp_export_reauth",
        operator_name=operator_name,
        operator_role=operator_role,
        now=now_dt,
        permission_error_message="BCP バックアップの作成は有効な管理者アカウントのみ実行できます。",
    )
    if not reauth.ok or reauth.user is None:
        return BcpExportResult(
            ok=False,
            message=reauth.error,
            auth_failed=True,
        )
    authed_user = reauth.user

    # 2. 時刻異常ガード
    logger.assert_clock_safe(
        now=now_dt,
        operator_id=authed_user.operator_id,
        operator_name=authed_user.display_name,
        operator_role=authed_user.role,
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

        # 3. オンラインスナップショット取得・検証・設定同梱・マニフェスト生成
        snapshot, snap_err = _snapshot_and_verify_live_dbs(
            paths,
            stage_dir,
            plan_policy_path=plan_policy_path,
            now_dt=now_dt,
        )
        if snap_err is not None or snapshot is None:
            assert snap_err is not None
            return snap_err

        staged_policy_obj = _stage_config_files(
            stage_dir,
            plan_policy_path=plan_policy_path,
            local_dict_path=local_dict_path,
        )
        _write_backup_manifest(
            stage_dir,
            now_dt=now_dt,
            actor_id=authed_user.operator_id,
            actor_name=authed_user.display_name,
            plan_policy_path=plan_policy_path,
            staged_policy_obj=staged_policy_obj,
            snapshot=snapshot,
        )

        # 4. USB:/バックアップ_出力/ へ AES-256-GCM 暗号化アーカイブ＋.sha256 を出力
        dest_dir = Path(usb_mount) / USB_BACKUP_EXPORT_DIRNAME
        dest_dir.mkdir(parents=True, exist_ok=True)
        stamp = now_dt.strftime("%Y%m%d_%H%M%S")
        archive_target = unique_path(dest_dir, f"cleangate_backup_{stamp}", ".cgbackup")
        enc_res = encrypt_directory_to_archive(
            stage_dir,
            archive_target,
            passphrase,
            archive_type="bcp_backup",
        )

    counts = snapshot.counts
    verification = snapshot.verification
    dict_sha256 = snapshot.dictionary_sha256

    # 5. ライブ audit.db へ BACKUP_EXPORT を追記記録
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
        operator_id=authed_user.operator_id,
        operator_name=authed_user.display_name,
        operator_role=authed_user.role,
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
) -> _StagedBackupContext:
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

    manifest_version = manifest.get("format_version")
    if isinstance(manifest_version, bool) or not isinstance(manifest_version, int) or manifest_version != MANIFEST_FORMAT_VERSION:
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
        exp_sha_raw = meta.get("sha256")
        exp_size = meta.get("size")
        if not isinstance(exp_sha_raw, str) or isinstance(exp_size, bool) or not isinstance(exp_size, int) or exp_size < 0:
            raise ValueError(f"マニフェスト記載のメタ情報が不正です: {rel}")
        exp_sha = exp_sha_raw.strip().lower()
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
    ref_iso = format_iso(ref_state.trusted_latest_ts) if ref_state.trusted_latest_ts is not None else ""

    local_policy = load_plan_policy(local_plan_policy_path)
    backup_policy = manifest.get("plan_policy") if isinstance(manifest.get("plan_policy"), dict) else {}
    backup_retention_raw = backup_policy.get("audit_retention_days", local_policy.audit_retention_days)
    if isinstance(backup_retention_raw, bool) or not isinstance(backup_retention_raw, int):
        backup_retention_days = -1
    else:
        backup_retention_days = backup_retention_raw
    policy_differs = bool(
        local_plan_policy_path.is_file()
        and backup_policy
        and (
            str(backup_policy.get("plan", "")) != local_policy.plan
            or backup_retention_days != local_policy.audit_retention_days
        )
    )

    return _StagedBackupContext(
        archive_sha256=archive_sha256,
        manifest=manifest,
        verification=verification,
        counts=counts,
        active_admins=active_admins,
        restored_trusted_latest_iso=ref_iso,
        local_policy=local_policy,
        plan_policy_differs=policy_differs,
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
            staged = _stage_and_verify_backup(
                path,
                passphrase,
                stage_dir,
                local_plan_policy_path=local_plan_policy_path,
                expected_sha256=expected_sha256,
            )
    except (CryptoArchiveError, ValueError, TypeError, OSError, sqlite3.Error) as exc:
        return BcpInspectResult(ok=False, message=str(exc), archive_path=path)

    manifest = staged.manifest
    return BcpInspectResult(
        ok=True,
        message="整合性検証 PASS（.sha256・復号・マニフェスト・監査ログハッシュチェーン 改ざん 0 件）",
        archive_path=path,
        archive_sha256=staged.archive_sha256,
        created_at=str(manifest.get("created_at", "")),
        created_by_id=str(manifest.get("created_by_id", "")),
        created_by_name=str(manifest.get("created_by_name", "")),
        app_version=str(manifest.get("app_version", "")),
        counts=staged.counts,
        dictionary_sha256=str(manifest.get("dictionary_sha256", "")),
        verification=staged.verification,
        active_admins=staged.active_admins,
        backup_plan_policy=manifest.get("plan_policy") if isinstance(manifest.get("plan_policy"), dict) else None,
        local_plan_policy=staged.local_policy,
        plan_policy_differs=staged.plan_policy_differs,
        restored_trusted_latest_iso=staged.restored_trusted_latest_iso,
    )


def _authenticate_restore_actor(
    *,
    is_initial_setup: bool,
    paths: DataPaths,
    plan_policy_path: Path,
    operator_role: str,
    admin_operator_id: str,
    admin_pin: str,
    now_dt: datetime,
    staged_audit: Path | None = None,
) -> tuple[tuple[str, str] | None, BcpRestoreResult | None]:
    """復元実行管理者の認証・権限・（稼働中端末時は）時刻安全性を検証する."""
    if staged_audit is not None:
        # 初期セットアップ復元（案A③）：復元元 audit.db に登録済みの有効管理者 ID・PIN を照合
        staged_auth = AuthStore(staged_audit)
        staged_auth_res = staged_auth.verify_pin(admin_operator_id, admin_pin, now=now_dt)
        if not staged_auth_res.ok:
            return None, BcpRestoreResult(
                ok=False,
                message=staged_auth_res.error or "バックアップ内管理者の ID または PIN が一致しません。",
                auth_failed=True,
            )
        if (
            staged_auth_res.user is None
            or not staged_auth_res.user.is_active
            or not has_permission(staged_auth_res.user.role, "manage_backup")
        ):
            return None, BcpRestoreResult(
                ok=False,
                message="指定されたアカウントはバックアップ内の有効な管理者ではありません。",
                auth_failed=True,
            )
        return (staged_auth_res.user.operator_id, staged_auth_res.user.display_name), None

    if is_initial_setup:
        if paths.audit_db.is_file() and AuthStore(paths.audit_db).has_any_active_admin():
            return None, BcpRestoreResult(
                ok=False,
                message="この端末にはすでに管理者が登録されています。管理者でログインして設定画面から復元してください。",
            )
        return ("", ""), None

    if not has_permission(operator_role, "manage_backup"):
        raise PermissionError("BCP バックアップの復元は管理者のみ実行できます。")

    live_auth_store = AuthStore(paths.audit_db)
    live_logger = AuditLogger(paths.audit_db, policy_path=plan_policy_path, enforce_clock_guard=True)
    reauth = verify_admin_reauth(
        live_auth_store,
        live_logger,
        operator_id=admin_operator_id,
        admin_pin=admin_pin,
        required_permission="manage_backup",
        context="bcp_restore_reauth",
        now=now_dt,
        permission_error_message="BCP バックアップの復元は有効な管理者アカウントのみ実行できます。",
    )
    if not reauth.ok or reauth.user is None:
        return None, BcpRestoreResult(
            ok=False,
            message=reauth.error,
            auth_failed=True,
        )

    actor_id = reauth.user.operator_id
    actor_name = reauth.user.display_name
    try:
        live_logger.assert_clock_safe(
            now=now_dt,
            operator_id=actor_id,
            operator_name=actor_name,
            operator_role="admin",
        )
    except ClockAnomalyError as exc:
        return None, BcpRestoreResult(ok=False, message=str(exc))

    return (actor_id, actor_name), None


def _verify_restore_clock_bounds(
    staged_audit: Path,
    manifest: dict[str, Any],
    *,
    now_dt: datetime,
    local_release_info: Path | None,
    restored_trusted_latest_iso: str | None = None,
) -> tuple[bool, BcpRestoreResult | None]:
    """復元先端末時刻の下限違反チェックおよび 30 日超経過時の時刻確認要否を判定する."""
    if restored_trusted_latest_iso is None:
        trusted_latest_ts = AuditLogger(staged_audit, enforce_clock_guard=False).get_clock_reference_state().trusted_latest_ts
    elif restored_trusted_latest_iso == "":
        trusted_latest_ts = None
    else:
        trusted_latest_ts = parse_iso(restored_trusted_latest_iso)
        if trusted_latest_ts is None:
            trusted_latest_ts = AuditLogger(staged_audit, enforce_clock_guard=False).get_clock_reference_state().trusted_latest_ts
    lower_candidates: list[tuple[datetime, str]] = []
    if trusted_latest_ts is not None:
        lower_candidates.append((trusted_latest_ts, "バックアップ内の最新監査記録"))
    created_dt = parse_iso(str(manifest.get("created_at", "")))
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
            return False, BcpRestoreResult(
                ok=False,
                message=(
                    f"この端末の現在時刻（{format_iso(now_dt)}）が{lb_label}"
                    f"（{format_iso(lb_dt)}）より過去になっています。"
                    "先に端末の時刻を合わせてから復元を実行してください。"
                ),
            )

    requires_clock_confirmation = bool(
        trusted_latest_ts is not None
        and (now_dt - trusted_latest_ts) > timedelta(days=FUTURE_JUMP_GUARD_DAYS)
    )
    return requires_clock_confirmation, None


def _backup_existing_local_dbs(
    paths: DataPaths,
    *,
    plan_policy_path: Path,
    local_dict_path: Path | None,
    now_dt: datetime,
    archive_sha256: str,
) -> tuple[_PreRestoreSnapshot | None, BcpRestoreResult | None]:
    """復元前の既存ローカル DB および plan_policy.json を _pre_restore_backups/ へ自動退避する."""
    pre_restore_dir: Path | None = None
    had_audit_db = paths.audit_db.is_file()
    had_dict_db = paths.dictionary_db.is_file()
    had_policy_file = plan_policy_path.is_file()
    had_seed_file = bool(local_dict_path is not None and local_dict_path.is_file())

    try:
        if had_audit_db or had_dict_db:
            stamp = now_dt.strftime("%Y%m%d_%H%M%S")
            pre_restore_dir = unique_path(paths.pre_restore_backup_dir, f"pre_restore_{stamp}", "")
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
        return None, BcpRestoreResult(
            ok=False,
            message=f"復元前の既存データ退避に失敗したため復元を中止しました: {exc}",
            archive_sha256=archive_sha256,
            pre_restore_backup_dir=pre_restore_dir,
        )

    return _PreRestoreSnapshot(
        pre_restore_dir=pre_restore_dir,
        had_audit_db=had_audit_db,
        had_dict_db=had_dict_db,
        had_policy_file=had_policy_file,
        had_seed_file=had_seed_file,
    ), None


def _apply_restored_state(
    *,
    stage_dir: Path,
    staged: _StagedBackupContext,
    paths: DataPaths,
    plan_policy_path: Path,
    local_dict_path: Path | None,
    pre_snapshot: _PreRestoreSnapshot,
    is_initial_setup: bool,
    actor_id: str,
    actor_name: str,
    requires_clock_confirmation: bool,
    archive_name: str,
    now_dt: datetime,
) -> tuple[bool, AuditVerificationResult | None, BcpRestoreResult | None]:
    """2DB 復元・未存在設定の補完・BACKUP_RESTORE 追記・復元後検証を実行し、失敗時は自動ロールバックする."""
    staged_audit = stage_dir / "db" / "audit.db"
    staged_dict = stage_dir / "db" / "dictionary.db"
    pre_restore_dir = pre_snapshot.pre_restore_dir
    archive_sha256 = staged.archive_sha256

    policy_preserved = True
    created_policy_file = False
    created_seed_file = False

    def _rollback_live_dbs() -> list[str]:
        rollback_errors: list[str] = []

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
                    _sqlite_online_backup(pre_restore_dir / "audit.db", paths.audit_db)
                except (OSError, sqlite3.Error, ValueError) as rb_exc:
                    rollback_errors.append(f"audit.db 復元失敗: {rb_exc}")
        else:
            # 初期セットアップ復元など元々 audit.db がなかった場合は途中作成物を完全撤去（端末ブリック防止）
            _remove_sqlite_with_sidecars(paths.audit_db, "audit.db")

        if pre_snapshot.had_dict_db:
            if pre_restore_dir is not None and (pre_restore_dir / "dictionary.db").is_file():
                try:
                    _sqlite_online_backup(pre_restore_dir / "dictionary.db", paths.dictionary_db)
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

    def _format_rollback_notice(rb_errors: list[str]) -> str:
        if not rb_errors:
            return ""
        dir_hint = str(pre_restore_dir) if pre_restore_dir is not None else "退避先なし"
        return f"（※自動ロールバック中に一部エラーが発生しました: {'; '.join(rb_errors)} / 退避先: {dir_hint}）"

    try:
        _sqlite_online_backup(staged_audit, paths.audit_db)
        _sqlite_online_backup(staged_dict, paths.dictionary_db)

        # 案A②: 復元先端末に既存の plan_policy.json がある場合は上書きせず保護（未存在時のみ復元）
        staged_policy_file = stage_dir / "config" / "plan_policy.json"
        if staged_policy_file.is_file() and not pre_snapshot.had_policy_file:
            plan_policy_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(staged_policy_file, plan_policy_path)
            policy_preserved = False
            created_policy_file = True

        staged_seed_file = stage_dir / "config" / "local_dictionary.json"
        if local_dict_path is not None and staged_seed_file.is_file() and not pre_snapshot.had_seed_file:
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
            f"source_created_at={staged.manifest.get('created_at', '')}",
            f"audit_rows={staged.counts['audit_logs']}",
            f"dict_terms={staged.counts['dictionary_terms']}",
            f"verify_ok={int(staged.verification.ok)}",
            f"initial_setup={int(is_initial_setup)}",
            f"policy_preserved={int(policy_preserved)}",
            f"pre_restore={pre_dir_name}",
        ]
        if requires_clock_confirmation:
            note_parts.append(CLOCK_UNTRUSTED_MARKER)

        restored_logger.log_event(
            action="BACKUP_RESTORE",
            status="PASS",
            filename=archive_name,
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
            rb_errors = _rollback_live_dbs()
            return policy_preserved, post_verify, BcpRestoreResult(
                ok=False,
                message=(
                    "復元後の監査ログ整合性確認に失敗したため、元の状態へロールバックしました。"
                    + _format_rollback_notice(rb_errors)
                ),
                archive_sha256=archive_sha256,
                pre_restore_backup_dir=pre_restore_dir,
                post_verification=post_verify,
            )
    except (OSError, sqlite3.Error, ValueError) as exc:
        rb_errors = _rollback_live_dbs()
        return policy_preserved, None, BcpRestoreResult(
            ok=False,
            message=(
                f"復元処理中にエラーが発生したため元の状態へロールバックしました: {exc}"
                + _format_rollback_notice(rb_errors)
            ),
            archive_sha256=archive_sha256,
            pre_restore_backup_dir=pre_restore_dir,
        )

    return policy_preserved, post_verify, None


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
    now_dt = now_jst(now)
    path = Path(archive_path)
    paths.ensure_dirs()

    # 事前認証（稼働中端末時は現行管理者 PIN 再認証＋時刻ガード、初期セットアップ時は既存管理者不在確認）
    actor_pair, auth_err = _authenticate_restore_actor(
        is_initial_setup=is_initial_setup,
        paths=paths,
        plan_policy_path=plan_policy_path,
        operator_role=operator_role,
        admin_operator_id=admin_operator_id,
        admin_pin=admin_pin,
        now_dt=now_dt,
    )
    if auth_err is not None or actor_pair is None:
        assert auth_err is not None
        return auth_err
    actor_id, actor_name = actor_pair

    # ①〜④ ステージング検証（失敗時は既存 DB へ一切触れない）
    with tempfile.TemporaryDirectory(prefix="cleangate_bcp_rst_") as tmp_str:
        stage_dir = Path(tmp_str)
        try:
            staged = _stage_and_verify_backup(
                path,
                passphrase,
                stage_dir,
                local_plan_policy_path=plan_policy_path,
                expected_sha256=expected_sha256,
            )
        except (CryptoArchiveError, ValueError, TypeError, OSError, sqlite3.Error) as exc:
            return BcpRestoreResult(ok=False, message=str(exc))

        staged_audit = stage_dir / "db" / "audit.db"
        if is_initial_setup:
            staged_actor, staged_auth_err = _authenticate_restore_actor(
                is_initial_setup=True,
                paths=paths,
                plan_policy_path=plan_policy_path,
                operator_role=operator_role,
                admin_operator_id=admin_operator_id,
                admin_pin=admin_pin,
                now_dt=now_dt,
                staged_audit=staged_audit,
            )
            if staged_auth_err is not None or staged_actor is None:
                assert staged_auth_err is not None
                return staged_auth_err
            actor_id, actor_name = staged_actor

        requires_clock_confirmation, clock_err = _verify_restore_clock_bounds(
            staged_audit,
            staged.manifest,
            now_dt=now_dt,
            local_release_info=local_release_info,
            restored_trusted_latest_iso=staged.restored_trusted_latest_iso,
        )
        if clock_err is not None:
            return clock_err

        # ⑤ 既存ローカル DB の自動退避
        pre_snapshot, pre_err = _backup_existing_local_dbs(
            paths,
            plan_policy_path=plan_policy_path,
            local_dict_path=local_dict_path,
            now_dt=now_dt,
            archive_sha256=staged.archive_sha256,
        )
        if pre_err is not None or pre_snapshot is None:
            assert pre_err is not None
            return pre_err

        # ⑤後半〜⑥ 復元適用＋BACKUP_RESTORE 追記＋連続性検証（失敗時は自動ロールバック）
        policy_preserved, post_verify, apply_err = _apply_restored_state(
            stage_dir=stage_dir,
            staged=staged,
            paths=paths,
            plan_policy_path=plan_policy_path,
            local_dict_path=local_dict_path,
            pre_snapshot=pre_snapshot,
            is_initial_setup=is_initial_setup,
            actor_id=actor_id,
            actor_name=actor_name,
            requires_clock_confirmation=requires_clock_confirmation,
            archive_name=path.name,
            now_dt=now_dt,
        )
        if apply_err is not None:
            return apply_err

    msg_parts = [
        f"バックアップを復元しました（監査ログ {staged.counts['audit_logs']} 件・辞書 {staged.counts['dictionary_terms']} 件・ハッシュチェーン連続性 PASS）。"
    ]
    if policy_preserved and staged.plan_policy_differs:
        msg_parts.append(f"※端末固定の保持ポリシー（{staged.local_policy.plan}）を維持しました。")
    if requires_clock_confirmation:
        msg_parts.append(
            "※前回の記録から 30 日以上経過しているため、ログイン後に「時刻点検・校正」で現在時刻の確認（TIME_CHECK）を行ってください。"
        )

    return BcpRestoreResult(
        ok=True,
        message=" ".join(msg_parts),
        archive_sha256=staged.archive_sha256,
        pre_restore_backup_dir=pre_snapshot.pre_restore_dir,
        restored_audit_rows=staged.counts["audit_logs"],
        restored_dict_terms=staged.counts["dictionary_terms"],
        policy_preserved=policy_preserved,
        plan_policy_differs=staged.plan_policy_differs,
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
    return iter_usb_candidate_files(
        subdirs=(USB_BACKUP_EXPORT_DIRNAME, ""),
        suffixes={".cgbackup"},
        usb_mounts=usb_mounts,
        reverse=True,
    )
