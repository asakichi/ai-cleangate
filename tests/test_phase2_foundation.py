"""フェーズ 2（共通基盤＆テスト強化）の回帰・不変条件テストスイート."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta
import importlib.util
import io
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import tarfile
import threading
import time
import pytest

from src import dict_transfer as dict_transfer_mod
from src import priv_helper as priv_helper_mod
from src.anonymizer import (
    JapaneseAnonymizer,
    SpanMatch,
    _DisjointSpanIndex,
    _adjust_presidio_location_with_jp_addresses,
    _resolve_overlaps,
)
from src.audit_log import AuditLogger
from src.audit_policy import PlanPolicy, load_plan_policy
from src.auth import AuthStore, assert_active_permission
from src.clock_guard import ClockGuard, parse_release_info_built_at
from src.common import JST, parse_release_info_built_at_text
from src.config import (
    DataPaths,
    USB_EXCLUDED_SCAN_DIRS,
    get_privd_socket_path,
)
from src.crypto_archive import (
    CryptoArchiveError,
    encrypt_directory_to_archive,
)
from src.dict_transfer import export_dictionary_to_usb, import_custom_dictionary_file
from src.dictionary import LocalDictionary
from src.loaders import DocumentLoadError, extract_text
from src.pipeline import (
    _USB_SOURCE_DELETE_EXCLUDED_DIRS,
    _ensure_local_dictionary,
    get_pending_owner,
)
from src.ui.helpers import (
    AUDIT_ACTION_FILTER_OPTIONS,
    AUDIT_ACTION_LABELS,
    _USB_INPUT_EXCLUDED_DIRS,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
KIOSK_DIR = PROJECT_ROOT / "scripts" / "kiosk"
PRIVD_PATH = KIOSK_DIR / "cleangate-privd.py"


def _load_privd_module():
    spec = importlib.util.spec_from_file_location("cleangate_privd_phase2", PRIVD_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_anonymizer_shared_cache_disjoint_index_and_forward_chunk(tmp_path: Path) -> None:
    """Presidio キャッシュ共有・_DisjointSpanIndex・前方チャンク置換・フリーダイヤル検知を検証する."""
    # 1. _DisjointSpanIndex の区間重複判定（隣接許可・部分重複拒否）
    def _span(s: int, e: int) -> SpanMatch:
        return SpanMatch(start=s, end=e, entity_type="PERSON", score=0.9, text="x" * (e - s), source="regex")

    idx = _DisjointSpanIndex()
    assert idx.try_add(_span(10, 20)) is True
    assert idx.overlaps(10, 20) is True
    assert idx.overlaps(5, 11) is True
    assert idx.overlaps(19, 25) is True
    assert idx.overlaps(0, 10) is False
    assert idx.overlaps(20, 30) is False
    assert idx.try_add(_span(0, 10)) is True
    assert idx.try_add(_span(20, 30)) is True
    assert idx.try_add(_span(9, 12)) is False

    # 2. 共有 Presidio キャッシュの再利用
    a1 = JapaneseAnonymizer(local_dict_path=tmp_path / "dict1.db", use_presidio=True)
    a2 = JapaneseAnonymizer(local_dict_path=tmp_path / "dict2.db", use_presidio=True)
    if a1._analyzer is not None:
        assert a1._analyzer is a2._analyzer

    # 3. 前方チャンク置換の大規模テキスト整合性・フリーダイヤル/ナビダイヤル検出
    line = "担当者: 山田太郎（連絡先 0120-123-456 / 0570-987-654 / taro.yamada@example.co.jp）\n"
    long_text = line * 120
    res = a1.anonymize(long_text)
    assert "0120-123-456" not in res.anonymized_text
    assert "0570-987-654" not in res.anonymized_text
    assert "taro.yamada@example.co.jp" not in res.anonymized_text
    assert "山田太郎" not in res.anonymized_text
    assert res.entity_counts.get("JP_PHONE", 0) >= 240
    assert res.entity_counts.get("EMAIL_ADDRESS", 0) >= 120
    assert len(res.anonymized_text.splitlines()) == 120

    # 4. 複数 JP_ADDRESS に跨る Presidio LOCATION 誤結合時、最左 JP_ADDRESS を基準に破棄され先頭都道府県が漏洩しないこと
    addr0 = SpanMatch(0, 13, "JP_ADDRESS", 0.85, "東京都千代田区丸の内1-1", "regex")
    addr1 = SpanMatch(14, 27, "JP_ADDRESS", 0.85, "大阪府大阪市北区梅田1-1", "regex")
    mismerged_loc = SpanMatch(
        2, 27, "LOCATION", 0.85, "都千代田区丸の内1-1\n大阪府大阪市北区梅田1-1", "presidio"
    )
    adjusted = _adjust_presidio_location_with_jp_addresses([addr0, addr1, mismerged_loc])
    assert mismerged_loc not in adjusted
    resolved = _resolve_overlaps([addr0, addr1, mismerged_loc])
    assert [(m.start, m.end, m.entity_type) for m in resolved] == [
        (0, 13, "JP_ADDRESS"),
        (14, 27, "JP_ADDRESS"),
    ]


def test_loaders_corrupt_binaries_raise_document_load_error(tmp_path: Path) -> None:
    """破損した .docx / .xlsx / .pdf が生例外ではなく DocumentLoadError へ統一されること."""
    for ext in (".docx", ".xlsx", ".pdf"):
        bad = tmp_path / f"broken{ext}"
        bad.write_bytes(b"NOT_A_VALID_ARCHIVE_OR_PDF_HEADER_1234567890")
        with pytest.raises(DocumentLoadError):
            extract_text(bad)


def test_config_dynamic_privd_socket_and_release_info_omitted_seconds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ソケットパスの動的環境変数解決および秒省略 Built At 日時パースを検証する."""
    custom_sock = tmp_path / "custom.sock"
    monkeypatch.setenv("CLEANGATE_PRIVD_SOCKET", str(custom_sock))
    assert get_privd_socket_path() == custom_sock
    assert priv_helper_mod.resolve_privd_socket_path() == custom_sock

    parsed_no_sec = parse_release_info_built_at_text("2027-01-02 15:30 JST")
    assert parsed_no_sec == datetime(2027, 1, 2, 15, 30, 0, tzinfo=JST)

    rel_info = tmp_path / "RELEASE_INFO.txt"
    rel_info.write_text("Version: 1.45\nBuilt At: 2027-01-02 09:05 JST\n", encoding="utf-8")
    assert parse_release_info_built_at(rel_info) == datetime(2027, 1, 2, 9, 5, 0, tzinfo=JST)


def test_pipeline_lightweight_owner_single_dict_load_and_ssot_constants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """get_pending_owner 軽量化（本文非読込）・辞書1回解決・SSOT定数一致を検証する."""
    # SSOT 定数一致
    assert _USB_SOURCE_DELETE_EXCLUDED_DIRS == USB_EXCLUDED_SCAN_DIRS
    assert _USB_INPUT_EXCLUDED_DIRS == USB_EXCLUDED_SCAN_DIRS
    assert AUDIT_ACTION_FILTER_OPTIONS == tuple(AUDIT_ACTION_LABELS.keys())

    # get_pending_owner は .meta.json のみ読み取り、匿名化本文（_anonymized.txt）は存在確認のみで本文を読まない
    paths = DataPaths(root=tmp_path / "DATA")
    paths.ensure_dirs()
    meta_path = paths.processing / "only_meta.meta.json"
    meta_path.write_text(
        json.dumps(
            {
                "item_id": "only_meta",
                "owner_operator_id": "op_alice",
                "owner_display_name": "アリス担当",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    anon_path = paths.anonymized / "only_meta_anonymized.txt"
    anon_path.write_bytes(b"\xff\xfeINVALID_UTF8_WOULD_FAIL_IF_READ")
    assert get_pending_owner(paths=paths) == ("op_alice", "アリス担当")

    # _ensure_local_dictionary は Path からは 1 回構築し、既存インスタンスは再構築せずそのまま返す
    load_count = 0

    class _CountingDict(LocalDictionary):
        def __init__(self, *args, **kwargs):
            nonlocal load_count
            load_count += 1
            super().__init__(*args, **kwargs)

    monkeypatch.setattr("src.pipeline.LocalDictionary", _CountingDict)
    dict_db = tmp_path / "dict_once.db"
    d_first = _ensure_local_dictionary(dict_db)
    d_second = _ensure_local_dictionary(d_first)
    assert d_first is d_second
    assert load_count == 1


def test_auth_permission_and_dict_transfer_paired_paths_and_size_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """assert_active_permission・CSV/JSON 連番同期・USB JSON サイズ上限を検証する."""
    auth_store = AuthStore(db_path=tmp_path / "auth.db")
    auth_store.create_initial_admin("adm1", "管理者", "123456")
    auth_store.add_user("op1", "一般担当", "operator", "234567")
    auth_store.add_user("adm2", "停止管理者", "admin", "345678")
    auth_store.disable_user("adm2")

    # 非管理者・停止済み管理者は拒否
    with pytest.raises(PermissionError):
        assert_active_permission("op1", "operator", "manage_dictionary_transfer", auth_store=auth_store)
    with pytest.raises(PermissionError):
        assert_active_permission("adm2", "admin", "manage_dictionary_transfer", auth_store=auth_store)
    active_admin = assert_active_permission(
        "adm1", "admin", "manage_dictionary_transfer", auth_store=auth_store
    )
    assert active_admin is not None and active_admin.operator_id == "adm1"

    # CSV/JSON 連番同期: 片側 (.csv) だけ既存衝突させても .csv と .json の stem が必ず一致する
    logger = AuditLogger(db_path=tmp_path / "audit.db", enforce_clock_guard=False)
    dictionary = LocalDictionary(tmp_path / "dict.db")
    dictionary.add_term("CUSTOM_ORG", "テスト株式会社", added_by="adm1")

    usb_mount = tmp_path / "usb"
    dest_dir = usb_mount / "辞書_出力"
    dest_dir.mkdir(parents=True)
    fixed_now = datetime(2027, 1, 2, 10, 0, 0, tzinfo=JST)
    (dest_dir / "dictionary_user_custom_20270102.csv").write_text("existing", encoding="utf-8")

    exp = export_dictionary_to_usb(
        dictionary,
        usb_mount,
        logger,
        auth_store,
        scope="user_custom",
        consent_confirmed=True,
        admin_pin="123456",
        operator_id="adm1",
        operator_name="管理者",
        operator_role="admin",
        now=fixed_now,
    )
    assert exp.ok is True
    assert exp.csv_path is not None and exp.json_path is not None
    assert exp.csv_path.stem == exp.json_path.stem == "dictionary_user_custom_20270102_2"

    # 巨大 JSON インポート拒否
    monkeypatch.setattr(dict_transfer_mod, "MAX_USB_DICT_JSON_BYTES", 128)
    big_json = tmp_path / "huge.json"
    big_json.write_text("{" + '"a":"' + ("x" * 256) + '"}', encoding="utf-8")
    imp = import_custom_dictionary_file(
        dictionary,
        big_json,
        logger,
        operator_id="adm1",
        operator_name="管理者",
        operator_role="admin",
        auth_store=auth_store,
        now=fixed_now,
    )
    assert imp.ok is False
    assert "上限" in imp.message


def test_clock_guard_records_db_verified_operator_context(tmp_path: Path) -> None:
    """時刻校正ログに呼び出し元の偽装名ではなく DB 検証済みの実ユーザー名が記録されること."""
    auth_store = AuthStore(db_path=tmp_path / "auth.db")
    auth_store.create_initial_admin("adm1", "正規管理者", "123456")
    logger = AuditLogger(db_path=tmp_path / "audit.db", enforce_clock_guard=False)

    guard = ClockGuard(
        logger=logger,
        helper_executor=lambda ts: (True, f"set {ts}"),
    )
    now_dt = datetime(2027, 1, 2, 12, 0, 0, tzinfo=JST)
    res = guard.adjust_system_clock(
        target_dt=now_dt + timedelta(seconds=30),
        admin_pin="123456",
        auth_store=auth_store,
        operator_id="adm1",
        operator_name="偽装オペレータ名",
        operator_role="admin",
        now=now_dt,
        usb_mounts=(),
    )
    assert res.ok is True
    rows = logger.fetch_recent(limit=5, action="TIME_ADJUST")
    assert len(rows) == 1
    assert rows[0]["operator_name"] == "正規管理者"
    assert rows[0]["operator_id"] == "adm1"


def test_priv_helper_normalizes_connection_refused_to_japanese(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """特権ヘルパー接続拒否時に英語生エラーではなく平易な日本語メッセージが返ること."""
    fake_sock = tmp_path / "control.sock"
    fake_sock.write_text("", encoding="utf-8")

    class _RefusedSocket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def settimeout(self, _t):
            pass

        def connect(self, _addr):
            raise ConnectionRefusedError("[Errno 111] Connection refused")

    if not hasattr(socket, "AF_UNIX"):
        monkeypatch.setattr(priv_helper_mod.socket, "AF_UNIX", 1, raising=False)
    monkeypatch.setattr(priv_helper_mod.socket, "socket", lambda *_a, **_kw: _RefusedSocket())

    resp = priv_helper_mod.send_priv_request({"action": "check_bootkey_status"}, socket_path=fake_sock)
    assert resp.ok is False
    assert "接続できません" in resp.message
    assert "Connection refused" not in resp.message
    assert "Errno" not in resp.message


def test_privd_concurrency_corrupt_ledger_warn_and_join_deferred(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """cleangate-privd の並行性（USBロック非干渉）・破損台帳WARN・遅延スレッド待機を検証する."""
    privd = _load_privd_module()

    # 1. 破損した bootkey-slots.json でも NameError を起こさず WARN ログを出して安全継続
    bad_ledger = tmp_path / "bootkey-slots.json"
    bad_ledger.write_text("{broken json", encoding="utf-8")
    status = privd.detect_bootkey_presence(
        bootkey_ledger_path=bad_ledger,
        sysfs_usb_dir=tmp_path / "sysfs_missing",
        disk_by_label_dir=tmp_path / "label_missing",
    )
    assert status["inserted"] is False
    err_out = capsys.readouterr().err
    assert "[WARN]" in err_out and "bootkey-slots.json" in err_out

    # 2. 遅い eject_usb 実行中でも check_bootkey_status がブロックされずに先行完了すること
    usb_base = tmp_path / "usb"
    usb_mount = usb_base / "DATA_USB"
    usb_mount.mkdir(parents=True)
    mounts_file = tmp_path / "mounts"
    mounts_file.write_text(f"/dev/sdb1 {usb_mount.resolve()} vfat rw 0 0\n", encoding="utf-8")

    eject_started = threading.Event()
    allow_eject_finish = threading.Event()

    def _slow_cmd(args: list[str], timeout: float = 15.0):
        if args and args[0] == "umount":
            eject_started.set()
            allow_eject_finish.wait(timeout=3.0)
        return privd.CommandResult(returncode=0, stdout="", stderr="")

    dispatcher = privd.PrivilegedDispatcher(
        usb_mount_base=usb_base,
        mounts_file=mounts_file,
        bootkey_ledger_path=tmp_path / "none.json",
        sysfs_usb_dir=tmp_path / "none_sysfs",
        disk_by_label_dir=tmp_path / "none_label",
        runner=_slow_cmd,
    )

    eject_res: dict[str, object] = {}

    def _run_eject():
        req = json.dumps({"action": "eject_usb", "mount_path": str(usb_mount)}).encode("utf-8")
        eject_res["out"] = dispatcher.handle_raw_request(req, peer_uid=1000, peer_pid=100)

    t_eject = threading.Thread(target=_run_eject)
    t_eject.start()
    assert eject_started.wait(timeout=2.0)

    t0 = time.monotonic()
    chk_out = dispatcher.handle_raw_request(
        json.dumps({"action": "check_bootkey_status"}).encode("utf-8"),
        peer_uid=1000,
        peer_pid=101,
    )
    elapsed = time.monotonic() - t0
    assert chk_out.response["ok"] is True
    assert elapsed < 1.0  # eject_usb が解放される前に即時応答

    allow_eject_finish.set()
    t_eject.join(timeout=3.0)
    assert eject_res["out"].response["ok"] is True

    # 3. PrivdServer.join_deferred が遅延実行スレッドの完了を確実に待機すること
    ran = threading.Event()

    class _DeferredDispatcher:
        def handle_raw_request(self, _raw: bytes, *, peer_uid: int, peer_pid: int):
            def _work():
                time.sleep(0.05)
                ran.set()

            return privd.DispatchOutcome(response={"ok": True, "message": "ok"}, deferred_fn=_work)

    class _FakeConn:
        def __init__(self) -> None:
            self._buf = b'{"action":"power","mode":"poweroff"}\n'
            self.sent = b""

        def settimeout(self, _t: float) -> None:
            pass

        def recv(self, n: int) -> bytes:
            chunk, self._buf = self._buf[:n], self._buf[n:]
            return chunk

        def sendall(self, data: bytes) -> None:
            self.sent += data

        def close(self) -> None:
            pass

    srv = privd.PrivdServer(
        socket_path=tmp_path / "privd.sock",
        allowed_uid=1000,
        dispatcher=_DeferredDispatcher(),
        peer_cred_fn=lambda _c: (123, 1000, 1000),
    )
    assert srv._max_workers >= 2
    srv._handle_client(_FakeConn())
    srv.join_deferred(timeout=2.0)
    assert ran.is_set()


def test_crypto_archive_subdir_escape_and_partial_extract_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """サブディレクトリ脱出検知および展開途中失敗時の残骸ロールバックを検証する."""
    # 1. サブディレクトリ内ファイルが src_root 外へ解決される場合は暗号化時に即拒否
    src_dir = tmp_path / "src_stage"
    sub_dir = src_dir / "nested"
    sub_dir.mkdir(parents=True)
    escape_file = sub_dir / "evil.txt"
    escape_file.write_text("secret", encoding="utf-8")
    outside_target = tmp_path / "outside.txt"
    outside_target.write_text("outside", encoding="utf-8")

    orig_resolve = Path.resolve

    def _spoof_resolve(self: Path, *args, **kwargs) -> Path:
        if self == escape_file:
            return orig_resolve(outside_target, *args, **kwargs)
        return orig_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", _spoof_resolve)
    with pytest.raises(CryptoArchiveError, match="シンボリックリンク|範囲外"):
        encrypt_directory_to_archive(
            src_dir,
            tmp_path / "out.cgbak",
            "StrongPass#2027",
            archive_type="bcp_backup",
        )
    monkeypatch.undo()

    # 2. 展開途中（1件目成功→2件目 symlink 拒否）で 1件目の半端ファイルが完全ロールバックされること
    from src import crypto_archive as ca_mod

    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w:gz") as tf:
        ok_data = b"clean content"
        info1 = tarfile.TarInfo("first_ok.txt")
        info1.size = len(ok_data)
        tf.addfile(info1, io.BytesIO(ok_data))

        bad_link = tarfile.TarInfo("second_bad_link")
        bad_link.type = tarfile.SYMTYPE
        bad_link.linkname = "/etc/passwd"
        tf.addfile(bad_link)

    dest_dir = tmp_path / "dest_clean"
    dest_dir.mkdir()
    with pytest.raises(CryptoArchiveError):
        ca_mod._extract_tar_safely(tar_buf.getvalue(), dest_dir)
    assert list(dest_dir.iterdir()) == []


def test_audit_policy_bounds_prune_release_floor_and_csv_formula_guard(tmp_path: Path) -> None:
    """保持日数上限・不正プラン・prune リリース下限保護・CSV数式インジェクション対策・連番同期を検証する."""
    # 1. 保持日数上限超過および未知プランは安全フォールバック
    bad_days = tmp_path / "policy_days.json"
    bad_days.write_text(json.dumps({"plan": "standard", "audit_retention_days": 999999}), encoding="utf-8")
    p_days = load_plan_policy(bad_days)
    assert p_days.is_fallback is True and p_days.audit_retention_days == 1825

    bad_plan = tmp_path / "policy_plan.json"
    bad_plan.write_text(json.dumps({"plan": "enterprise_ultra", "audit_retention_days": 30}), encoding="utf-8")
    p_plan = load_plan_policy(bad_plan)
    assert p_plan.is_fallback is True and p_plan.plan == "standard"

    # 2. prune_expired_logs が release_floor_ts 違反時に誤削除をスキップすること
    base_ts = datetime(2027, 1, 1, 10, 0, 0, tzinfo=JST)
    future_release = datetime(2027, 2, 1, 0, 0, 0, tzinfo=JST)
    logger = AuditLogger(
        db_path=tmp_path / "audit_prune.db",
        enforce_clock_guard=False,
        release_floor_provider=lambda: (future_release, "RELEASE_INFO.txt"),
    )
    logger.log_event(action="LOGIN", status="PASS", operator_id="adm1", operator_name="管理者", timestamp=base_ts)
    direct_policy = PlanPolicy(plan="direct", audit_retention_days=7, description="直販プラン")
    prune_res = logger.prune_expired_logs(
        policy=direct_policy,
        now=base_ts + timedelta(days=15),
        enforce_clock_guard=True,
    )
    assert prune_res.pruned_count == 0
    assert prune_res.skipped_reason == "clock_release_floor_guard"

    # 3. 監査提出用 CSV の数式インジェクション無害化 ＋ CSV/検証レポート連番同期
    exp_logger = AuditLogger(db_path=tmp_path / "audit_csv.db", enforce_clock_guard=False)
    exp_logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="=CMD|' /C calc'!A0.txt",
        note="@SUM(A1:A10)",
        operator_id="+admin",
        operator_name="-evil",
        timestamp=base_ts,
    )
    usb_dir = tmp_path / "audit_usb"
    out_dir = usb_dir / "監査ログ_出力"
    out_dir.mkdir(parents=True)
    # 先に検証レポート側だけ衝突させて連番同期を確認
    (out_dir / "audit_verify_report_20270101.txt").write_text("existing", encoding="utf-8")

    exp_res = exp_logger.export_audit_package(
        usb_dir,
        operator_id="adm1",
        operator_name="管理者",
        operator_role="admin",
        now=base_ts,
        policy=direct_policy,
    )
    assert exp_res.csv_path.name == "audit_log_20270101_20270101_2.csv"
    assert exp_res.report_path.name == "audit_verify_report_20270101_2.txt"

    with exp_res.csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 1
    assert rows[0]["filename"].startswith("'=")
    assert rows[0]["note"].startswith("'@")
    assert rows[0]["operator_id"].startswith("'+")
    assert rows[0]["operator_name"].startswith("'-")


def test_kiosk_lib_ssot_audit_sync_and_bootkey_automount_check(tmp_path: Path) -> None:
    """lib-kiosk.sh 統一・audit-kiosk.sh 監査網羅性・automount 起動鍵シリアル照合を検証する."""
    lib_path = KIOSK_DIR / "lib-kiosk.sh"
    assert lib_path.is_file()

    # 11 本のキオスク管理スクリプトが lib-kiosk.sh を source していること
    sourced_scripts = [
        "audit-kiosk.sh",
        "setup-os-hardening.sh",
        "setup-usb-automount.sh",
        "setup-grub-lock.sh",
        "setup-chrome-policy.sh",
        "setup-usbguard.sh",
        "cleanup-legacy-eval.sh",
        "setup-kiosk-accounts.sh",
        "setup-kiosk-all.sh",
        "setup-kiosk-services.sh",
        "setup-gnome-kiosk.sh",
    ]
    for name in sourced_scripts:
        txt = (KIOSK_DIR / name).read_text(encoding="utf-8")
        assert 'source "$SCRIPT_DIR/lib-kiosk.sh"' in txt, f"{name} does not source lib-kiosk.sh"
        assert "require_root()" not in txt, f"{name} still defines duplicate require_root()"

    # audit-kiosk.sh の多層監査同期（root強制・0700/0600・|エスケープ・40_custom権限・kvm・6 sysctl・auditd・27 Chromeキー・--with-lynis警告）
    audit_txt = (KIOSK_DIR / "audit-kiosk.sh").read_text(encoding="utf-8")
    for token in (
        "require_root",
        'install -d -o root -g root -m 0700 "$REPORT_DIR"',
        "chmod 0600",
        'safe_detail="${detail//|/\\\\|}"',
        'custom40_mode="$(stat -c',
        "ollama docker kvm",
        "fs.protected_hardlinks=1",
        "fs.protected_symlinks=1",
        "auditd.service",
        "avahi-daemon.socket",
        "cups-browsed.service",
        "DefaultWebBluetoothGuardSetting",
        "BackgroundModeEnabled",
        "lynis コマンドが見つかりません",
        'detect_safe_usb_dir "$USB_DIR"',
    ):
        assert token in audit_txt, f"Missing audit-kiosk.sh check: {token}"

    # setup-os-hardening.sh の全ユーザー共通 local.d から WM ロック（close=@as []）が分離されていること
    hard_txt = (KIOSK_DIR / "setup-os-hardening.sh").read_text(encoding="utf-8")
    assert "close=@as []" not in hard_txt

    # lib-kiosk.sh の detect_safe_usb_dir が明示 --usb-dir の CG_BOOTKEY 拒否＆不正パス即時失敗を行うこと
    lib_txt = lib_path.read_text(encoding="utf-8")
    assert 'basename -- "$explicit_dir"' in lib_txt
    assert "local _kiosk_var_name" in lib_txt

    # setup-usb-automount.sh が --no-root 検証・lsblk フォールバック・/etc/cleangate/bootkey-slots.json 全スロット照合を持つこと
    auto_txt = (KIOSK_DIR / "setup-usb-automount.sh").read_text(encoding="utf-8")
    assert "--no-root" in auto_txt
    assert "lsblk -no SERIAL" in auto_txt
    assert "/etc/cleangate/bootkey-slots.json" in auto_txt
    assert "bootkey-ledger.json" not in auto_txt
    m_py = re.search(r"python3 - /etc/cleangate/bootkey-slots\.json.*?<<'PYEOF'\n(.*?)\nPYEOF\b", auto_txt, flags=re.DOTALL)
    assert m_py is not None
    ledger_check_code = m_py.group(1)

    ledger_file = tmp_path / "bootkey-slots.json"
    ledger_file.write_text(
        json.dumps(
            {
                "slots": {
                    "1": {"role": "primary", "status": "active", "usb_serial": "BK_ACTIVE_01"},
                    "2": {"role": "spare", "status": "revoked", "usb_serial": "BK_REVOKED_02"},
                }
            }
        ),
        encoding="utf-8",
    )
    p_match = subprocess.run([sys.executable, "-c", ledger_check_code, str(ledger_file), "BK_ACTIVE_01"], capture_output=True)
    assert p_match.returncode == 0
    p_revoked = subprocess.run([sys.executable, "-c", ledger_check_code, str(ledger_file), "BK_REVOKED_02"], capture_output=True)
    assert p_revoked.returncode == 0
    p_other = subprocess.run([sys.executable, "-c", ledger_check_code, str(ledger_file), "DATA_USB_99"], capture_output=True)
    assert p_other.returncode != 0
