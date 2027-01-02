"""Step D-2: 暗号化アーカイブ基盤・故障 BCP バックアップ／復元の網羅単体テスト."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import secrets
import sqlite3
import struct
import tarfile

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import pytest

from src.audit_log import CLOCK_UNTRUSTED_MARKER, JST, AuditLogger, ClockAnomalyError, load_plan_policy
from src.auth import AuthStore
import src.bcp_backup as bcp_mod
from src.bcp_backup import (
    create_bcp_backup,
    discover_usb_bcp_backups,
    inspect_bcp_backup,
    restore_bcp_backup,
)
from src.clock_guard import ClockGuard
from src.config import DataPaths
import src.crypto_archive as crypto_archive_mod
from src.crypto_archive import (
    ARCHIVE_FORMAT_VERSION,
    ARCHIVE_MAGIC,
    NONCE_BYTES,
    SALT_BYTES,
    SCRYPT_P,
    SCRYPT_R,
    CryptoArchiveError,
    _derive_key,
    compute_file_sha256,
    decrypt_archive_to_directory,
    encrypt_directory_to_archive,
    write_sha256_sidecar,
)
from src.dictionary import LocalDictionary
from src.ui_components import render_bcp_inspect_card, render_sensitive_export_warning


def _make_bcp_terminal(
    terminal_factory,
    base: Path,
    *,
    plan: str = "standard",
    retention_days: int = 1825,
    create_policy: bool = True,
) -> tuple[DataPaths, AuditLogger, AuthStore, LocalDictionary, Path, Path]:
    env = terminal_factory(
        base,
        plan=plan,
        retention_days=retention_days,
        create_policy=create_policy,
    )
    return env.paths, env.logger, env.auth, env.dictionary, env.policy_path, env.seed_path


def _craft_malicious_archive(out_path: Path, passphrase: str, tar_builder) -> Path:
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w:gz") as tf:
        tar_builder(tf)
    salt = secrets.token_bytes(SALT_BYTES)
    nonce = secrets.token_bytes(NONCE_BYTES)
    scrypt_n = crypto_archive_mod.SCRYPT_N
    key = _derive_key(passphrase, salt, n=scrypt_n, r=SCRYPT_R, p=SCRYPT_P)
    header = {
        "format_version": ARCHIVE_FORMAT_VERSION,
        "archive_type": "bcp_backup",
        "kdf": "scrypt",
        "scrypt_n": scrypt_n,
        "scrypt_r": SCRYPT_R,
        "scrypt_p": SCRYPT_P,
        "salt_hex": salt.hex(),
        "nonce_hex": nonce.hex(),
        "cipher": "AES-256-GCM",
    }
    header_bytes = json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")
    aad = ARCHIVE_MAGIC + struct.pack(">I", len(header_bytes)) + header_bytes
    ct = AESGCM(key).encrypt(nonce, tar_buf.getvalue(), aad)
    out_path.write_bytes(aad + ct)
    write_sha256_sidecar(out_path)
    return out_path


def test_crypto_archive_security_aad_tamper_type_mismatch_and_path_traversal(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "hello.txt").write_text("秘密データ", encoding="utf-8")
    archive = tmp_path / "test.cgbackup"
    pw = "Strong-Backup-Pass-2026!"

    # 1. 11 文字パスフレーズ拒否（案A①）
    with pytest.raises(CryptoArchiveError, match="12 文字以上"):
        encrypt_directory_to_archive(src, archive, "too-short11", archive_type="bcp_backup")

    enc = encrypt_directory_to_archive(src, archive, pw, archive_type="bcp_backup")
    assert enc.archive_path.is_file()
    assert enc.sha256_path.is_file()

    # 2. 誤パスフレーズ拒否
    with pytest.raises(CryptoArchiveError, match="パスフレーズ"):
        decrypt_archive_to_directory(archive, tmp_path / "out_badpw", "Wrong-Passphrase-9999!", expected_archive_type="bcp_backup")

    # 3. archive_type 取り違え拒否
    with pytest.raises(CryptoArchiveError, match="アーカイブ種別"):
        decrypt_archive_to_directory(archive, tmp_path / "out_wrongtype", pw, expected_archive_type="dict_export")

    # 4. 暗号文 1 バイト改ざん（.sha256 も悪意で再計算されたケース）→ GCM タグ検証で拒否
    tampered = tmp_path / "tampered.cgbackup"
    raw = bytearray(archive.read_bytes())
    raw[-1] ^= 0xFF
    tampered.write_bytes(bytes(raw))
    write_sha256_sidecar(tampered)
    with pytest.raises(CryptoArchiveError, match="改ざん|パスフレーズ"):
        decrypt_archive_to_directory(tampered, tmp_path / "out_tampered", pw, expected_archive_type="bcp_backup")

    # 5. パストラバーサル（../evil.txt）入り悪意アーカイブを拒否
    def _add_traversal(tf: tarfile.TarFile) -> None:
        info = tarfile.TarInfo(name="../evil.txt")
        data = b"pwn"
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))

    trav_archive = _craft_malicious_archive(tmp_path / "trav.cgbackup", pw, _add_traversal)
    with pytest.raises(CryptoArchiveError, match="不正なアーカイブ内パス"):
        decrypt_archive_to_directory(trav_archive, tmp_path / "out_trav", pw, expected_archive_type="bcp_backup")

    # 6. シンボリックリンク入り悪意アーカイブを拒否
    def _add_symlink(tf: tarfile.TarFile) -> None:
        info = tarfile.TarInfo(name="link.txt")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tf.addfile(info)

    sym_archive = _craft_malicious_archive(tmp_path / "sym.cgbackup", pw, _add_symlink)
    with pytest.raises(CryptoArchiveError, match="安全でないファイル種別"):
        decrypt_archive_to_directory(sym_archive, tmp_path / "out_sym", pw, expected_archive_type="bcp_backup")

    # 7. F-4: 重複メンバー名入り悪意アーカイブを拒否
    def _add_duplicate(tf: tarfile.TarFile) -> None:
        for body in (b"first", b"second"):
            info = tarfile.TarInfo(name="dup.txt")
            info.size = len(body)
            tf.addfile(info, io.BytesIO(body))

    dup_archive = _craft_malicious_archive(tmp_path / "dup.cgbackup", pw, _add_duplicate)
    with pytest.raises(CryptoArchiveError, match="重複パス"):
        decrypt_archive_to_directory(dup_archive, tmp_path / "out_dup", pw, expected_archive_type="bcp_backup")

    # 8. F-4: scrypt メモリ上限超過（256 MiB 超）の細工ヘッダを拒否
    dos_archive = tmp_path / "dos_scrypt.cgbackup"
    dos_header = {
        "format_version": ARCHIVE_FORMAT_VERSION,
        "archive_type": "bcp_backup",
        "kdf": "scrypt",
        "scrypt_n": 2**20,
        "scrypt_r": 16,
        "scrypt_p": 8,
        "salt_hex": "00" * SALT_BYTES,
        "nonce_hex": "00" * NONCE_BYTES,
        "cipher": "AES-256-GCM",
    }
    dos_hb = json.dumps(dos_header, sort_keys=True, separators=(",", ":")).encode("utf-8")
    dos_archive.write_bytes(ARCHIVE_MAGIC + struct.pack(">I", len(dos_hb)) + dos_hb + b"\x00" * 32)
    write_sha256_sidecar(dos_archive)
    with pytest.raises(CryptoArchiveError, match="許容範囲外"):
        decrypt_archive_to_directory(dos_archive, tmp_path / "out_dos", pw, expected_archive_type="bcp_backup")


def test_bcp_backup_and_initial_setup_restore_45days_later_with_policy_protection(
    tmp_path: Path,
    make_jst,
    terminal_factory,
) -> None:
    # 故障前端末（標準プラン 5 年）を構築
    src_paths, src_logger, src_auth, src_dict, src_policy, src_seed = _make_bcp_terminal(
        terminal_factory,
        tmp_path / "old_pc",
        plan="standard",
        retention_days=1825,
    )
    t_init = make_jst(2026, 11, 1, 9, 0)
    src_auth.create_initial_admin("admin01", "管理 太郎", "1234", now=t_init)
    src_auth.add_user("emp001", "一般 花子", "operator", "5678", actor_id="admin01", now=t_init)
    src_dict.add_term("LOCAL_ORG", "顧客育成取引先株式会社", added_by="admin01")
    src_dict.disable_term("LOCAL_FACILITY", "あおば医院")
    src_logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="report.txt",
        operator_id="emp001",
        operator_name="一般 花子",
        operator_role="operator",
        timestamp=t_init + timedelta(hours=1),
    )

    usb = tmp_path / "usb"
    usb.mkdir()
    pw = "Vault-Kept-Passphrase-2026!"

    # 一般担当者は作成不可
    with pytest.raises(PermissionError):
        create_bcp_backup(
            usb,
            src_logger,
            src_auth,
            passphrase=pw,
            admin_pin="5678",
            operator_id="emp001",
            operator_name="一般 花子",
            operator_role="operator",
            paths=src_paths,
            plan_policy_path=src_policy,
            local_dict_path=src_seed,
            now=t_init + timedelta(hours=2),
        )

    # 管理者 PIN 不一致時は拒否＋LOGIN_FAIL 記録
    bad_pin = create_bcp_backup(
        usb,
        src_logger,
        src_auth,
        passphrase=pw,
        admin_pin="9999",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        paths=src_paths,
        plan_policy_path=src_policy,
        local_dict_path=src_seed,
        now=t_init + timedelta(hours=2),
    )
    assert bad_pin.ok is False
    assert bad_pin.auth_failed is True

    # 正常 BCP バックアップ作成
    exp = create_bcp_backup(
        usb,
        src_logger,
        src_auth,
        passphrase=pw,
        admin_pin="1234",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        paths=src_paths,
        plan_policy_path=src_policy,
        local_dict_path=src_seed,
        now=t_init + timedelta(hours=2),
    )
    assert exp.ok is True
    assert exp.archive_path is not None and exp.archive_path.is_file()
    assert exp.sha256_path is not None and exp.sha256_path.is_file()
    assert len(src_logger.fetch_recent(10, action="BACKUP_EXPORT")) == 1
    assert discover_usb_bcp_backups(usb_mounts=[usb]) == [exp.archive_path]

    # 45 日後に新品代替機（管理者 0 名・既存の plan_policy.json が直販プラン設定）へ初期セットアップ復元
    new_paths, _, _, _, new_policy, new_seed = _make_bcp_terminal(
        terminal_factory,
        tmp_path / "replacement_pc",
        plan="direct",
        retention_days=7,
        create_policy=True,
    )
    t_restore = t_init + timedelta(days=45)

    # 事前検証プレビュー（プラン差異を検知）
    insp = inspect_bcp_backup(exp.archive_path, pw, local_plan_policy_path=new_policy)
    assert insp.ok is True
    assert insp.plan_policy_differs is True
    assert insp.active_admins == (("admin01", "管理 太郎"),)
    assert insp.counts is not None and insp.counts["audit_logs"] >= 1

    # 案A③: バックアップ内の一般担当者（emp001）や誤 PIN では初期復元を拒否
    bad_op = restore_bcp_backup(
        exp.archive_path,
        pw,
        admin_operator_id="emp001",
        admin_pin="5678",
        is_initial_setup=True,
        paths=new_paths,
        plan_policy_path=new_policy,
        local_dict_path=new_seed,
        local_release_info=None,
        now=t_restore,
    )
    assert bad_op.ok is False
    assert bad_op.auth_failed is True

    # 端末時刻がバックアップ時点より過去（1970 年）なら復元拒否
    bad_clock = restore_bcp_backup(
        exp.archive_path,
        pw,
        admin_operator_id="admin01",
        admin_pin="1234",
        is_initial_setup=True,
        paths=new_paths,
        plan_policy_path=new_policy,
        local_dict_path=new_seed,
        local_release_info=None,
        now=make_jst(1970, 1, 1, 9, 0),
    )
    assert bad_clock.ok is False
    assert "過去" in bad_clock.message

    # 正しいバックアップ内管理者 ID・PIN で 45 日後でも復元成功
    rst = restore_bcp_backup(
        exp.archive_path,
        pw,
        admin_operator_id="admin01",
        admin_pin="1234",
        is_initial_setup=True,
        paths=new_paths,
        plan_policy_path=new_policy,
        local_dict_path=new_seed,
        local_release_info=None,
        now=t_restore,
    )
    assert rst.ok is True
    assert rst.policy_preserved is True
    assert rst.plan_policy_differs is True
    assert rst.requires_clock_confirmation is True
    assert "保持ポリシー" in rst.message
    assert "時刻点検・校正" in rst.message
    assert rst.restored_actor_id == "admin01"
    assert rst.post_verification is not None and rst.post_verification.ok is True

    # 案A②: 代替機側の既存 plan_policy.json（direct / 7 日）は上書きされず維持されている
    assert load_plan_policy(new_policy).plan == "direct"
    assert load_plan_policy(new_policy).audit_retention_days == 7

    # 復元された辞書（育成語句＆無効化維持）・担当者・ハッシュチェーン連続性を検証
    restored_dict = LocalDictionary(new_paths.dictionary_db, seed_json_path=None)
    assert "顧客育成取引先株式会社" in restored_dict.categories["LOCAL_ORG"]
    assert "あおば医院" not in restored_dict.categories["LOCAL_FACILITY"]

    restored_logger = AuditLogger(new_paths.audit_db, policy_path=new_policy, enforce_clock_guard=True)
    assert restored_logger.verify_chain(record_audit=False).ok is True
    rst_logs = restored_logger.fetch_recent(10, action="BACKUP_RESTORE")
    assert len(rst_logs) == 1
    assert rst_logs[0]["operator_id"] == "admin01"
    assert rst_logs[0]["input_sha256"] == exp.archive_sha256
    # F-1: >30 日経過復元直後は clock_untrusted=1 が付き、初回 prune_expired_logs() が
    # clock_future_jump_guard で復元済み監査ログの即削除を防ぐこと
    assert CLOCK_UNTRUSTED_MARKER in rst_logs[0]["note"]
    prune_guard_res = restored_logger.prune_expired_logs(now=t_restore + timedelta(seconds=10))
    assert prune_guard_res.pruned_count == 0
    assert prune_guard_res.skipped_reason == "clock_future_jump_guard"

    # 管理者が時刻確認（TIME_CHECK）して初めて時計が確定する
    restored_guard = ClockGuard(restored_logger, local_release_info=None)
    assert restored_guard.evaluate(now=t_restore + timedelta(seconds=15), usb_mounts=[], record_anomaly=False).anomaly_kind == "future_jump"
    restored_guard.record_time_check(
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        note="代替機復元後の時刻確認",
        now=t_restore + timedelta(seconds=20),
        usb_mounts=[],
    )
    assert restored_guard.evaluate(now=t_restore + timedelta(seconds=30), usb_mounts=[], record_anomaly=False).ok is True

    # 復元後すでに管理者が存在するため is_initial_setup=True の再実行は拒否される
    second_init = restore_bcp_backup(
        exp.archive_path,
        pw,
        admin_operator_id="admin01",
        admin_pin="1234",
        is_initial_setup=True,
        paths=new_paths,
        plan_policy_path=new_policy,
        local_dict_path=new_seed,
        local_release_info=None,
        now=t_restore + timedelta(minutes=5),
    )
    assert second_init.ok is False

    # 未存在の plan_policy.json を持つ完全更地端末へ復元した場合はバックアップから復元される（案A②）
    blank_paths, _, _, _, blank_policy, blank_seed = _make_bcp_terminal(
        terminal_factory,
        tmp_path / "blank_pc",
        create_policy=False,
    )
    assert not blank_policy.exists()

    # 配布パッケージ作成日時（RELEASE_INFO.txt）より端末時刻が過去なら復元拒否＆更地端末は無傷
    future_release_info = tmp_path / "RELEASE_INFO_future.txt"
    future_release_info.write_text("Built At : 2026-12-26 09:00:00 +09:00\n", encoding="utf-8")
    rst_floor_blocked = restore_bcp_backup(
        exp.archive_path,
        pw,
        admin_operator_id="admin01",
        admin_pin="1234",
        is_initial_setup=True,
        paths=blank_paths,
        plan_policy_path=blank_policy,
        local_dict_path=blank_seed,
        local_release_info=future_release_info,
        now=t_restore,
    )
    assert rst_floor_blocked.ok is False
    assert "配布パッケージ作成日時" in rst_floor_blocked.message
    assert "過去" in rst_floor_blocked.message
    assert not blank_policy.exists()

    rst_blank = restore_bcp_backup(
        exp.archive_path,
        pw,
        admin_operator_id="admin01",
        admin_pin="1234",
        is_initial_setup=True,
        paths=blank_paths,
        plan_policy_path=blank_policy,
        local_dict_path=blank_seed,
        local_release_info=None,
        now=t_restore,
    )
    assert rst_blank.ok is True
    assert rst_blank.policy_preserved is False
    assert load_plan_policy(blank_policy).plan == "standard"


def test_running_terminal_restore_auto_backs_up_and_rejects_tampered_audit_db(
    tmp_path: Path,
    make_jst,
    terminal_factory,
) -> None:
    paths, logger, auth, dictionary, policy_path, seed_path = _make_bcp_terminal(
        terminal_factory,
        tmp_path / "prod_pc",
    )
    t0 = make_jst(2026, 12, 10, 9, 0)
    auth.create_initial_admin("admin01", "管理 太郎", "1234", now=t0)
    dictionary.add_term("LOCAL_ORG", "バックアップ時点の語句", added_by="admin01")
    logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="v1.txt",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        timestamp=t0 + timedelta(minutes=10),
    )

    usb = tmp_path / "usb"
    usb.mkdir()
    pw = "Production-Backup-Key-2026!"
    exp = create_bcp_backup(
        usb,
        logger,
        auth,
        passphrase=pw,
        admin_pin="1234",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        paths=paths,
        plan_policy_path=policy_path,
        local_dict_path=seed_path,
        now=t0 + timedelta(minutes=20),
    )
    assert exp.ok is True and exp.archive_path is not None

    # バックアップ後に端末へ追加されたデータ
    dictionary.add_term("LOCAL_ORG", "バックアップ後に追加された語句", added_by="admin01")

    # 1. バックアップ内の audit.db を改ざんしてマニフェスト・暗号化まで偽装したアーカイブは復元拒否＆既存 DB 無傷
    tampered_stage = tmp_path / "tampered_stage"
    decrypt_archive_to_directory(exp.archive_path, tampered_stage, pw, expected_archive_type="bcp_backup")
    with closing(sqlite3.connect(str(tampered_stage / "db" / "audit.db"))) as conn:
        conn.execute("UPDATE audit_logs SET filename = 'tampered.txt' WHERE action = 'ANONYMIZE'")
        conn.commit()
    manifest_p = tampered_stage / "backup_manifest.json"
    m_obj = json.loads(manifest_p.read_text(encoding="utf-8"))
    m_obj["files"]["db/audit.db"]["sha256"] = compute_file_sha256(tampered_stage / "db" / "audit.db")
    m_obj["files"]["db/audit.db"]["size"] = (tampered_stage / "db" / "audit.db").stat().st_size
    manifest_p.write_text(json.dumps(m_obj, ensure_ascii=False, indent=2), encoding="utf-8")

    tampered_archive = tmp_path / "tampered_audit.cgbackup"
    encrypt_directory_to_archive(tampered_stage, tampered_archive, pw, archive_type="bcp_backup")

    rst_bad = restore_bcp_backup(
        tampered_archive,
        pw,
        admin_operator_id="admin01",
        admin_pin="1234",
        is_initial_setup=False,
        operator_role="admin",
        paths=paths,
        plan_policy_path=policy_path,
        local_dict_path=seed_path,
        local_release_info=None,
        now=t0 + timedelta(hours=1),
    )
    assert rst_bad.ok is False
    assert "改ざん" in rst_bad.message
    # 既存ローカル辞書は無傷であること
    assert "バックアップ後に追加された語句" in LocalDictionary(paths.dictionary_db, seed_json_path=None).categories["LOCAL_ORG"]

    # 2. 正規バックアップで稼働中復元 → 既存ローカル DB が _pre_restore_backups へ自動退避され復元成功
    rst_ok = restore_bcp_backup(
        exp.archive_path,
        pw,
        admin_operator_id="admin01",
        admin_pin="1234",
        is_initial_setup=False,
        operator_role="admin",
        paths=paths,
        plan_policy_path=policy_path,
        local_dict_path=seed_path,
        local_release_info=None,
        now=t0 + timedelta(hours=2),
    )
    assert rst_ok.ok is True
    assert rst_ok.pre_restore_backup_dir is not None
    assert (rst_ok.pre_restore_backup_dir / "audit.db").is_file()
    assert (rst_ok.pre_restore_backup_dir / "dictionary.db").is_file()
    # 退避側には復元直前の語句が残り、ライブ側にはバックアップ時点の語句が復元されている
    assert "バックアップ後に追加された語句" in LocalDictionary(
        rst_ok.pre_restore_backup_dir / "dictionary.db", seed_json_path=None
    ).categories["LOCAL_ORG"]
    live_dict = LocalDictionary(paths.dictionary_db, seed_json_path=None)
    assert "バックアップ時点の語句" in live_dict.categories["LOCAL_ORG"]
    assert "バックアップ後に追加された語句" not in live_dict.categories["LOCAL_ORG"]

    # 3. ライブ audit.db が改ざんされていた場合はバックアップ作成自体を拒否
    with closing(sqlite3.connect(str(paths.audit_db))) as conn:
        conn.execute("UPDATE audit_logs SET note = 'hacked' WHERE id = 1")
        conn.commit()
    exp_tampered = create_bcp_backup(
        usb,
        logger,
        auth,
        passphrase=pw,
        admin_pin="1234",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        paths=paths,
        plan_policy_path=policy_path,
        local_dict_path=seed_path,
        now=t0 + timedelta(hours=3),
    )
    assert exp_tampered.ok is False
    assert "不整合" in exp_tampered.message


def test_bcp_ui_xss_escape_and_bundle_whitelist() -> None:
    warn_html = render_sensitive_export_warning("<img src=x>", "<script>alert(1)</script>")
    assert "&lt;img src=x&gt;" in warn_html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in warn_html

    card_html = render_bcp_inspect_card(
        archive_name="<b>test.cgbackup</b>",
        created_at="2026-12-25T15:00:00+09:00",
        created_by="管理 <太郎>",
        audit_rows=10,
        dict_terms=50,
        users_count=3,
        archive_sha256="a" * 64,
        plan_policy_notice="プラン差異あり",
    )
    assert "&lt;b&gt;test.cgbackup&lt;/b&gt;" in card_html
    assert "管理 &lt;太郎&gt;" in card_html
    assert "プラン差異あり" in card_html

    root = Path(__file__).resolve().parent.parent
    bundle_path = root / "scripts" / "cleangate-bundle.ps1"
    if bundle_path.is_file() or (root / ".git").exists():
        bundle_text = bundle_path.read_text(encoding="utf-8")
        assert '"tests/test_dict_transfer.py"' in bundle_text
        assert '"tests/test_bcp_backup.py"' in bundle_text


def test_bcp_restore_clock_guard_on_running_pc_and_partial_failure_rollback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    make_jst,
    terminal_factory,
) -> None:
    """F-1（稼働中未来飛び時の復元ブロック＆LOGIN_FAIL汚染防止）と F-3（2DB途中失敗時の自動ロールバック）を検証."""
    paths, logger, auth, dictionary, policy_path, seed_path = _make_bcp_terminal(
        terminal_factory,
        tmp_path / "pc",
    )
    t0 = make_jst(2026, 12, 1, 9, 0)
    auth.create_initial_admin("admin01", "管理 太郎", "1234", now=t0)
    dictionary.add_term("LOCAL_ORG", "バックアップ前語句", added_by="admin01")
    logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="f1.txt",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        timestamp=t0 + timedelta(minutes=5),
    )

    usb = tmp_path / "usb"
    usb.mkdir()
    pw = "Rollback-Guard-Pass-2026!"
    exp = create_bcp_backup(
        usb,
        logger,
        auth,
        passphrase=pw,
        admin_pin="1234",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        paths=paths,
        plan_policy_path=policy_path,
        local_dict_path=seed_path,
        now=t0 + timedelta(minutes=10),
    )
    assert exp.ok is True and exp.archive_path is not None

    # 1. F-1: 稼働中端末が 40 日未来飛び異常中に PIN 誤入力しても LOGIN_FAIL に clock_untrusted=1 が付き異常が消えず、復元もブロックされる
    t_future = t0 + timedelta(days=40)
    bad_pin = restore_bcp_backup(
        exp.archive_path,
        pw,
        admin_operator_id="admin01",
        admin_pin="9999",
        is_initial_setup=False,
        operator_role="admin",
        paths=paths,
        plan_policy_path=policy_path,
        local_dict_path=seed_path,
        local_release_info=None,
        now=t_future,
    )
    assert bad_pin.ok is False and bad_pin.auth_failed is True
    fail_rows = logger.fetch_recent(5, action="LOGIN_FAIL")
    assert CLOCK_UNTRUSTED_MARKER in fail_rows[0]["note"]
    assert ClockGuard(logger, local_release_info=None).evaluate(now=t_future, usb_mounts=[], record_anomaly=False).anomaly_kind == "future_jump"

    blocked_rst = restore_bcp_backup(
        exp.archive_path,
        pw,
        admin_operator_id="admin01",
        admin_pin="1234",
        is_initial_setup=False,
        operator_role="admin",
        paths=paths,
        plan_policy_path=policy_path,
        local_dict_path=seed_path,
        local_release_info=None,
        now=t_future,
    )
    assert blocked_rst.ok is False
    assert "30 日" in blocked_rst.message or "経過" in blocked_rst.message

    # 2. F-3: audit.db 置換後の dictionary.db 置換で例外が起きた場合、audit.db が pre_restore_dir から自動ロールバックされる
    dictionary.add_term("LOCAL_ORG", "退避で守るべき最新語句", added_by="admin01")
    logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="keep_me.txt",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        timestamp=t0 + timedelta(hours=1),
    )
    real_backup = bcp_mod._sqlite_online_backup
    dict_write_attempts = {"n": 0}

    def _flaky_backup(src_db: Path, dst_db: Path, *, finalize_delete_journal: bool = False) -> None:
        if Path(dst_db) == paths.dictionary_db and dict_write_attempts["n"] == 0:
            dict_write_attempts["n"] += 1
            raise OSError("simulated disk full during dictionary.db restore")
        real_backup(src_db, dst_db, finalize_delete_journal=finalize_delete_journal)

    monkeypatch.setattr(bcp_mod, "_sqlite_online_backup", _flaky_backup)
    failed_rst = restore_bcp_backup(
        exp.archive_path,
        pw,
        admin_operator_id="admin01",
        admin_pin="1234",
        is_initial_setup=False,
        operator_role="admin",
        paths=paths,
        plan_policy_path=policy_path,
        local_dict_path=seed_path,
        local_release_info=None,
        now=t0 + timedelta(hours=2),
    )
    assert failed_rst.ok is False
    assert "ロールバック" in failed_rst.message
    # ロールバックにより、元の keep_me.txt 監査ログと最新語句の両方が完全に維持されていること
    assert any(r["filename"] == "keep_me.txt" for r in logger.fetch_recent(20, action="ANONYMIZE"))
    assert "退避で守るべき最新語句" in LocalDictionary(paths.dictionary_db, seed_json_path=None).categories["LOCAL_ORG"]


def test_bcp_backup_preserves_recheck_exclusions_and_restores_legacy_db(
    tmp_path: Path,
    make_jst,
    terminal_factory,
) -> None:
    """BCP バックアップ／復元で recheck_exclusions が引き継がれ、旧スキーマ DB も互換復元できることを検証."""
    from src.rechecker import recheck_anonymized_text

    src_paths, src_logger, src_auth, src_dict, src_policy, src_seed = _make_bcp_terminal(
        terminal_factory,
        tmp_path / "bcp_excl_src",
    )
    t0 = make_jst(2026, 12, 15, 10, 0)
    src_auth.create_initial_admin("admin01", "管理 太郎", "1234", now=t0)
    assert src_dict.add_recheck_exclusion("同様", added_by="admin01") is True
    assert src_dict.add_recheck_exclusion("仕様", added_by="admin01") is True
    assert src_dict.disable_recheck_exclusion("仕様", operator_id="admin01") is True

    usb = tmp_path / "usb_excl"
    usb.mkdir()
    pw = "Bcp-Exclusions-Key-2026!"
    exp = create_bcp_backup(
        usb,
        src_logger,
        src_auth,
        passphrase=pw,
        admin_pin="1234",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        paths=src_paths,
        plan_policy_path=src_policy,
        local_dict_path=src_seed,
        now=t0 + timedelta(minutes=5),
    )
    assert exp.ok is True and exp.archive_path is not None

    # 1. 新規端末へ復元すると有効・無効の双方の除外状態が忠実に復元されること
    dst_paths, _, _, _, dst_policy, dst_seed = _make_bcp_terminal(
        terminal_factory,
        tmp_path / "bcp_excl_dst",
    )
    rst = restore_bcp_backup(
        exp.archive_path,
        pw,
        admin_operator_id="admin01",
        admin_pin="1234",
        is_initial_setup=True,
        paths=dst_paths,
        plan_policy_path=dst_policy,
        local_dict_path=dst_seed,
        local_release_info=None,
        now=t0 + timedelta(hours=1),
    )
    assert rst.ok is True
    restored_dict = LocalDictionary(dst_paths.dictionary_db, seed_json_path=None)
    assert restored_dict.recheck_exclusion_terms == frozenset({"同様"})
    rows = {r["term"]: r["is_active"] for r in restored_dict.list_recheck_exclusions(include_inactive=True)}
    assert rows == {"同様": 1, "仕様": 0}
    warns = [w.matched_text for w in recheck_anonymized_text("前回と同様の仕様です。", restored_dict)]
    assert "同様" not in warns and "仕様" in warns

    # 2. 旧版バックアップ（dictionary.db に recheck_exclusions テーブルが存在しない）も互換復元できること
    legacy_stage = tmp_path / "legacy_stage"
    decrypt_archive_to_directory(exp.archive_path, legacy_stage, pw, expected_archive_type="bcp_backup")
    with closing(sqlite3.connect(str(legacy_stage / "db" / "dictionary.db"))) as conn:
        conn.execute("DROP TABLE recheck_exclusions")
        conn.commit()
    manifest_p = legacy_stage / "backup_manifest.json"
    m_obj = json.loads(manifest_p.read_text(encoding="utf-8"))
    m_obj["files"]["db/dictionary.db"]["sha256"] = compute_file_sha256(legacy_stage / "db" / "dictionary.db")
    m_obj["files"]["db/dictionary.db"]["size"] = (legacy_stage / "db" / "dictionary.db").stat().st_size
    manifest_p.write_text(json.dumps(m_obj, ensure_ascii=False, indent=2), encoding="utf-8")

    legacy_archive = tmp_path / "legacy_no_excl.cgbackup"
    encrypt_directory_to_archive(legacy_stage, legacy_archive, pw, archive_type="bcp_backup")

    legacy_dst, _, _, _, legacy_policy, legacy_seed = _make_bcp_terminal(
        terminal_factory,
        tmp_path / "bcp_legacy_dst",
    )
    insp_legacy = inspect_bcp_backup(legacy_archive, pw, local_plan_policy_path=legacy_policy)
    assert insp_legacy.ok is True
    rst_legacy = restore_bcp_backup(
        legacy_archive,
        pw,
        admin_operator_id="admin01",
        admin_pin="1234",
        is_initial_setup=True,
        paths=legacy_dst,
        plan_policy_path=legacy_policy,
        local_dict_path=legacy_seed,
        local_release_info=None,
        now=t0 + timedelta(hours=2),
    )
    assert rst_legacy.ok is True
    assert LocalDictionary(legacy_dst.dictionary_db, seed_json_path=None).recheck_exclusion_terms == frozenset()

