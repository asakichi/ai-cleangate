"""Phase 1 ハードニング修正（CRIT-01〜CRIT-15）の決定論的回帰テスト."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import importlib.util
import json
from pathlib import Path
import platform
import random
import re
import socket
import subprocess
import sys
import types
from unittest.mock import patch

import pytest

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import CLOCK_UNTRUSTED_MARKER, AuditLogger, sanitize_audit_note_value
from src.auth import AuthStore
from src.bcp_backup import (
    create_bcp_backup,
    inspect_bcp_backup,
    restore_bcp_backup,
)
from src.clock_guard import ClockGuard
from src.common import JST, write_utf8_lf
from src.config import DataPaths
from src.crypto_archive import (
    ARCHIVE_MAGIC,
    CryptoArchiveError,
    decrypt_archive_to_directory,
    encrypt_directory_to_archive,
    write_sha256_sidecar,
)
from src.network_status import _check_linux_status, _check_windows_status, check_network_status
from src.pipeline import (
    approve_to_clean,
    discard_pending_items,
    finalize_and_collect_downloads,
    finalize_and_export_to_usb,
    ingest_uploaded_file,
    list_pending_reviews,
    quarantine_item,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _extract_python_heredoc(script_text: str, func_name: str) -> str:
    m_fn = re.search(rf"^{re.escape(func_name)}\(\)\s*\{{", script_text, flags=re.MULTILINE)
    assert m_fn is not None, f"Function not found: {func_name}"
    tail = script_text[m_fn.end() :]
    m_py = re.search(r"<<\s*'PYEOF'\n(.*?)\nPYEOF\b", tail, flags=re.DOTALL)
    assert m_py is not None, f"PYEOF heredoc not found in {func_name}"
    return m_py.group(1)


def _find_usable_bash() -> str | None:
    candidates: list[str] = []
    if platform.system().lower() == "windows":
        candidates.extend(
            [
                r"C:\Program Files\Git\bin\bash.exe",
                r"C:\Program Files\Git\usr\bin\bash.exe",
            ]
        )
    else:
        candidates.append("bash")
    for cand in candidates:
        try:
            p = subprocess.run([cand, "-c", "echo ok"], capture_output=True, text=True, timeout=5)
            if p.returncode == 0 and "ok" in p.stdout:
                return cand
        except (OSError, subprocess.SubprocessError):
            continue
    return None


# ==============================================================================
# CRIT-01: 監査ログ確定前のローカル一時データ・USB 元ファイル削除防止
# ==============================================================================
def test_crit01_log_event_failure_preserves_local_and_usb_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """log_event が失敗した場合、出力物は巻き戻されローカル一時資産と USB 元ファイルが保全されること."""
    paths = DataPaths(root=tmp_path / "DATA")
    paths.ensure_dirs()
    dict_db = tmp_path / "dictionary.db"
    anon = JapaneseAnonymizer(dict_db, use_presidio=False, seed_json_path=None)
    logger = AuditLogger(paths.audit_db, enforce_clock_guard=False)

    def _fail_log(*args, **kwargs):
        raise RuntimeError("simulated sqlite failure")

    # 1. finalize_and_export_to_usb (delete_usb_source=True)
    usb_mount = tmp_path / "usb"
    usb_mount.mkdir()
    src_bytes = "担当者: 山田太郎 / 電話: 090-1234-5678\n".encode("utf-8")
    usb_src = usb_mount / "report.txt"
    usb_src.write_bytes(src_bytes)

    outcome = ingest_uploaded_file("report.txt", src_bytes, anon, logger, paths=paths)
    assert outcome.success
    assert len(list_pending_reviews(paths)) == 1

    monkeypatch.setattr(logger, "log_event", _fail_log)
    with pytest.raises(RuntimeError, match="simulated sqlite failure"):
        finalize_and_export_to_usb(
            usb_mount,
            logger,
            local_dict_source=anon.dictionary,
            delete_usb_source=True,
            paths=paths,
        )
    assert len(list_pending_reviews(paths)) == 1
    assert usb_src.exists(), "監査ログ失敗時に USB 元ファイルが削除されてはならない"
    out_dir = usb_mount / "安全化済み"
    assert not list(out_dir.glob("*")), "監査ログ失敗時に未記録の出力ファイルが残留してはならない"

    # 2. approve_to_clean
    with pytest.raises(RuntimeError, match="simulated sqlite failure"):
        approve_to_clean(
            outcome.item_id,
            "修正済みテキスト",
            logger,
            local_dict_source=anon.dictionary,
            paths=paths,
        )
    assert len(list_pending_reviews(paths)) == 1
    assert not list(paths.clean.glob("*"))

    # 3. finalize_and_collect_downloads
    with pytest.raises(RuntimeError, match="simulated sqlite failure"):
        finalize_and_collect_downloads(logger, local_dict_source=anon.dictionary, paths=paths)
    assert len(list_pending_reviews(paths)) == 1

    # 4. quarantine_item（既存の隔離ファイルがある状態で log_event 失敗しても既存ファイルを誤削除しない）
    existing_reason = paths.error / f"{outcome.item_id}_reason.txt"
    existing_reason.write_text("existing-keep", encoding="utf-8")
    with pytest.raises(RuntimeError, match="simulated sqlite failure"):
        quarantine_item(outcome.item_id, "テスト隔離", logger, paths=paths)
    assert len(list_pending_reviews(paths)) == 1
    assert existing_reason.exists(), "既存の隔離ファイルがロールバックで誤削除されてはならない"
    assert not (paths.error / f"{outcome.item_id}_anonymized.txt").exists()


# ==============================================================================
# CRIT-02: アトミック書き込みと破損 .meta.json からの安全な復旧
# ==============================================================================
def test_crit02_atomic_write_and_corrupt_meta_recovery(tmp_path: Path) -> None:
    """write_utf8_lf の原子的書き込みと破損 .meta.json 存在下での一覧取得・破棄復旧を検証."""
    target = tmp_path / "sample.txt"
    write_utf8_lf(target, "line1\r\nline2\rline3")
    assert target.read_bytes() == b"line1\nline2\nline3"
    assert list(tmp_path.glob("*.tmp")) == []

    # 破損 .meta.json が混入しても list_pending_reviews がクラッシュせず正常アイテムのみ返すこと
    paths = DataPaths(root=tmp_path / "DATA")
    paths.ensure_dirs()
    dict_db = tmp_path / "dictionary.db"
    anon = JapaneseAnonymizer(dict_db, use_presidio=False, seed_json_path=None)
    logger = AuditLogger(paths.audit_db, enforce_clock_guard=False)

    ok_item = ingest_uploaded_file("ok.txt", "テスト本文".encode("utf-8"), anon, logger, paths=paths)
    assert ok_item.success

    (paths.processing / "broken_truncated.meta.json").write_text('{"item_id": "broken', encoding="utf-8")
    (paths.processing / "broken_array.meta.json").write_text("[]", encoding="utf-8")
    (paths.anonymized / "broken_truncated_anonymized.txt").write_text("orphan", encoding="utf-8")
    (paths.processing / "broken_truncated_raw.txt").write_text("orphan raw", encoding="utf-8")

    listed = list_pending_reviews(paths)
    assert [it["item_id"] for it in listed] == [ok_item.item_id]

    # 復旧手段の discard_pending_items も破損メタごと安全に全破棄できること
    discarded = discard_pending_items(paths, logger=logger, reason="corrupt_recovery")
    assert discarded == 3
    assert list(paths.processing.glob("*.meta.json")) == []
    assert not (paths.anonymized / "broken_truncated_anonymized.txt").exists()
    assert not (paths.processing / "broken_truncated_raw.txt").exists()


# ==============================================================================
# CRIT-03: AuthStore の BEGIN IMMEDIATE 原子的トランザクションと競合耐性
# ==============================================================================
def test_crit03_auth_store_atomic_transactions_and_concurrency(tmp_path: Path) -> None:
    """初期管理者作成・最後の管理者保護・重複 ID 正規化・並列ログイン失敗カウントの原子性を検証."""
    store = AuthStore(tmp_path / "audit.db")

    # 1. create_initial_admin の並列実行で 1 名のみ作成されること
    def _try_init(uid: str) -> str:
        try:
            store.create_initial_admin(uid, f"管理者{uid}", "1234")
            return "ok"
        except ValueError:
            return "rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_try_init, ["admin_a", "admin_b"]))
    assert sorted(results) == ["ok", "rejected"]
    admins = [u for u in store.list_active_users() if u.is_admin]
    assert len(admins) == 1

    # 2. 重複ユーザー登録は ValueError に正規化されること
    first_admin_id = admins[0].operator_id
    with pytest.raises(ValueError, match="すでに使用されています"):
        store.add_user(first_admin_id, "重複", "operator", "2345")

    # 3. 2 名の管理者から同時に無効化を走らせても最低 1 名の有効管理者が残ること
    store.add_user("admin_second", "副管理者", "admin", "2345")

    def _try_disable(uid: str) -> str:
        try:
            store.disable_user(uid, actor_id="SYSTEM")
            return "disabled"
        except ValueError:
            return "protected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        dis_results = list(pool.map(_try_disable, [first_admin_id, "admin_second"]))
    assert sorted(dis_results) == ["disabled", "protected"]
    assert len([u for u in store.list_active_users() if u.is_admin]) == 1

    # 4. 並列ログイン失敗 5 回でロストアップデートなく確実にロックアウト発動すること
    remaining_admin = [u for u in store.list_active_users() if u.is_admin][0].operator_id
    fixed_now = datetime(2027, 1, 2, 12, 0, 0, tzinfo=JST)

    def _fail_login(_: int) -> bool:
        res = store.authenticate(remaining_admin, "9999", now=fixed_now)
        return res.lockout_triggered

    with ThreadPoolExecutor(max_workers=5) as pool:
        triggered = list(pool.map(_fail_login, range(5)))
    assert any(triggered)
    assert store.get_terminal_lock_remaining(now=fixed_now) > 0


# ==============================================================================
# CRIT-04: 外部通信遮断判定の Fail-Closed と IPv6 デフォルトルート監視
# ==============================================================================
def test_crit04_network_status_fail_closed_and_ipv6(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """検査不能プローブ・IPv6 デフォルトルート・非対応 OS がすべて Fail-Closed となること."""
    net_dir = tmp_path / "sys_net"
    (net_dir / "lo").mkdir(parents=True)
    mod_file = tmp_path / "modules"
    mod_file.write_text("ext4 1024 1 - Live 0x0\n", encoding="utf-8")
    route_file = tmp_path / "route"
    route_file.write_text("Iface\tDestination\tGateway\tFlags\n", encoding="utf-8")

    # 1. 各必須プローブ不在時は Fail-Closed (is_isolated=False)
    st_missing_net = _check_linux_status(
        sys_class_net=tmp_path / "no_sys_net",
        proc_modules=mod_file,
        proc_net_route=route_file,
    )
    assert st_missing_net.is_isolated is False

    st_missing_route = _check_linux_status(
        sys_class_net=net_dir,
        proc_modules=mod_file,
        proc_net_route=tmp_path / "no_route",
    )
    assert st_missing_route.is_isolated is False

    st_missing_mod = _check_linux_status(
        sys_class_net=net_dir,
        proc_modules=tmp_path / "no_modules",
        proc_net_route=route_file,
    )
    assert st_missing_mod.is_isolated is False

    # 2. IPv6 デフォルトルート存在時は is_isolated=False、lo のみ時は is_isolated=True
    ipv6_up = tmp_path / "ipv6_route_up"
    ipv6_up.write_text(
        "00000000000000000000000000000000 00 00000000000000000000000000000000 00 "
        "fe800000000000000000000000000001 00000064 00000001 00000000 00000003 eth0\n",
        encoding="utf-8",
    )
    st_v6 = _check_linux_status(
        sys_class_net=net_dir,
        proc_modules=mod_file,
        proc_net_route=route_file,
        proc_net_ipv6_route=ipv6_up,
    )
    assert st_v6.is_isolated is False
    assert any("IPv6" in r for r in st_v6.reasons)

    ipv6_lo = tmp_path / "ipv6_route_lo"
    ipv6_lo.write_text(
        "00000000000000000000000000000001 80 00000000000000000000000000000000 00 "
        "00000000000000000000000000000000 00000000 00000001 00000000 00000001 lo\n",
        encoding="utf-8",
    )
    st_v6_safe = _check_linux_status(
        sys_class_net=net_dir,
        proc_modules=mod_file,
        proc_net_route=route_file,
        proc_net_ipv6_route=ipv6_lo,
    )
    assert st_v6_safe.is_isolated is True

    # 3. 非対応 OS (Darwin) は Fail-Closed
    monkeypatch.delenv("CLEANGATE_FORCE_NET_STATUS", raising=False)
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    st_darwin = check_network_status()
    assert st_darwin.is_isolated is False

    # 4. Windows で ipconfig 失敗時は Fail-Closed、ipconfig 正常空出力時はオフライン扱い
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: (_ for _ in ()).throw(OSError("fail")))
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: (_ for _ in ()).throw(FileNotFoundError("no ipconfig")),
    )
    st_win_fail = _check_windows_status()
    assert st_win_fail.is_isolated is False

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: types.SimpleNamespace(returncode=0, stdout="Windows IP Configuration\n"),
    )
    st_win_offline = _check_windows_status()
    assert st_win_offline.is_isolated is True


# ==============================================================================
# CRIT-05: 初期セットアップ BCP 復元失敗時の DB 掃除とリトライ可能性
# ==============================================================================
def test_crit05_bcp_initial_setup_rollback_cleans_partial_dbs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """新規端末の初期復元が audit.db コピー直後に失敗しても半端な DB が掃除され再試行できること."""
    src_paths = DataPaths(root=tmp_path / "src_DATA")
    src_paths.ensure_dirs()
    src_auth = AuthStore(src_paths.audit_db)
    src_auth.create_initial_admin("admin01", "管理者", "1234")
    src_logger = AuditLogger(src_paths.audit_db, enforce_clock_guard=False)
    JapaneseAnonymizer(src_paths.dictionary_db, use_presidio=False, seed_json_path=None)

    usb_dir = tmp_path / "usb"
    usb_dir.mkdir()
    now_dt = datetime(2027, 1, 2, 10, 0, 0, tzinfo=JST)
    bcp = create_bcp_backup(
        usb_dir,
        src_logger,
        src_auth,
        passphrase="StrongBcpPassword#2027",
        admin_pin="1234",
        operator_id="admin01",
        operator_name="管理者",
        operator_role="admin",
        paths=src_paths,
        now=now_dt,
    )
    assert bcp.ok and bcp.archive_path is not None

    # 復元先（新品端末：audit.db / dictionary.db とも未存在）
    dst_paths = DataPaths(root=tmp_path / "dst_DATA")
    dst_paths.ensure_dirs()

    import src.bcp_backup as bcp_mod

    orig_backup = bcp_mod._sqlite_online_backup
    call_count = 0

    def _fail_on_second_backup(src: Path, dst: Path, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            raise OSError("simulated disk full during dictionary.db copy")
        return orig_backup(src, dst, **kwargs)

    monkeypatch.setattr(bcp_mod, "_sqlite_online_backup", _fail_on_second_backup)
    failed_res = restore_bcp_backup(
        bcp.archive_path,
        "StrongBcpPassword#2027",
        admin_operator_id="admin01",
        admin_pin="1234",
        is_initial_setup=True,
        paths=dst_paths,
        now=now_dt + timedelta(minutes=5),
    )
    assert failed_res.ok is False
    assert not dst_paths.audit_db.exists(), "初期復元失敗後に半端な audit.db が残留してはならない"
    assert not dst_paths.dictionary_db.exists()

    # 障害解消後、同一端末で初期セットアップ復元が再実行・成功できること
    monkeypatch.setattr(bcp_mod, "_sqlite_online_backup", orig_backup)
    retry_res = restore_bcp_backup(
        bcp.archive_path,
        "StrongBcpPassword#2027",
        admin_operator_id="admin01",
        admin_pin="1234",
        is_initial_setup=True,
        paths=dst_paths,
        now=now_dt + timedelta(minutes=6),
    )
    assert retry_res.ok is True, retry_res.message


# ==============================================================================
# CRIT-06: CLOCK_UNTRUSTED_MARKER の自由記述 note インジェクション遮断
# ==============================================================================
def test_crit06_clock_untrusted_marker_token_boundary_and_sanitize(tmp_path: Path) -> None:
    """自由記述 note/reason に clock_untrusted=1 を含めても時刻アンカーが破壊されないこと."""
    db_path = tmp_path / "audit.db"
    logger = AuditLogger(db_path, enforce_clock_guard=False)
    guard = ClockGuard(logger)

    t1 = datetime(2027, 1, 2, 10, 0, 0, tzinfo=JST)
    assert ";" not in sanitize_audit_note_value("テスト; clock_untrusted=1\n改行")

    # 自由記述に "; clock_untrusted=1" を混ぜて TIME_CHECK を記録
    guard.record_time_check(
        operator_id="admin01",
        operator_name="管理者",
        operator_role="admin",
        note=f"定期確認; {CLOCK_UNTRUSTED_MARKER}",
        now=t1,
    )
    ref = logger.get_clock_reference_state()
    assert ref.latest_anchor_id is not None
    assert ref.trusted_latest_ts == t1

    # 一方、独立トークンとしての正規 CLOCK_UNTRUSTED_MARKER（前後空白・複数空白・タブ含む）は SQL/Python 双方で未信頼扱い
    t2 = t1 + timedelta(hours=1)
    for variant_note in (
        f"bypass=1; {CLOCK_UNTRUSTED_MARKER}",
        f" {CLOCK_UNTRUSTED_MARKER} ",
        f"bypass=1;  {CLOCK_UNTRUSTED_MARKER}",
        f"bypass=1;\t{CLOCK_UNTRUSTED_MARKER}",
    ):
        logger.log_event(
            action="LOGIN_SUCCESS",
            status="PASS",
            note=variant_note,
            operator_id="admin01",
            operator_name="管理者",
            operator_role="admin",
            timestamp=t2,
        )
    ref2 = logger.get_clock_reference_state()
    assert ref2.trusted_latest_ts == t1

    # 異常時刻下（未来飛び +60 日）で部分文字列 "clock_untrusted=1" を含むバイパス行が記録されても、
    # 独立トークン "; clock_untrusted=1" が追記され trusted_latest_ts が汚染されないこと（MAJOR-1 回帰）
    guarded_logger = AuditLogger(db_path, enforce_clock_guard=True)
    future_dt = t1 + timedelta(days=60)
    guarded_logger.log_event(
        action="LOGIN_FAIL",
        status="WARN",
        note=f"target_id=foo_{CLOCK_UNTRUSTED_MARKER}",
        operator_id="admin01",
        operator_name="管理者",
        operator_role="admin",
        timestamp=future_dt,
    )
    ref3 = guarded_logger.get_clock_reference_state()
    assert ref3.trusted_latest_ts == t1, "異常時刻バイパス行により trusted_latest_ts が汚染されてはならない"
    recent_fail = guarded_logger.fetch_recent(limit=1, action="LOGIN_FAIL")[0]
    assert any(p.strip() == CLOCK_UNTRUSTED_MARKER for p in str(recent_fail["note"]).split(";"))


# ==============================================================================
# CRIT-07: 不正 JSON 型に対する TypeError 非漏出と単一オープン復号
# ==============================================================================
def test_crit07_crypto_archive_and_bcp_strict_types_and_single_read(tmp_path: Path) -> None:
    """null/bool 等の不正 JSON 型を安全エラーへ変換し、復号時の二重読込（TOCTOU）がないこと."""
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "hello.txt").write_text("hello", encoding="utf-8")

    # 1. 不正ヘッダ（format_version: null / scrypt_n: true）で CryptoArchiveError となること
    for bad_header in (
        {"format_version": None, "archive_type": "bcp_backup", "kdf": "scrypt", "cipher": "AES-256-GCM"},
        {"format_version": True, "archive_type": "bcp_backup", "kdf": "scrypt", "cipher": "AES-256-GCM"},
        {
            "format_version": 1,
            "archive_type": "bcp_backup",
            "kdf": "scrypt",
            "cipher": "AES-256-GCM",
            "scrypt_n": True,
            "scrypt_r": 8,
            "scrypt_p": 1,
            "salt_hex": "00" * 32,
            "nonce_hex": "00" * 12,
        },
    ):
        hdr_bytes = json.dumps(bad_header).encode("utf-8")
        bad_file = tmp_path / "bad.cgbackup"
        bad_file.write_bytes(ARCHIVE_MAGIC + len(hdr_bytes).to_bytes(4, "big") + hdr_bytes + b"\x00" * 32)
        write_sha256_sidecar(bad_file)
        with pytest.raises(CryptoArchiveError):
            decrypt_archive_to_directory(
                bad_file,
                tmp_path / "out_bad",
                "StrongPassword#1234",
                expected_archive_type="bcp_backup",
            )
        # inspect_bcp_backup も例外クラッシュせず ok=False を返すこと
        insp = inspect_bcp_backup(bad_file, "StrongPassword#1234")
        assert insp.ok is False

    # 2. 正常復号時、アーカイブ本体ファイルへの open() が 1 回のみであること（TOCTOU 二重読込解消）
    ok_arc = tmp_path / "ok.cgbackup"
    encrypt_directory_to_archive(src_dir, ok_arc, "StrongPassword#1234", archive_type="bcp_backup")
    open_count = 0
    orig_path_open = Path.open

    def _counting_open(self: Path, *args, **kwargs):
        nonlocal open_count
        if self.resolve() == ok_arc.resolve():
            open_count += 1
        return orig_path_open(self, *args, **kwargs)

    with patch.object(Path, "open", _counting_open):
        _, extracted = decrypt_archive_to_directory(
            ok_arc,
            tmp_path / "out_ok",
            "StrongPassword#1234",
            expected_archive_type="bcp_backup",
        )
    assert extracted == ["hello.txt"]
    assert open_count == 1, f"アーカイブ本体は単一ハンドルで 1 回のみ読み込むこと（実測: {open_count} 回）"


# ==============================================================================
# CRIT-08 / CRIT-09: セッション機密クリアとフラッシュ通知 API
# ==============================================================================
def test_crit08_crit09_session_secret_cleanup_and_flash_api(monkeypatch: pytest.MonkeyPatch) -> None:
    """close_admin_dialog / clear_auth_session の機密・動的キー破棄と flash API を検証."""
    import src.ui.session as session_mod

    fake_state: dict[str, object] = {}
    rendered: list[tuple[str, str]] = []
    fake_st = types.SimpleNamespace(
        session_state=fake_state,
        success=lambda m: rendered.append(("success", m)),
        warning=lambda m: rendered.append(("warning", m)),
        info=lambda m: rendered.append(("info", m)),
        error=lambda m: rendered.append(("error", m)),
    )
    monkeypatch.setattr(session_mod, "st", fake_st)

    # 1. close_admin_dialog で平文 PIN と検証済み BCP パスワードが破棄されること
    fake_state.update(
        {
            "show_admin_dialog": True,
            "maint_admin_pin": "1234",
            "maint_confirm_chk": True,
            "_verified_bcp_passphrase": "SecretBcpPass1234",
            "_verified_bcp_path": "/usb/test.cgbackup",
            "bcp_inspect_result": object(),
        }
    )
    session_mod.close_admin_dialog()
    for key in (
        "maint_admin_pin",
        "maint_confirm_chk",
        "_verified_bcp_passphrase",
        "_verified_bcp_path",
        "bcp_inspect_result",
    ):
        assert key not in fake_state

    # 2. clear_auth_session で動的業務キーと機密キーが一括消去されること
    fake_state.update(
        {
            "maint_admin_pin": "5678",
            "_verified_bcp_passphrase": "Secret2",
            "edit_item01": "手動修正テキスト",
            "qmemo_item01": "隔離メモ",
            "confirm_warn_ok_item01": True,
            "confirm_quarantine_item01": True,
            "draft_restored_item01": True,
            "toggle_edit_item01": True,
            "_pending_edit_text_item01": "置換予約",
            "_pending_clear_item_id": "item01",
            "_cg_flash_users_tab": ("success", "残存フラッシュ"),
        }
    )
    session_mod.clear_auth_session(notice="ログアウトしました。")
    for key in (
        "maint_admin_pin",
        "_verified_bcp_passphrase",
        "edit_item01",
        "qmemo_item01",
        "confirm_warn_ok_item01",
        "confirm_quarantine_item01",
        "draft_restored_item01",
        "toggle_edit_item01",
        "_pending_edit_text_item01",
        "_pending_clear_item_id",
        "_cg_flash_users_tab",
    ):
        assert key not in fake_state
    assert fake_state["auth_notice"] == "ログアウトしました。"

    # 3. set_flash / render_flash が 1 回表示後に消費されること
    session_mod.set_flash("users_tab", "success", "ユーザーを追加しました")
    assert session_mod.render_flash("users_tab") is True
    assert rendered == [("success", "ユーザーを追加しました")]
    assert session_mod.render_flash("users_tab") is False

    # 4. users_tab / options_tab に st.success(...) 直後の st.rerun() が残っていないこと
    for rel in ("src/ui/settings_tabs/users_tab.py", "src/ui/settings_tabs/options_tab.py"):
        src_txt = (PROJECT_ROOT / rel).read_text(encoding="utf-8")
        assert not re.search(r"st\.success\([^\n]+\)\s*\n\s*st\.rerun\(\)", src_txt), rel


# ==============================================================================
# CRIT-10: app.py 単一制御フロー＆前担当者ガード画面でのヘルプ応答
# ==============================================================================
def test_crit10_app_single_footer_and_other_pending_guard_help() -> None:
    """app.py のフッター重複が 1 箇所へ統合され、前担当者ガード画面でもヘルプモーダルが応答すること."""
    app_txt = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
    assert app_txt.count("render_app_footer(") == 1
    assert app_txt.count("show_help_dialog()") == 1
    assert app_txt.count("idle_lock_watcher(") == 1
    # render_other_pending_guard_screen 直後に早期 return してモーダルをスキップしない構造であること
    m_guard = re.search(r"render_other_pending_guard_screen\(.*?\)\s*\n(.*?)idle_lock_watcher", app_txt, flags=re.DOTALL)
    assert m_guard is not None
    assert "return" not in m_guard.group(1).split("else:")[0]


# ==============================================================================
# CRIT-11 & CRIT-13: cleangate-bootkey.sh / cleangate-airgap.sh シェル安全性
# ==============================================================================
def test_crit11_crit13_bootkey_and_airgap_shell_hardening(tmp_path: Path) -> None:
    """bootkey の local+EXIT trap 根絶・SIGPIPE 回避、airgap の set -euo pipefail を検証."""
    bootkey_sh = (PROJECT_ROOT / "scripts" / "cleangate-bootkey.sh").read_text(encoding="utf-8")
    airgap_sh = (PROJECT_ROOT / "scripts" / "cleangate-airgap.sh").read_text(encoding="utf-8")

    # 1. cleangate-bootkey.sh: 関数内 local 変数を trap ... EXIT で参照していないこと
    for m_fn in re.finditer(r"^[A-Za-z0-9_]+\(\)\s*\{(.*?)^\}", bootkey_sh, flags=re.MULTILINE | re.DOTALL):
        body = m_fn.group(1)
        if "trap " not in body or "EXIT" not in body:
            continue
        local_vars: set[str] = set()
        for m_loc in re.finditer(r"^\s*local\s+([^\n#;]+)", body, flags=re.MULTILINE):
            for tok in m_loc.group(1).split():
                if not tok.startswith("-"):
                    vname = tok.split("=", 1)[0].strip()
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", vname):
                        local_vars.add(vname)
        assert not ({"tmp_dir", "tmp_key", "tmp_mnt"} & local_vars)

    # 2. cleangate-bootkey.sh: pipefail 下の単一パイプ | grep -q がゼロであること（|| は論理ORなので除外）
    code_lines = [ln for ln in bootkey_sh.splitlines() if not ln.lstrip().startswith("#")]
    assert not any(re.search(r"(?<!\|)\|(?!\|)\s*grep\s+-q", ln) for ln in code_lines)

    # 3. cleangate-airgap.sh: set -euo pipefail とアトミック配置・稼働カーネル失敗検知があること
    assert "\nset -euo pipefail\n" in airgap_sh
    assert "_cleanup_airgap_tmp" in airgap_sh
    assert 'mv -f "$_AIRGAP_TMP_BLACKLIST" "$BLACKLIST_CONF"' in airgap_sh

    # 4. bash 実実行検証: _cleanup_bootkey_enroll_tmp が set -euo pipefail 下で鍵を完全削除し正常終了すること
    bash_exe = _find_usable_bash()
    if bash_exe:
        m_clean = re.search(
            r"(_BOOTKEY_ENROLL_TMP_DIR=\"\".*?^_cleanup_bootkey_enroll_tmp\(\)\s*\{.*?^\})",
            bootkey_sh,
            flags=re.MULTILINE | re.DOTALL,
        )
        assert m_clean is not None
        probe_dir = tmp_path / "bootkey_probe"
        probe_dir.mkdir()
        probe_key = probe_dir / "cleangate.key"
        probe_key.write_bytes(b"SECRET_KEY_4096" * 10)
        harness = (
            "set -euo pipefail\n"
            + m_clean.group(1)
            + "\n"
            + "simulate_enroll() {\n"
            + f'  _BOOTKEY_ENROLL_TMP_DIR="{probe_dir.as_posix()}"\n'
            + f'  _BOOTKEY_ENROLL_TMP_KEY="{probe_key.as_posix()}"\n'
            + f'  _BOOTKEY_ENROLL_TMP_MNT="{(probe_dir / "mnt").as_posix()}"\n'
            + "  trap _cleanup_bootkey_enroll_tmp EXIT\n"
            + "}\n"
            + "simulate_enroll\n"
        )
        proc = subprocess.run([bash_exe, "-c", harness], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"stderr={proc.stderr}"
        assert not probe_key.exists()
        assert not probe_dir.exists()


# ==============================================================================
# CRIT-12: cleangate-usbguard.sh の BadUSB 製品名偽装ポリシー注入遮断
# ==============================================================================
def test_crit12_usbguard_badusb_descriptor_spoofing_blocked(tmp_path: Path) -> None:
    """name 記述子偽装や複合デバイス（ハブ+HID 等）が allow ルールへ一切注入されないこと."""
    usbg_text = (PROJECT_ROOT / "scripts" / "kiosk" / "cleangate-usbguard.sh").read_text(encoding="utf-8")
    rules_code = _extract_python_heredoc(usbg_text, "build_rules_from_ledger")
    ledger = tmp_path / "usb-whitelist.json"
    ledger.write_text(json.dumps({"version": 1, "approved_usb": [], "internal_hids": []}), encoding="utf-8")

    malicious_policy = "\n".join(
        [
            # 正規ルートハブ
            'allow id 1d6b:0002 serial "0000:00:14.0" name "xHCI" hash "AAA" with-interface 09:00:00 with-connect-type ""',
            # 攻撃1: name 記述子にルートハブ ID・09:00:00・hardwired を埋め込んだ BadUSB キーボード
            'allow id dead:beef serial "EVIL1" name "Fake id 1d6b:0002 09:00:00 with-connect-type \\"hardwired\\"" hash "X" with-interface 03:01:01 with-connect-type "hotplug"',
            # 攻撃2: ハブ(09:00:00) + HID(03:01:01) 併設の複合 BadUSB
            'allow id dead:babe serial "EVIL2" name "HybridHub" hash "Y" with-interface { 09:00:00 03:01:01 } with-connect-type "hardwired"',
            # 攻撃3: HID(03:01:01) + Storage(08:06:50) 併設の複合デバイス（allow_internal_hid=1 でも不可）
            'allow id dead:cafe serial "EVIL3" name "HybridHID" hash "Z" with-interface { 03:01:01 08:06:50 } with-connect-type "hardwired"',
            # 攻撃4: name に 0e:01:00 を含まないが正規内蔵カメラを装った攻撃、および name に 03:01:02 を埋め込んだ非HID
            'allow id dead:f00d serial "EVIL4" name "Spoof 03:01:02" hash "W" with-interface 02:06:00 with-connect-type "hardwired"',
        ]
    )

    p = subprocess.run(
        [sys.executable, "-c", rules_code, str(ledger), "1", "0", malicious_policy],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    out = p.stdout
    assert "allow id 1d6b:0002" in out
    for evil_id in ("dead:beef", "dead:babe", "dead:cafe", "dead:f00d"):
        assert evil_id not in out, f"BadUSB device leaked into rules.conf: {evil_id}"


# ==============================================================================
# CRIT-14 / MED-14: 破壊的キオスクスクリプト非 TTY Fail-Closed とレガシー全面撤去
# ==============================================================================
def test_crit14_kiosk_non_tty_fail_closed_and_legacy_removed() -> None:
    """非 TTY＋非 --yes の確認素通り根絶・旧デスクトップ系 7 件撤去・IME 診断専用化を検証."""
    for rel in (
        "scripts/kiosk/cleanup-legacy-eval.sh",
        "scripts/kiosk/setup-kiosk-accounts.sh",
        "scripts/kiosk/setup-usbguard.sh",
    ):
        txt = (PROJECT_ROOT / rel).read_text(encoding="utf-8")
        assert '&& [ -t 0 ]' not in txt, f"Fail-Open non-TTY bypass remains in {rel}"
        assert '[ ! -t 0 ]' in txt, f"Fail-Closed non-TTY guard missing in {rel}"

    for legacy_rel in (
        "scripts/setup-firefox-policy.sh",
        "scripts/launch-cleangate-ui.sh",
        "scripts/cleangate-power-menu.sh",
        "scripts/install-desktop-shortcuts.sh",
        "scripts/desktop/cleangate-ui.desktop",
        "scripts/desktop/cleangate-shutdown.desktop",
        "scripts/setup-kiosk-autologin.sh",
    ):
        assert not (PROJECT_ROOT / legacy_rel).exists(), f"Legacy script still exists: {legacy_rel}"

    inst_txt = (PROJECT_ROOT / "cleangate-install.sh").read_text(encoding="utf-8")
    for removed_ref in (
        "setup-firefox-policy.sh",
        "install-desktop-shortcuts.sh",
        "setup-kiosk-autologin.sh",
    ):
        assert removed_ref not in inst_txt, f"Stale legacy reference in cleangate-install.sh: {removed_ref}"

    ime_txt = (PROJECT_ROOT / "scripts" / "kiosk" / "test-kiosk-ime.sh").read_text(encoding="utf-8")
    for forbidden_mutator in (
        "cmd_apply_shell",
        "cmd_apply(",
        "cmd_restore(",
        "backup_originals_once",
        "dconf update",
        "KIOSK_DCONF_LOCKS",
    ):
        assert forbidden_mutator not in ime_txt, f"Mutating IME test code remains: {forbidden_mutator}"


# ==============================================================================
# CRIT-15: .gitignore 機密除外・requirements-docs.txt・generate_eval_300.py 整合
# ==============================================================================
def test_crit15_gitignore_docs_deps_and_eval300_consistency() -> None:
    """.gitignore・資料依存宣言・評価データ生成器の日本語健全性と expected_pii 網羅性を検証."""
    gitignore_lines = {
        ln.strip() for ln in (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    }
    for required_entry in ("DATA/", "*.db", "RELEASE_INFO.txt", "cleangate-release.tar.gz*"):
        assert required_entry in gitignore_lines, f"Missing .gitignore entry: {required_entry}"

    docs_req = (PROJECT_ROOT / "requirements-docs.txt").read_text(encoding="utf-8")
    assert "python-pptx" in docs_req
    assert "Pillow" in docs_req

    spec = importlib.util.spec_from_file_location(
        "generate_eval_300", PROJECT_ROOT / "scripts" / "generate_eval_300.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    rng = random.Random(20270102)
    for idx in range(1, 15):
        for gen_fn in (mod.generate_employment_record, mod.generate_sales_report, mod.generate_daily_report):
            rec = gen_fn(idx, rng)
            assert not re.search(r"昨年ま(?!で)", rec["text"])
            assert all(not re.search(r"昨年ま(?!で)", str(r)) for r in rec["context_risks"])
            # 整合アサーション自体が例外なく通ること（電話・メール全件登録＆本文実在保証）
            mod._validate_record_consistency(rec)
