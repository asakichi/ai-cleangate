"""Phase 1〜2 リファクタリング基盤（src/common.py・再認証共通化・SQL時計参照・一括削除・モジュール同期）の検証テスト."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import sqlite3

import pytest

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import (
    CLOCK_UNTRUSTED_MARKER,
    AuditLogger,
    _compute_clock_reference_from_rows,
)
from src.auth import AuthStore, verify_admin_reauth
import src.bcp_backup as bcp_backup_mod
from src.bcp_backup import create_bcp_backup, restore_bcp_backup
from src.common import (
    JST,
    OperatorContext,
    compute_bytes_sha256,
    compute_file_sha256,
    compute_text_sha256,
    connect_sqlite,
    format_iso,
    iter_usb_candidate_files,
    now_jst,
    parse_iso,
    parse_sha256_sidecar_text,
    resolve_operator,
    unique_path,
    write_utf8_lf,
)
from src.config import LOCAL_DICT_PATH, DataPaths
from src.network_status import LINUX_NET_MODULES
import src.pipeline as pipeline_mod
from src.pipeline import finalize_and_export_to_usb, ingest_uploaded_file
import src.ui_components as ui_components


def test_common_time_operator_hash_and_io_helpers(tmp_path: Path, make_jst) -> None:
    """時刻・操作者コンテキスト・SQLite・ハッシュ・サイドカー・一意パス・USB探索の共通基盤を検証."""
    naive = datetime(2026, 12, 25, 10, 0, 0)
    utc_dt = datetime(2026, 12, 25, 1, 0, 0, tzinfo=timezone.utc)
    assert format_iso(now_jst(naive)) == "2026-12-25T10:00:00+09:00"
    assert format_iso(now_jst(utc_dt)) == "2026-12-25T10:00:00+09:00"
    assert parse_iso("2026-12-25T10:00:00+09:00") == make_jst(2026, 12, 25, 10, 0, 0)
    assert parse_iso("2026-12-25T10:00:00") == make_jst(2026, 12, 25, 10, 0, 0)
    assert parse_iso("not-a-timestamp") is None
    assert parse_iso("") is None

    # OperatorContext 正規化・後方互換解決
    assert resolve_operator().as_kwargs() == {
        "operator_id": "SYSTEM",
        "operator_name": "システム",
        "operator_role": "system",
    }
    ctx = OperatorContext(operator_id=" admin01 ", operator_name="", operator_role="admin")
    norm = resolve_operator(ctx)
    assert norm.operator_id == "admin01"
    assert norm.operator_name == "admin01"
    assert norm.operator_role == "admin"

    # SQLite 共通接続 PRAGMA
    db_file = tmp_path / "common_test.db"
    with closing(connect_sqlite(db_file, timeout=3.0)) as conn:
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA foreign_keys;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout;").fetchone()[0]) == 3000

    # UTF-8 LF / SHA-256 / サイドカー
    sample_file = tmp_path / "sample.txt"
    write_utf8_lf(sample_file, "一行目\r\n二行目\r三行目")
    assert compute_file_sha256(sample_file) == compute_text_sha256("一行目\n二行目\n三行目")
    assert compute_bytes_sha256(sample_file.read_bytes()) == compute_file_sha256(sample_file)

    digest = compute_file_sha256(sample_file)
    assert parse_sha256_sidecar_text(f"{digest}  sample.txt\n") == digest
    with pytest.raises(ValueError):
        parse_sha256_sidecar_text("   ")
    with pytest.raises(ValueError):
        parse_sha256_sidecar_text("not-a-hex-digest  sample.txt")

    # 一意パス連番生成
    p1 = unique_path(tmp_path, "out", ".txt")
    assert p1.name == "out.txt"
    p1.write_text("1", encoding="utf-8")
    p2 = unique_path(tmp_path, "out", ".txt")
    assert p2.name == "out_2.txt"
    p2.write_text("2", encoding="utf-8")
    assert unique_path(tmp_path, "out", ".txt").name == "out_3.txt"

    # USB 探索重複除外・逆順
    usb = tmp_path / "USB"
    (usb / "SUB").mkdir(parents=True)
    f_a = usb / "SUB" / "a.json"
    f_b = usb / "b.json"
    f_c = usb / "SUB" / "c.txt"
    f_a.write_text("{}", encoding="utf-8")
    f_b.write_text("{}", encoding="utf-8")
    f_c.write_text("txt", encoding="utf-8")
    found = iter_usb_candidate_files(subdirs=("SUB", "", "SUB"), suffixes={".json"}, usb_mounts=[usb])
    assert found == [f_a, f_b]


def test_verify_admin_reauth_unifies_locked_sec_and_permission_guard(tmp_path: Path, make_jst) -> None:
    """管理者 PIN 再認証共通化：権限違反遮断およびロックアウト時の locked_sec 記録統一を検証."""
    db_path = tmp_path / "audit.db"
    auth = AuthStore(db_path)
    logger = AuditLogger(db_path, enforce_clock_guard=False)

    t0 = make_jst(2026, 12, 25, 10, 0, 0)
    auth.create_initial_admin("admin01", "管理 太郎", "1234", now=t0)
    auth.add_user("op01", "一般 花子", "operator", "5678", actor_id="admin01", now=t0)

    # 1. 一般担当者は PIN が合っていても PermissionError
    with pytest.raises(PermissionError):
        verify_admin_reauth(
            auth,
            logger,
            operator_id="op01",
            admin_pin="5678",
            required_permission="manage_backup",
            context="bcp_restore_reauth",
            now=t0,
        )

    # 2. 管理者が 5 回連続失敗すると BLOCKED + locked_sec が監査ログに記録される
    for attempt in range(5):
        res = verify_admin_reauth(
            auth,
            logger,
            operator_id="admin01",
            admin_pin="0000",
            required_permission="manage_backup",
            context="bcp_restore_reauth",
            now=t0 + timedelta(seconds=attempt),
        )
        assert res.ok is False
        assert res.auth_failed is True

    logs = logger.fetch_recent(10, action="LOGIN_FAIL")
    assert logs[0]["status"] == "BLOCKED"
    assert "context=bcp_restore_reauth" in logs[0]["note"]
    assert "locked_sec=" in logs[0]["note"]
    assert logs[0]["operator_name"] == "管理 太郎"


def test_sql_clock_reference_matches_full_row_scan_and_handles_fallback(tmp_path: Path, make_jst) -> None:
    """SQL 集約版 _read_clock_reference_in_tx が Python 全行走査と完全一致し、破損時も安全フォールバックすることを検証."""
    db_path = tmp_path / "audit.db"
    logger = AuditLogger(db_path, enforce_clock_guard=False)

    # 1. 未来誤設定ログ → 巻き戻し TIME_ADJUST アンカー → 通常ログ → 非信頼行・CLOCK_ANOMALY 混在
    logger.log_event(action="LOGIN_OK", status="PASS", timestamp=make_jst(2027, 5, 1, 10, 0, 0))
    logger.log_event(action="CLOCK_ANOMALY", status="BLOCKED", timestamp=make_jst(2020, 1, 1, 0, 0, 0))
    logger.log_event(action="TIME_ADJUST", status="ERROR", timestamp=make_jst(2028, 1, 1, 0, 0, 0))
    logger.log_event(action="TIME_ADJUST", status="PASS", timestamp=make_jst(2026, 12, 25, 9, 0, 0))
    logger.log_event(action="ANONYMIZE", status="PASS", timestamp=make_jst(2026, 12, 25, 10, 30, 0))
    logger.log_event(
        action="LOGIN_OK",
        status="PASS",
        note=CLOCK_UNTRUSTED_MARKER,
        timestamp=make_jst(2029, 1, 1, 0, 0, 0),
    )

    sql_ref = logger.get_clock_reference_state()
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute("SELECT id, timestamp, action, status, note FROM audit_logs ORDER BY id ASC").fetchall()]
    py_ref = _compute_clock_reference_from_rows(rows)

    assert sql_ref.trusted_latest_ts == py_ref.trusted_latest_ts == make_jst(2026, 12, 25, 10, 30, 0)
    assert sql_ref.latest_anchor_id == py_ref.latest_anchor_id
    assert sql_ref.latest_check_or_adjust_ts == py_ref.latest_check_or_adjust_ts == make_jst(2026, 12, 25, 9, 0, 0)
    assert sql_ref.latest_check_or_adjust_action == "TIME_ADJUST"
    assert sql_ref.oldest_trusted_ts == py_ref.oldest_trusted_ts == make_jst(2026, 12, 25, 9, 0, 0)

    # 2. 不正タイムスタンプ文字列が DB へ混入しても安全フォールバックで破損行をスキップ
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.execute(
            """
            INSERT INTO audit_logs (
                timestamp, operator_id, operator_name, operator_role,
                action, status, filename, input_sha256, output_sha256,
                dictionary_sha256, entity_counts_json, recheck_warnings_count,
                manual_edited, processing_ms, note, prev_hash, entry_hash
            ) VALUES ('ZZZZ-BROKEN', 'SYSTEM', 'システム', 'system', 'ANONYMIZE', 'PASS', '', '', '', '', '{}', 0, 0, 0, '', 'x', 'y')
            """
        )
        conn.commit()

    fallback_ref = logger.get_clock_reference_state()
    assert fallback_ref.trusted_latest_ts == make_jst(2026, 12, 25, 10, 30, 0)


def test_finalize_export_scans_usb_once_for_multiple_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """複数ファイル一括搬出＋元ファイル自動削除 ON 時に USB 走査が 1 回だけで完結することを検証."""
    paths = DataPaths(tmp_path / "DATA")
    usb = tmp_path / "USB"
    (usb / "案件A").mkdir(parents=True)
    (usb / "別フォルダ").mkdir(parents=True)

    f1_bytes = "電話: 090-1111-2222 / 宝塚NPOセンター".encode("utf-8")
    f2_bytes = "電話: 090-3333-4444 / 逆瀬川駅".encode("utf-8")
    (usb / "案件A" / "doc1.txt").write_bytes(f1_bytes)
    (usb / "案件A" / "doc2.txt").write_bytes(f2_bytes)
    (usb / "別フォルダ" / "doc1.txt").write_bytes("別内容のため削除禁止".encode("utf-8"))

    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    logger = AuditLogger(paths.audit_db, enforce_clock_guard=False)
    op = OperatorContext(operator_id="op01", operator_name="担当 太郎", operator_role="operator")

    assert ingest_uploaded_file("doc1.txt", f1_bytes, engine, logger, paths=paths, operator=op).success
    assert ingest_uploaded_file("doc2.txt", f2_bytes, engine, logger, paths=paths, operator=op).success

    call_count = 0
    orig_indexer = pipeline_mod._index_usb_candidate_paths

    def _counting_indexer(usb_mount: Path, target_names: set[str]) -> dict[str, list[Path]]:
        nonlocal call_count
        call_count += 1
        return orig_indexer(usb_mount, target_names)

    monkeypatch.setattr(pipeline_mod, "_index_usb_candidate_paths", _counting_indexer)

    summary = finalize_and_export_to_usb(
        usb,
        logger,
        local_dict_source=engine.dictionary,
        delete_usb_source=True,
        paths=paths,
        operator=op,
    )
    assert call_count == 1
    assert summary.exported_count == 2
    assert summary.deleted_source_count == 2
    assert not (usb / "案件A" / "doc1.txt").exists()
    assert not (usb / "案件A" / "doc2.txt").exists()
    assert (usb / "別フォルダ" / "doc1.txt").exists()


def test_bcp_rollback_failure_is_reported_not_silenced(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    make_jst,
) -> None:
    """BCP 復元失敗時に自動ロールバックも失敗した場合、エラー内容と退避先が返却メッセージへ明示されることを検証."""
    paths = DataPaths(tmp_path / "DATA")
    paths.ensure_dirs()
    usb = tmp_path / "USB"
    usb.mkdir()
    policy = tmp_path / "plan_policy.json"
    policy.write_text('{"plan":"standard","audit_retention_days":1825}', encoding="utf-8")

    t0 = make_jst(2026, 12, 25, 10, 0, 0)
    auth = AuthStore(paths.audit_db)
    auth.create_initial_admin("admin01", "管理 太郎", "1234", now=t0)
    logger = AuditLogger(paths.audit_db, policy_path=policy, enforce_clock_guard=False)
    logger.log_event(action="LOGIN_OK", status="PASS", operator_id="admin01", operator_name="管理 太郎", operator_role="admin", timestamp=t0)

    exp = create_bcp_backup(
        usb,
        logger,
        auth,
        passphrase="Strong-BCP-Passphrase-2026!",
        admin_pin="1234",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        paths=paths,
        plan_policy_path=policy,
        now=t0 + timedelta(minutes=1),
    )
    assert exp.ok and exp.archive_path is not None

    orig_backup = bcp_backup_mod._sqlite_online_backup

    def _failing_on_live_write(src_db: Path, dst_db: Path, *, finalize_delete_journal: bool = False) -> None:
        # 事前退避（pre_restore_dir 向け）は通すが、本番 DB 上書きおよびロールバック書き込みは失敗させる
        if dst_db == paths.audit_db:
            raise OSError("simulated disk write error")
        orig_backup(src_db, dst_db, finalize_delete_journal=finalize_delete_journal)

    monkeypatch.setattr(bcp_backup_mod, "_sqlite_online_backup", _failing_on_live_write)

    rst = restore_bcp_backup(
        exp.archive_path,
        "Strong-BCP-Passphrase-2026!",
        admin_operator_id="admin01",
        admin_pin="1234",
        is_initial_setup=False,
        paths=paths,
        plan_policy_path=policy,
        local_release_info=None,
        now=t0 + timedelta(minutes=2),
    )
    assert rst.ok is False
    assert "自動ロールバック中に一部エラーが発生しました" in rst.message
    assert "退避先:" in rst.message
    assert rst.pre_restore_backup_dir is not None


def test_airgap_script_modules_synced_and_dead_ui_removed() -> None:
    """cleangate-airgap.sh と network_status.py のモジュール完全同期、旧デッド UI 削除、配布リスト同期を検証."""
    root = Path(__file__).resolve().parent.parent

    # 1. cleangate-airgap.sh の NET_MODULES == src/network_status.py の LINUX_NET_MODULES
    airgap_txt = (root / "scripts" / "cleangate-airgap.sh").read_text(encoding="utf-8")
    m = re.search(r"NET_MODULES=\((.*?)\)", airgap_txt, flags=re.S)
    assert m is not None
    script_modules = set(re.findall(r'"([a-z0-9_]+)"', m.group(1)))
    assert script_modules == set(LINUX_NET_MODULES)

    # 2. 旧 UI の完全デッドコードが削除されていること
    assert not hasattr(ui_components, "MODERN_CSS")
    assert not hasattr(ui_components, "render_header")

    # 3. 配布ホワイトリストに本テストと sample_06 が含まれていること（開発リポジトリのみ検証）
    bundle_path = root / "scripts" / "cleangate-bundle.ps1"
    if bundle_path.is_file() or (root / ".git").exists():
        bundle_txt = bundle_path.read_text(encoding="utf-8")
        assert '"tests/test_common.py"' in bundle_txt
        assert '"tests/sample_data/sample_06_sjis_crlf.txt"' in bundle_txt
