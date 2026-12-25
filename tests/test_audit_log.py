"""Step B 監査ログ高度化・ハッシュチェーン・旧DB移行・保持ローテーション・提出出力テスト."""

from __future__ import annotations

from contextlib import closing
import csv
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

import pytest

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import (
    AUDIT_CSV_COLUMNS,
    GENESIS_HASH,
    LEGACY_MARKER,
    AuditLogger,
    PlanPolicy,
    compute_bytes_sha256,
    compute_sha256,
    load_plan_policy,
    resolve_export_date_range,
)
from src.config import (
    LOCAL_DICT_PATH,
    PLAN_POLICY_PATH,
    USB_AUDIT_EXPORT_DIRNAME,
    USB_OUTPUT_DIRNAME,
    DataPaths,
)
from src.pipeline import (
    finalize_and_collect_downloads,
    finalize_and_export_to_usb,
    ingest_uploaded_file,
    list_pending_reviews,
    save_item_review,
)
from src.ui_components import render_audit_policy_card, render_audit_verify_banner

JST = timezone(timedelta(hours=9))


def test_plan_policy_loading_and_fallback(tmp_path: Path) -> None:
    """config/plan_policy.json の正常読込・直販プラン・欠損/破損時フォールバックを検証."""
    # リポジトリ同梱の標準設定
    default_policy = load_plan_policy(PLAN_POLICY_PATH)
    assert default_policy.plan == "standard"
    assert default_policy.audit_retention_days == 1825
    assert default_policy.is_fallback is False

    # 直販プラン（7日間）
    direct_path = tmp_path / "direct_policy.json"
    direct_path.write_text(
        json.dumps(
            {
                "plan": "direct",
                "audit_retention_days": 7,
                "description": "直販プラン（7日間ローテーション）",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    direct_policy = load_plan_policy(direct_path)
    assert direct_policy.plan == "direct"
    assert direct_policy.audit_retention_days == 7
    assert direct_policy.is_fallback is False

    # ファイル欠損時は安全側（1825日）へフォールバック
    missing_policy = load_plan_policy(tmp_path / "missing.json")
    assert missing_policy.plan == "standard"
    assert missing_policy.audit_retention_days == 1825
    assert missing_policy.is_fallback is True

    # 不正 JSON / 不正値も安全側へフォールバック
    broken_path = tmp_path / "broken.json"
    broken_path.write_text("{broken", encoding="utf-8")
    assert load_plan_policy(broken_path).is_fallback is True

    invalid_days_path = tmp_path / "invalid_days.json"
    invalid_days_path.write_text(
        json.dumps({"plan": "direct", "audit_retention_days": False}),
        encoding="utf-8",
    )
    assert load_plan_policy(invalid_days_path).audit_retention_days == 1825
    assert load_plan_policy(invalid_days_path).is_fallback is True


def test_hash_chain_verification_and_tamper_detection(tmp_path: Path) -> None:
    """ハッシュチェーン連結・正常検証（AUDIT_VERIFY記録）・4種の改ざん検知を検証."""
    db_path = tmp_path / "audit.db"
    logger = AuditLogger(db_path)
    t0 = datetime(2026, 12, 1, 9, 0, 0, tzinfo=JST)

    id1 = logger.log_event(
        action="LOGIN_OK",
        status="PASS",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        timestamp=t0,
    )
    id2 = logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="report.txt",
        input_sha256="in_hash_1",
        dictionary_sha256="dict_hash_1",
        entity_counts={"PERSON": 2},
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        timestamp=t0 + timedelta(minutes=1),
    )
    id3 = logger.log_event(
        action="APPROVE_EXPORT",
        status="PASS",
        filename="report.txt",
        input_sha256="in_hash_1",
        output_sha256="out_hash_1",
        dictionary_sha256="dict_hash_1",
        manual_edited=True,
        note="output=report_安全化.txt",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        timestamp=t0 + timedelta(minutes=2),
    )

    rows = logger.fetch_by_date_range()
    assert [r["id"] for r in rows] == [id1, id2, id3]
    assert rows[0]["prev_hash"] == GENESIS_HASH
    assert rows[1]["prev_hash"] == rows[0]["entry_hash"]
    assert rows[2]["prev_hash"] == rows[1]["entry_hash"]
    assert rows[2]["manual_edited"] == 1

    # 正常検証 ＋ AUDIT_VERIFY 追記後も再検証 PASS
    v1 = logger.verify_chain(
        record_audit=True,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        now=t0 + timedelta(minutes=3),
    )
    assert v1.ok is True
    assert v1.total_rows == 3
    assert v1.verified_rows == 3
    assert v1.legacy_rows == 0
    assert v1.tampered_ids == ()

    v2 = logger.verify_chain(record_audit=False, now=t0 + timedelta(minutes=4))
    assert v2.ok is True
    assert v2.total_rows == 4

    # 改ざんケース①: 2行目の note を SQLite 直接 UPDATE で書き換え
    db_copy1 = tmp_path / "tamper_update.db"
    db_copy1.write_bytes(db_path.read_bytes())
    with closing(sqlite3.connect(str(db_copy1))) as conn:
        conn.execute("UPDATE audit_logs SET note = '改ざん済み' WHERE id = ?", (id2,))
        conn.commit()
    res_upd = AuditLogger(db_copy1).verify_chain()
    assert res_upd.ok is False
    assert id2 in res_upd.tampered_ids

    # 改ざんケース②: 途中行（id2）を直接 DELETE
    db_copy2 = tmp_path / "tamper_delete_mid.db"
    db_copy2.write_bytes(db_path.read_bytes())
    with closing(sqlite3.connect(str(db_copy2))) as conn:
        conn.execute("DELETE FROM audit_logs WHERE id = ?", (id2,))
        conn.commit()
    res_del_mid = AuditLogger(db_copy2).verify_chain()
    assert res_del_mid.ok is False
    assert id3 in res_del_mid.tampered_ids

    # 改ざんケース③: 先頭行（id1）を直接 DELETE（RETENTION_PRUNE なし）
    db_copy3 = tmp_path / "tamper_delete_head.db"
    db_copy3.write_bytes(db_path.read_bytes())
    with closing(sqlite3.connect(str(db_copy3))) as conn:
        conn.execute("DELETE FROM audit_logs WHERE id = ?", (id1,))
        conn.commit()
    res_del_head = AuditLogger(db_copy3).verify_chain()
    assert res_del_head.ok is False
    assert id2 in res_del_head.tampered_ids

    # 改ざんケース④: チェーン開始後に LEGACY マーカー行を混入
    db_copy4 = tmp_path / "tamper_legacy_inject.db"
    db_copy4.write_bytes(db_path.read_bytes())
    with closing(sqlite3.connect(str(db_copy4))) as conn:
        conn.execute(
            """
            INSERT INTO audit_logs (
                timestamp, operator_id, operator_name, operator_role,
                action, status, filename, input_sha256, output_sha256,
                dictionary_sha256, entity_counts_json, recheck_warnings_count,
                manual_edited, processing_ms, note, prev_hash, entry_hash
            ) VALUES (?, 'SYSTEM', 'システム', 'system', 'FAKE', 'INFO', '', '', '', '', '{}', 0, 0, 0, '', ?, ?)
            """,
            ("2026-12-01T09:10:00+09:00", LEGACY_MARKER, LEGACY_MARKER),
        )
        conn.commit()
    res_leg = AuditLogger(db_copy4).verify_chain()
    assert res_leg.ok is False
    assert len(res_leg.tampered_ids) >= 1


def test_legacy_db_and_inplace_schema_migration(tmp_path: Path) -> None:
    """旧 DATA/02_Processing/audit_log.db 移行と Step A スキーマからのインプレース移行を検証."""
    # パターン A: 旧 MVP の 02_Processing/audit_log.db から新 DATA/db/audit.db へ自動移行
    paths = DataPaths(tmp_path / "DATA_A")
    paths.ensure_dirs()
    with closing(sqlite3.connect(str(paths.legacy_audit_db))) as old_conn:
        old_conn.execute(
            """
            CREATE TABLE audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                filename TEXT NOT NULL,
                file_sha256 TEXT NOT NULL,
                action TEXT NOT NULL,
                status TEXT NOT NULL,
                entity_counts_json TEXT NOT NULL,
                recheck_warnings_count INTEGER NOT NULL,
                processing_ms INTEGER NOT NULL,
                note TEXT NOT NULL
            )
            """
        )
        old_conn.execute(
            """
            INSERT INTO audit_logs (
                timestamp, filename, file_sha256, action, status,
                entity_counts_json, recheck_warnings_count, processing_ms, note
            ) VALUES
                ('2026-11-01T10:00:00+09:00', 'old1.txt', 'sha_old_1', 'ANONYMIZE', 'PASS', '{}', 0, 15, 'legacy1'),
                ('2026-11-02T11:00:00+09:00', 'old2.txt', 'sha_old_2', 'APPROVE', 'APPROVED', '{}', 0, 0, 'legacy2')
            """
        )
        old_conn.commit()

    logger_a = AuditLogger(paths.audit_db, legacy_db_path=paths.legacy_audit_db)
    # 旧 DB ファイル自体は非破壊で残ること
    assert paths.legacy_audit_db.is_file()

    # 新規レコードを追記すると GENESIS からハッシュチェーン開始
    logger_a.log_event(
        action="LOGIN_OK",
        status="PASS",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        timestamp=datetime(2026, 12, 25, 10, 0, 0, tzinfo=JST),
    )

    # 再初期化しても二重移行されないこと
    logger_a2 = AuditLogger(paths.audit_db, legacy_db_path=paths.legacy_audit_db)
    rows_a = logger_a2.fetch_by_date_range()
    assert len(rows_a) == 3
    assert rows_a[0]["input_sha256"] == "sha_old_1"
    assert rows_a[0]["prev_hash"] == LEGACY_MARKER
    assert rows_a[1]["prev_hash"] == LEGACY_MARKER
    assert rows_a[2]["prev_hash"] == GENESIS_HASH

    verify_a = logger_a2.verify_chain()
    assert verify_a.ok is True
    assert verify_a.legacy_rows == 2
    assert verify_a.verified_rows == 1

    # パターン B: Step A 時点の audit.db（operator_* あり・prev_hash なし）をインプレース移行
    db_b = tmp_path / "step_a_audit.db"
    with closing(sqlite3.connect(str(db_b))) as conn_b:
        conn_b.execute(
            """
            CREATE TABLE audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                operator_id TEXT NOT NULL DEFAULT 'SYSTEM',
                operator_name TEXT NOT NULL DEFAULT 'システム',
                operator_role TEXT NOT NULL DEFAULT 'system',
                filename TEXT NOT NULL DEFAULT '',
                file_sha256 TEXT NOT NULL DEFAULT '',
                action TEXT NOT NULL,
                status TEXT NOT NULL,
                entity_counts_json TEXT NOT NULL DEFAULT '{}',
                recheck_warnings_count INTEGER NOT NULL DEFAULT 0,
                processing_ms INTEGER NOT NULL DEFAULT 0,
                note TEXT NOT NULL DEFAULT ''
            )
            """
        )
        conn_b.execute(
            """
            INSERT INTO audit_logs (
                timestamp, operator_id, operator_name, operator_role,
                filename, file_sha256, action, status, note
            ) VALUES ('2026-12-25T11:00:00+09:00', 'emp001', '山田 太郎', 'operator', 'doc.txt', 'sha_step_a', 'ANONYMIZE', 'PASS', 'from_step_a')
            """
        )
        conn_b.commit()

    logger_b = AuditLogger(db_b)
    logger_b.log_event(
        action="LOGOUT",
        status="INFO",
        operator_id="emp001",
        operator_name="山田 太郎",
        operator_role="operator",
        timestamp=datetime(2026, 12, 25, 11, 5, 0, tzinfo=JST),
    )
    rows_b = logger_b.fetch_by_date_range()
    assert len(rows_b) == 2
    assert rows_b[0]["id"] == 1
    assert rows_b[0]["input_sha256"] == "sha_step_a"
    assert rows_b[0]["operator_id"] == "emp001"
    assert rows_b[0]["prev_hash"] == LEGACY_MARKER
    assert rows_b[1]["prev_hash"] == GENESIS_HASH
    vb = logger_b.verify_chain()
    assert vb.ok is True
    assert vb.legacy_rows == 1
    assert vb.verified_rows == 1


def test_retention_prune_standard_direct_and_safety_guards(tmp_path: Path) -> None:
    """直販7日・標準5年ローテーション・複数回実行・全件期限切れ・時刻異常/改ざん安全弁を検証."""
    direct_policy = PlanPolicy(
        plan="direct",
        audit_retention_days=7,
        description="直販プラン（7日間ローテーション）",
    )
    standard_policy = PlanPolicy(
        plan="standard",
        audit_retention_days=1825,
        description="標準プラン（5年間保持）",
    )

    db_direct = tmp_path / "direct_audit.db"
    logger = AuditLogger(db_direct)
    base = datetime(2026, 12, 20, 12, 0, 0, tzinfo=JST)

    # 10日前・9日前・8日前（期限切れ3件）＋ 3日前・当日（残存2件）
    for days_ago in (10, 9, 8, 3, 0):
        logger.log_event(
            action="ANONYMIZE",
            status="PASS",
            filename=f"f_{days_ago}.txt",
            timestamp=base - timedelta(days=days_ago),
        )

    # 安全弁①: 未来飛び（31日先）は誤消去を防ぐためスキップ
    res_future = logger.prune_expired_logs(policy=direct_policy, now=base + timedelta(days=31))
    assert res_future.pruned_count == 0
    assert res_future.skipped_reason == "clock_future_jump_guard"
    assert len(logger.fetch_by_date_range()) == 5

    # 安全弁②: 巻き戻し（最新ログより過去）はスキップ
    res_back = logger.prune_expired_logs(policy=direct_policy, now=base - timedelta(days=1))
    assert res_back.pruned_count == 0
    assert res_back.skipped_reason == "clock_rollback_guard"

    # 正常ローテーション 1回目（直販7日 ➔ 古い3件削除＋RETENTION_PRUNE追記）
    res1 = logger.prune_expired_logs(policy=direct_policy, now=base)
    assert res1.pruned_count == 3
    assert res1.pruned_until_id == 3
    assert res1.checkpoint_id is not None
    assert res1.skipped_reason == ""

    rows_after1 = logger.fetch_by_date_range()
    assert len(rows_after1) == 3  # 残存2件 + RETENTION_PRUNE 1件
    assert rows_after1[-1]["action"] == "RETENTION_PRUNE"
    v_after1 = logger.verify_chain(now=base)
    assert v_after1.ok is True
    assert v_after1.pruned_checkpoint_count == 1

    # 同日再実行しても追加削除・重複チェックポイントは増えない
    res1_again = logger.prune_expired_logs(policy=direct_policy, now=base + timedelta(minutes=5))
    assert res1_again.pruned_count == 0
    assert res1_again.checkpoint_id is None

    # 悪意で残存最古行（id=4）を手動削除すると RETENTION_PRUNE チェックポイントと不一致になり改ざん検知
    db_tampered = tmp_path / "direct_tampered.db"
    db_tampered.write_bytes(db_direct.read_bytes())
    with closing(sqlite3.connect(str(db_tampered))) as conn:
        conn.execute("DELETE FROM audit_logs WHERE id = ?", (rows_after1[0]["id"],))
        conn.commit()
    tampered_logger = AuditLogger(db_tampered)
    assert tampered_logger.verify_chain().ok is False
    # 安全弁③: 改ざん状態の DB はローテーションで証拠隠滅しない
    res_tampered_prune = tampered_logger.prune_expired_logs(
        policy=direct_policy, now=base + timedelta(days=10)
    )
    assert res_tampered_prune.pruned_count == 0
    assert res_tampered_prune.skipped_reason == "integrity_error"

    # 2回目ローテーション（10日後：全既存行が期限切れ ➔ 新 RETENTION_PRUNE 1行のみ残存し検証 PASS）
    t2 = base + timedelta(days=10)
    res2 = logger.prune_expired_logs(policy=direct_policy, now=t2)
    assert res2.pruned_count == 3
    rows_after2 = logger.fetch_by_date_range()
    assert len(rows_after2) == 1
    assert rows_after2[0]["action"] == "RETENTION_PRUNE"
    assert logger.verify_chain(now=t2).ok is True

    # 標準プラン（5年間 = 1825日）：1824日前は保持、1826日前のみ削除（安全弁は直近ログありで通過）
    db_std = tmp_path / "std_audit.db"
    std_logger = AuditLogger(db_std)
    std_logger.log_event(action="ANONYMIZE", status="PASS", filename="old_1826.txt", timestamp=base - timedelta(days=1826))
    std_logger.log_event(action="ANONYMIZE", status="PASS", filename="keep_1824.txt", timestamp=base - timedelta(days=1824))
    std_logger.log_event(action="LOGIN_OK", status="PASS", timestamp=base)

    res_std = std_logger.prune_expired_logs(policy=standard_policy, now=base)
    assert res_std.pruned_count == 1
    remaining_names = [r["filename"] for r in std_logger.fetch_by_date_range()]
    assert "old_1826.txt" not in remaining_names
    assert "keep_1824.txt" in remaining_names
    assert std_logger.verify_chain(now=base).ok is True


def test_export_audit_package_csv_report_and_date_presets(tmp_path: Path) -> None:
    """期間プリセット計算・USB:/監査ログ_出力/ への CSV＋検証レポート出力・AUDIT_EXPORT 記録を検証."""
    # 1. 期間プリセット解決（通常月・年度跨ぎ1月・逆転エラー）
    assert resolve_export_date_range("this_month", today=date(2026, 12, 25)) == (
        date(2026, 12, 1),
        date(2026, 12, 25),
    )
    assert resolve_export_date_range("last_month", today=date(2026, 1, 15)) == (
        date(2025, 12, 1),
        date(2025, 12, 31),
    )
    assert resolve_export_date_range("this_fiscal_year", today=date(2026, 12, 25)) == (
        date(2026, 4, 1),
        date(2026, 12, 25),
    )
    assert resolve_export_date_range("this_fiscal_year", today=date(2027, 2, 10)) == (
        date(2026, 4, 1),
        date(2027, 2, 10),
    )
    assert resolve_export_date_range("all", today=date(2026, 12, 25)) == (None, None)
    with pytest.raises(ValueError):
        resolve_export_date_range(
            "custom",
            custom_from=date(2026, 12, 25),
            custom_to=date(2026, 12, 1),
        )

    # 2. エクスポート実測検証
    db_path = tmp_path / "audit.db"
    usb_mount = tmp_path / "USB"
    usb_mount.mkdir()
    logger = AuditLogger(db_path)

    # 11月分（期間外）と 12月分（通常操作＋CLOCK_ANOMALY＋TIME_ADJUST）を投入
    logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="nov.txt",
        input_sha256="sha_nov",
        operator_id="emp001",
        operator_name="山田 太郎",
        operator_role="operator",
        timestamp=datetime(2026, 11, 20, 10, 0, 0, tzinfo=JST),
    )
    logger.log_event(
        action="CLOCK_ANOMALY",
        status="BLOCKED",
        note="rollback_detected",
        operator_id="SYSTEM",
        operator_name="システム",
        operator_role="system",
        timestamp=datetime(2026, 12, 10, 9, 0, 0, tzinfo=JST),
    )
    logger.log_event(
        action="TIME_ADJUST",
        status="INFO",
        note="diff_sec=+125",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        timestamp=datetime(2026, 12, 10, 9, 5, 0, tzinfo=JST),
    )
    logger.log_event(
        action="APPROVE_EXPORT",
        status="PASS",
        filename="dec.txt",
        input_sha256="sha_dec_in",
        output_sha256="sha_dec_out",
        dictionary_sha256="sha_dict",
        manual_edited=True,
        operator_id="emp001",
        operator_name="山田 太郎",
        operator_role="operator",
        timestamp=datetime(2026, 12, 15, 14, 0, 0, tzinfo=JST),
    )

    export_now = datetime(2026, 12, 25, 13, 0, 0, tzinfo=JST)
    res = logger.export_audit_package(
        usb_mount,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        date_from=date(2026, 12, 1),
        date_to=date(2026, 12, 25),
        now=export_now,
    )

    assert res.dest_dir == usb_mount / USB_AUDIT_EXPORT_DIRNAME
    assert res.csv_path.name == "audit_log_20261201_20261225.csv"
    assert res.report_path.name == "audit_verify_report_20261225.txt"
    assert res.exported_count == 3
    assert res.verification.ok is True
    assert res.csv_sha256 == compute_sha256(res.csv_path)

    # CSV は UTF-8 BOM あり・16 カラム規定一致・11月分が含まれないこと
    csv_raw = res.csv_path.read_bytes()
    assert csv_raw.startswith(b"\xef\xbb\xbf")
    parsed_rows = list(csv.DictReader(csv_raw.decode("utf-8-sig").splitlines()))
    assert tuple(parsed_rows[0].keys()) == AUDIT_CSV_COLUMNS
    assert len(parsed_rows) == 3
    assert all(r["filename"] != "nov.txt" for r in parsed_rows)
    dec_row = next(r for r in parsed_rows if r["action"] == "APPROVE_EXPORT")
    assert dec_row["input_sha256"] == "sha_dec_in"
    assert dec_row["output_sha256"] == "sha_dec_out"
    assert dec_row["dictionary_sha256"] == "sha_dict"
    assert dec_row["manual_edited"] == "1"

    # 検証レポート TXT は UTF-8 BOM なし / LF・全必須項目あり
    report_raw = res.report_path.read_bytes()
    assert not report_raw.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in report_raw
    report_text = report_raw.decode("utf-8")
    assert "PASS: 改ざん検知 0 件" in report_text
    assert "標準プラン（5年間保持）" in report_text
    assert "CLOCK_ANOMALY（時刻異常）件数 : 1 件" in report_text
    assert "TIME_ADJUST（時刻校正）件数   : 1 件" in report_text
    assert "管理 太郎 (admin01)" in report_text
    assert res.csv_sha256 in report_text

    # AUDIT_EXPORT ログが記録され、チェーンも健全であること
    latest = logger.fetch_recent(1)[0]
    assert latest["action"] == "AUDIT_EXPORT"
    assert latest["status"] == "PASS"
    assert latest["output_sha256"] == res.csv_sha256
    assert logger.verify_chain().ok is True

    # 2回目出力は同名衝突を連番回避すること
    res2 = logger.export_audit_package(
        usb_mount,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        date_from=date(2026, 12, 1),
        date_to=date(2026, 12, 25),
        now=export_now,
    )
    assert res2.csv_path.name == "audit_log_20261201_20261225_2.csv"
    assert res2.report_path.name == "audit_verify_report_20261225_2.txt"


def test_pipeline_step_b_audit_fields_and_manual_edited_flag(tmp_path: Path) -> None:
    """パイプライン一気通貫での input/output/dictionary SHA-256・manual_edited・アクション名を検証."""
    paths = DataPaths(tmp_path / "LOCAL_DATA")
    paths.ensure_dirs()
    usb_mount = tmp_path / "USB"
    usb_mount.mkdir()

    engine = JapaneseAnonymizer(paths.dictionary_db, use_presidio=False, seed_json_path=LOCAL_DICT_PATH)
    logger = AuditLogger(paths.audit_db)
    expected_dict_sha = engine.dictionary.dictionary_sha256

    # 1. USB 保存フロー：自動結果のまま確認OK（manual_edited=0）と手動修正あり（manual_edited=1）
    o_auto = ingest_uploaded_file(
        "auto_ok.txt",
        "施設: 宝塚NPOセンター / 電話: 090-1111-2222".encode("utf-8"),
        engine,
        logger,
        paths=paths,
        operator_id="emp001",
        operator_name="山田 太郎",
        operator_role="operator",
    )
    o_edit = ingest_uploaded_file(
        "edited.txt",
        "相談者: 佐藤さん / 電話: 080-2222-3333".encode("utf-8"),
        engine,
        logger,
        paths=paths,
        operator_id="emp001",
        operator_name="山田 太郎",
        operator_role="operator",
    )
    assert o_auto.success and o_edit.success

    pending = {it["item_id"]: it for it in list_pending_reviews(paths)}
    # auto_ok はテキストを変更せずに確認OK ➔ manual_edited は False のまま
    save_item_review(
        o_auto.item_id,
        pending[o_auto.item_id]["anonymized_text"],
        local_dict_source=engine.dictionary,
        paths=paths,
    )
    # edited はテキストを手動修正 ➔ manual_edited は True
    save_item_review(
        o_edit.item_id,
        "相談者: [PERSON_001] / 電話: [JP_PHONE_001]",
        local_dict_source=engine.dictionary,
        paths=paths,
    )

    summary = finalize_and_export_to_usb(
        usb_mount,
        logger,
        local_dict_source=engine.dictionary,
        delete_usb_source=False,
        paths=paths,
        operator_id="emp001",
        operator_name="山田 太郎",
        operator_role="operator",
    )
    assert summary.exported_count == 2

    # 2. ダウンロードフロー：APPROVE_DOWNLOAD + output_sha256
    o_dl = ingest_uploaded_file(
        "dl_case.txt",
        "連絡先: 070-3333-4444".encode("utf-8"),
        engine,
        logger,
        paths=paths,
        operator_id="emp001",
        operator_name="山田 太郎",
        operator_role="operator",
    )
    assert o_dl.success
    downloads = finalize_and_collect_downloads(
        logger,
        local_dict_source=engine.dictionary,
        paths=paths,
        operator_id="emp001",
        operator_name="山田 太郎",
        operator_role="operator",
    )
    assert len(downloads) == 1
    dl_sha = compute_bytes_sha256(downloads[0][1])

    all_logs = logger.fetch_by_date_range()
    anon_logs = [r for r in all_logs if r["action"] == "ANONYMIZE"]
    exp_logs = {r["filename"]: r for r in all_logs if r["action"] == "APPROVE_EXPORT"}
    dl_logs = [r for r in all_logs if r["action"] == "APPROVE_DOWNLOAD"]

    assert len(anon_logs) == 3
    for r in anon_logs:
        assert r["dictionary_sha256"] == expected_dict_sha
        assert r["status"] in {"PASS", "WARN"}
        assert len(r["input_sha256"]) == 64

    assert set(exp_logs.keys()) == {"auto_ok.txt", "edited.txt"}
    assert exp_logs["auto_ok.txt"]["manual_edited"] == 0
    assert exp_logs["auto_ok.txt"]["status"] == "PASS"
    assert exp_logs["auto_ok.txt"]["dictionary_sha256"] == expected_dict_sha
    assert exp_logs["auto_ok.txt"]["output_sha256"] == compute_sha256(
        usb_mount / USB_OUTPUT_DIRNAME / "auto_ok_安全化.txt"
    )

    assert exp_logs["edited.txt"]["manual_edited"] == 1
    assert exp_logs["edited.txt"]["status"] == "PASS"
    assert exp_logs["edited.txt"]["output_sha256"] == compute_sha256(
        usb_mount / USB_OUTPUT_DIRNAME / "edited_安全化.txt"
    )

    assert len(dl_logs) == 1
    assert dl_logs[0]["output_sha256"] == dl_sha
    assert dl_logs[0]["dictionary_sha256"] == expected_dict_sha
    assert dl_logs[0]["manual_edited"] == 0

    # 全パイプライン操作後のハッシュチェーン整合性が PASS であること
    assert logger.verify_chain().ok is True


def test_audit_ui_components_xss_and_no_jargon() -> None:
    """監査ログ UI コンポーネントの XSS エスケープと禁止用語非露出を検証."""
    policy_html = render_audit_policy_card(
        "標準プラン<test>",
        1825,
        fallback_reason="<fallback>",
    )
    assert "&lt;test&gt;" in policy_html
    assert "&lt;fallback&gt;" in policy_html
    assert "エアギャップ" not in policy_html

    pass_html = render_audit_verify_banner(
        ok=True,
        total_rows=10,
        verified_rows=10,
        legacy_rows=0,
        checked_at="2026-12-25T13:00:00+09:00",
    )
    assert "PASS" in pass_html
    assert "エアギャップ" not in pass_html

    fail_html = render_audit_verify_banner(
        ok=False,
        total_rows=10,
        verified_rows=10,
        legacy_rows=0,
        tampered_ids=(3, 7),
        checked_at="2026-12-25T13:00:00+09:00",
    )
    assert "FAIL" in fail_html
    assert "3, 7" in fail_html
    assert "エアギャップ" not in fail_html


def test_partial_export_failure_protected_usb_dir_and_null_mvp_step_a_migration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DEF-1(途中失敗時証跡)・DEF-2(監査出力フォルダ削除保護)・DEF-3(NULL防御＆MVP→StepA→StepB連続移行)を検証."""
    import src.pipeline as pipeline_mod

    # 1. DEF-1: 2件目の USB 書き出しで OSError が起きても 1件目の APPROVE_EXPORT ログが残る
    paths1 = DataPaths(tmp_path / "DATA_DEF1")
    paths1.ensure_dirs()
    usb1 = tmp_path / "USB_DEF1"
    usb1.mkdir()
    engine = JapaneseAnonymizer(paths1.dictionary_db, use_presidio=False, seed_json_path=LOCAL_DICT_PATH)
    logger1 = AuditLogger(paths1.audit_db)

    ingest_uploaded_file("a_first.txt", "電話: 090-1111-2222".encode("utf-8"), engine, logger1, paths=paths1)
    ingest_uploaded_file("b_second.txt", "電話: 090-3333-4444".encode("utf-8"), engine, logger1, paths=paths1)

    orig_write = pipeline_mod.write_utf8_lf
    call_count = {"n": 0}

    def flaky_write(path: Path, content: str) -> None:
        if path.parent == usb1 / USB_OUTPUT_DIRNAME:
            call_count["n"] += 1
            if call_count["n"] == 2:
                raise OSError("Simulated USB disconnect")
        orig_write(path, content)

    monkeypatch.setattr(pipeline_mod, "write_utf8_lf", flaky_write)
    with pytest.raises(OSError, match="Simulated USB disconnect"):
        finalize_and_export_to_usb(
            usb1,
            logger1,
            local_dict_source=engine.dictionary,
            paths=paths1,
            operator_id="emp001",
            operator_name="山田 太郎",
            operator_role="operator",
        )
    monkeypatch.setattr(pipeline_mod, "write_utf8_lf", orig_write)

    approve_logs = [r for r in logger1.fetch_by_date_range() if r["action"] == "APPROVE_EXPORT"]
    assert len(approve_logs) == 1
    assert approve_logs[0]["filename"] == "a_first.txt"
    assert logger1.verify_chain().ok is True

    # 2. DEF-2: delete_usb_source=True でも USB:/監査ログ_出力/ 内の同一ファイルは削除保護される
    paths2 = DataPaths(tmp_path / "DATA_DEF2")
    paths2.ensure_dirs()
    usb2 = tmp_path / "USB_DEF2"
    audit_dir = usb2 / USB_AUDIT_EXPORT_DIRNAME
    work_dir = usb2 / "業務データ"
    audit_dir.mkdir(parents=True)
    work_dir.mkdir(parents=True)

    csv_bytes = "col1,col2\n1,090-9999-8888\n".encode("utf-8")
    protected_csv = audit_dir / "audit_log_20261201_20261225.csv"
    protected_csv.write_bytes(csv_bytes)
    normal_csv = work_dir / "audit_log_20261201_20261225.csv"
    normal_csv.write_bytes(csv_bytes)

    logger2 = AuditLogger(paths2.audit_db)
    ingest_uploaded_file("audit_log_20261201_20261225.csv", csv_bytes, engine, logger2, paths=paths2)
    summary2 = finalize_and_export_to_usb(
        usb2,
        logger2,
        local_dict_source=engine.dictionary,
        delete_usb_source=True,
        paths=paths2,
    )
    assert summary2.deleted_source_count == 1
    assert protected_csv.exists()
    assert not normal_csv.exists()

    # 3. DEF-3: NULL 値が "None" 化しないこと ＋ MVP -> Step A -> Step B 連続アップグレード統合
    paths3 = DataPaths(tmp_path / "DATA_DEF3")
    paths3.ensure_dirs()
    # 旧 MVP DB（NULL 値を含む）
    with closing(sqlite3.connect(str(paths3.legacy_audit_db))) as old_conn:
        old_conn.execute(
            """
            CREATE TABLE audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT,
                filename TEXT,
                file_sha256 TEXT,
                action TEXT,
                status TEXT,
                entity_counts_json TEXT,
                recheck_warnings_count INTEGER,
                processing_ms INTEGER,
                note TEXT
            )
            """
        )
        old_conn.execute(
            """
            INSERT INTO audit_logs (
                timestamp, filename, file_sha256, action, status,
                entity_counts_json, recheck_warnings_count, processing_ms, note
            ) VALUES ('2026-11-10T09:00:00+09:00', NULL, NULL, 'ANONYMIZE', 'PASS', NULL, NULL, NULL, NULL)
            """
        )
        old_conn.commit()

    # Step A 時点の audit.db（旧スキーマで 1 行あり）
    with closing(sqlite3.connect(str(paths3.audit_db))) as step_a_conn:
        step_a_conn.execute(
            """
            CREATE TABLE audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                operator_id TEXT NOT NULL DEFAULT 'SYSTEM',
                operator_name TEXT NOT NULL DEFAULT 'システム',
                operator_role TEXT NOT NULL DEFAULT 'system',
                filename TEXT NOT NULL DEFAULT '',
                file_sha256 TEXT NOT NULL DEFAULT '',
                action TEXT NOT NULL,
                status TEXT NOT NULL,
                entity_counts_json TEXT NOT NULL DEFAULT '{}',
                recheck_warnings_count INTEGER NOT NULL DEFAULT 0,
                processing_ms INTEGER NOT NULL DEFAULT 0,
                note TEXT NOT NULL DEFAULT ''
            )
            """
        )
        step_a_conn.execute(
            """
            INSERT INTO audit_logs (
                timestamp, operator_id, operator_name, operator_role,
                filename, file_sha256, action, status, note
            ) VALUES ('2026-12-25T11:30:00+09:00', 'admin01', '管理 太郎', 'admin', 'step_a.txt', 'sha_a', 'ANONYMIZE', 'PASS', 'step_a_row')
            """
        )
        step_a_conn.commit()

    logger3 = AuditLogger(paths3.audit_db, legacy_db_path=paths3.legacy_audit_db)
    logger3.log_event(
        action="LOGIN_OK",
        status="PASS",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        timestamp=datetime(2026, 12, 25, 13, 0, 0, tzinfo=JST),
    )

    rows3 = logger3.fetch_by_date_range()
    assert len(rows3) == 3
    # 旧 MVP 行が先頭に入り、NULL が "None" に化けていないこと
    assert rows3[0]["timestamp"] == "2026-11-10T09:00:00+09:00"
    assert rows3[0]["filename"] == ""
    assert rows3[0]["input_sha256"] == ""
    assert rows3[0]["entity_counts_json"] == "{}"
    assert rows3[0]["note"] == ""
    assert rows3[0]["prev_hash"] == LEGACY_MARKER
    # Step A 行が 2 番目に入り、Step B 新規行が GENESIS から開始すること
    assert rows3[1]["filename"] == "step_a.txt"
    assert rows3[1]["input_sha256"] == "sha_a"
    assert rows3[1]["prev_hash"] == LEGACY_MARKER
    assert rows3[2]["prev_hash"] == GENESIS_HASH
    v3 = logger3.verify_chain()
    assert v3.ok is True
    assert v3.legacy_rows == 2
    assert v3.verified_rows == 1

