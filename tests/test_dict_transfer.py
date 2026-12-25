"""Step D-2: 育成辞書エクスポート・他拠点マージ取込・署名付き更新辞書パック取込の単体テスト."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta
import io
import json
from pathlib import Path

import pytest

from src.audit_log import JST, AuditLogger, ClockAnomalyError
from src.auth import AuthStore
from src.crypto_archive import verify_sha256_sidecar, write_sha256_sidecar
from src.dict_transfer import (
    DICT_EXPORT_CSV_COLUMNS,
    discover_usb_custom_dictionaries,
    discover_usb_dictionary_packs,
    export_dictionary_to_usb,
    import_custom_dictionary_file,
    import_signed_dictionary_pack,
)
from src.dictionary import LocalDictionary
from src.pipeline import (
    add_dictionary_term_with_audit,
    disable_dictionary_term_with_audit,
    enable_dictionary_term_with_audit,
)


def _jst(year: int, month: int, day: int, hour: int = 10, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, 0, tzinfo=JST)


def _setup_env(tmp_path: Path) -> tuple[LocalDictionary, AuditLogger, AuthStore, Path]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    seed = tmp_path / "seed.json"
    seed.write_text(
        json.dumps(
            {
                "description": "初期辞書",
                "categories": {
                    "LOCAL_FACILITY": ["さくら病院", "あおばクリニック"],
                    "LOCAL_AREA": ["みどり区"],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    dict_db = tmp_path / "DATA" / "db" / "dictionary.db"
    audit_db = tmp_path / "DATA" / "db" / "audit.db"
    dictionary = LocalDictionary(dict_db, seed_json_path=seed)
    logger = AuditLogger(audit_db, enforce_clock_guard=True)
    auth = AuthStore(audit_db)
    t0 = _jst(2026, 12, 1, 9, 0)
    auth.create_initial_admin("admin01", "管理 太郎", "1234", now=t0)
    auth.add_user("emp001", "一般 花子", "operator", "5678", actor_id="admin01", now=t0)
    usb = tmp_path / "usb"
    usb.mkdir()
    return dictionary, logger, auth, usb


def test_dict_export_guards_csv_json_sha256_and_no_plaintext_in_audit(tmp_path: Path) -> None:
    dictionary, logger, auth, usb = _setup_env(tmp_path)
    secret_term = "極秘取引先株式会社XYZ"
    dictionary.add_term("LOCAL_ORG", secret_term, added_by="admin01")
    t1 = _jst(2026, 12, 25, 11, 0)

    # 1. 一般担当者およびロール偽装は拒否
    with pytest.raises(PermissionError):
        export_dictionary_to_usb(
            dictionary,
            usb,
            logger,
            auth,
            scope="user_custom",
            consent_confirmed=True,
            admin_pin="5678",
            operator_id="emp001",
            operator_name="一般 花子",
            operator_role="operator",
            now=t1,
        )
    with pytest.raises(PermissionError):
        export_dictionary_to_usb(
            dictionary,
            usb,
            logger,
            auth,
            scope="user_custom",
            consent_confirmed=True,
            admin_pin="5678",
            operator_id="emp001",
            operator_name="一般 花子",
            operator_role="admin",
            now=t1,
        )

    # 2. 機密警告未同意は拒否
    no_consent = export_dictionary_to_usb(
        dictionary,
        usb,
        logger,
        auth,
        scope="user_custom",
        consent_confirmed=False,
        admin_pin="1234",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        now=t1,
    )
    assert no_consent.ok is False
    assert not (usb / "辞書_出力").exists()

    # 3. PIN 再認証失敗時は LOGIN_FAIL を記録し出力しない
    bad_pin = export_dictionary_to_usb(
        dictionary,
        usb,
        logger,
        auth,
        scope="user_custom",
        consent_confirmed=True,
        admin_pin="9999",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        now=t1,
    )
    assert bad_pin.ok is False
    assert bad_pin.auth_failed is True
    assert len(logger.fetch_recent(10, action="LOGIN_FAIL")) == 1
    assert not (usb / "辞書_出力").exists()

    # 4. 正常出力（user_custom のみ）
    res = export_dictionary_to_usb(
        dictionary,
        usb,
        logger,
        auth,
        scope="user_custom",
        consent_confirmed=True,
        admin_pin="1234",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        now=t1,
    )
    assert res.ok is True
    assert res.term_count == 1
    assert res.csv_path is not None and res.csv_path.is_file()
    assert res.json_path is not None and res.json_path.is_file()
    assert res.sha256_path is not None and res.sha256_path.is_file()

    # CSV は UTF-8 with BOM / LF / 規定 6 カラム
    csv_raw = res.csv_path.read_bytes()
    assert csv_raw.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" not in csv_raw
    rows = list(csv.DictReader(io.StringIO(csv_raw.decode("utf-8-sig"))))
    assert tuple(rows[0].keys()) == DICT_EXPORT_CSV_COLUMNS
    assert len(rows) == 1
    assert rows[0]["term"] == secret_term

    # JSON サイドカー .sha256 整合性 PASS
    actual_sha, verified = verify_sha256_sidecar(res.json_path, required=True)
    assert verified is True
    assert actual_sha == res.output_sha256

    # 監査ログに DICT_EXPORT が記録され、語句本文は一切平文保存されないこと
    exp_logs = logger.fetch_recent(10, action="DICT_EXPORT")
    assert len(exp_logs) == 1
    assert exp_logs[0]["output_sha256"] == res.output_sha256
    assert secret_term not in json.dumps(exp_logs[0], ensure_ascii=False)


def test_encrypted_dict_export_and_cross_site_merge_import(tmp_path: Path) -> None:
    src_dict, src_logger, src_auth, usb = _setup_env(tmp_path / "site_a")
    src_dict.add_term("LOCAL_ORG", "拠点A取引先株式会社", added_by="admin01")
    src_dict.add_term("PERSON_STAFF", "拠点A担当職員", added_by="admin01")
    t1 = _jst(2026, 12, 25, 12, 0)

    # 11 文字以下のパスフレーズは拒否（案A①）
    too_short = export_dictionary_to_usb(
        src_dict,
        usb,
        src_logger,
        src_auth,
        scope="user_custom",
        consent_confirmed=True,
        admin_pin="1234",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        encrypt=True,
        passphrase="short-11chr",
        now=t1,
    )
    assert too_short.ok is False
    assert "12 文字以上" in too_short.message

    # 12 文字以上で暗号化 .cgdict + .sha256 出力
    pw = "Correct-Dict-Pass-2026!"
    enc_res = export_dictionary_to_usb(
        src_dict,
        usb,
        src_logger,
        src_auth,
        scope="user_custom",
        consent_confirmed=True,
        admin_pin="1234",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        encrypt=True,
        passphrase=pw,
        now=t1,
    )
    assert enc_res.ok is True
    assert enc_res.encrypted is True
    assert enc_res.archive_path is not None and enc_res.archive_path.suffix == ".cgdict"
    assert enc_res.sha256_path is not None and enc_res.sha256_path.is_file()
    # 生の語句文字列が暗号化バイナリに含まれていないこと
    assert "拠点A取引先株式会社".encode("utf-8") not in enc_res.archive_path.read_bytes()

    # 別拠点（拠点 B）へ復号・非破壊マージ取込
    dst_dict, dst_logger, dst_auth, _ = _setup_env(tmp_path / "site_b")
    dst_dict.add_term("LOCAL_ORG", "拠点B既存取引先", added_by="admin01")

    # 誤パスフレーズは拒否
    wrong_pw = import_custom_dictionary_file(
        dst_dict,
        enc_res.archive_path,
        dst_logger,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        auth_store=dst_auth,
        passphrase="Wrong-Passphrase-9999",
        now=t1,
    )
    assert wrong_pw.ok is False

    # 正しいパスフレーズでマージ成功（拠点B既存資産を破壊せず追加）
    ok_imp = import_custom_dictionary_file(
        dst_dict,
        enc_res.archive_path,
        dst_logger,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        auth_store=dst_auth,
        passphrase=pw,
        now=t1,
    )
    assert ok_imp.ok is True
    assert ok_imp.pack_result is not None
    assert ok_imp.pack_result.added_count == 2
    assert "拠点B既存取引先" in dst_dict.categories["LOCAL_ORG"]
    assert "拠点A取引先株式会社" in dst_dict.categories["LOCAL_ORG"]
    assert "拠点A担当職員" in dst_dict.categories["PERSON_STAFF"]
    imp_logs = dst_logger.fetch_recent(10, action="DICT_IMPORT")
    assert len(imp_logs) == 1
    assert "拠点A取引先株式会社" not in json.dumps(imp_logs[0], ensure_ascii=False)


def test_csv_shift_jis_import_and_signed_update_pack_non_destructive(tmp_path: Path) -> None:
    dictionary, logger, auth, usb = _setup_env(tmp_path)
    t1 = _jst(2026, 12, 25, 13, 0)

    # 現場が誤検出対策でマスタ語句を無効化 ＋ 育成語句を追加
    dictionary.disable_term("LOCAL_FACILITY", "あおばクリニック")
    dictionary.add_term("LOCAL_FACILITY", "現場育成医院", added_by="emp001")

    # 1. Shift_JIS CSV マージ取込（is_active=0 の行はスキップ）
    csv_file = usb / "custom_terms.csv"
    csv_body = (
        "category,term,is_active\n"
        "LOCAL_ORG,株式会社テスト商事,1\n"
        "LOCAL_ORG,無効スキップ社,0\n"
        "LOCAL_FACILITY,さくら病院,1\n"
    )
    csv_file.write_bytes(csv_body.encode("cp932"))

    csv_res = import_custom_dictionary_file(
        dictionary,
        csv_file,
        logger,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        auth_store=auth,
        now=t1,
    )
    assert csv_res.ok is True
    assert csv_res.pack_result is not None
    assert csv_res.pack_result.added_count == 1
    assert csv_res.pack_result.skipped_count == 1
    assert "株式会社テスト商事" in dictionary.categories["LOCAL_ORG"]
    assert "無効スキップ社" not in dictionary.categories.get("LOCAL_ORG", [])

    # 2. 更新辞書パック：.sha256 欠損時は拒否（署名必須）
    pack_dir = usb / "辞書_更新"
    pack_dir.mkdir()
    pack_file = pack_dir / "master_202612.json"
    pack_payload = {
        "pack_id": "master_202612",
        "pack_name": "2026年12月標準マスタ更新",
        "pack_type": "vendor_master",
        "version": "2026.12",
        "categories": {
            "LOCAL_FACILITY": ["あおばクリニック", "現場育成医院", "新設市民病院"],
            "LOCAL_AREA": ["あかつき市"],
        },
    }
    pack_file.write_text(json.dumps(pack_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    missing_sha = import_signed_dictionary_pack(
        dictionary,
        pack_file,
        logger,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        auth_store=auth,
        now=t1,
    )
    assert missing_sha.ok is False
    assert ".sha256" in missing_sha.message

    # 3. 改ざんされた .sha256 でも拒否
    Path(f"{pack_file}.sha256").write_text("0" * 64 + "  master_202612.json\n", encoding="utf-8")
    tampered_sha = import_signed_dictionary_pack(
        dictionary,
        pack_file,
        logger,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        auth_store=auth,
        now=t1,
    )
    assert tampered_sha.ok is False

    # 4. 正規 .sha256 付きなら USB 自動検出＆非破壊安全マージ成功
    write_sha256_sidecar(pack_file)
    discovered_packs = discover_usb_dictionary_packs(usb_mounts=[usb])
    assert len(discovered_packs) == 1
    assert discovered_packs[0].pack_id == "master_202612"
    assert discovered_packs[0].term_count == 4

    discovered_custom = discover_usb_custom_dictionaries(usb_mounts=[usb])
    assert csv_file in discovered_custom
    # F-5: 署名付き更新辞書パック（辞書_更新 フォルダ・vendor_master）はカスタム辞書候補から除外されること
    assert pack_file not in discovered_custom

    # F-5: 更新辞書パック JSON を誤ってカスタム辞書欄へ渡した場合も拒否されること
    wrong_route = import_custom_dictionary_file(
        dictionary,
        pack_file,
        logger,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        auth_store=auth,
        now=t1,
    )
    assert wrong_route.ok is False
    assert "更新辞書 USB パック" in wrong_route.message

    ok_pack = import_signed_dictionary_pack(
        dictionary,
        pack_file,
        logger,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        auth_store=auth,
        now=t1,
    )
    assert ok_pack.ok is True
    assert ok_pack.pack_result is not None
    assert ok_pack.pack_result.added_count == 2  # 新設市民病院, あかつき市
    assert ok_pack.pack_result.skipped_count == 2  # あおばクリニック(無効維持), 現場育成医院(育成保護)

    # 顧客育成語句と無効化設定が 100% 非破壊であること
    assert "新設市民病院" in dictionary.categories["LOCAL_FACILITY"]
    assert "あおばクリニック" not in dictionary.categories["LOCAL_FACILITY"]
    all_rows = {(r["category"], r["term"]): r for r in dictionary.list_terms(include_inactive=True)}
    assert all_rows[("LOCAL_FACILITY", "現場育成医院")]["source"] == "user_custom"
    assert all_rows[("LOCAL_FACILITY", "あおばクリニック")]["is_active"] == 0
    assert len(logger.fetch_recent(10, action="DICT_PACK_IMPORT")) == 1


def test_enable_term_audit_and_clock_anomaly_blocks_dict_transfer(tmp_path: Path) -> None:
    dictionary, logger, auth, usb = _setup_env(tmp_path)
    t_normal = datetime.now(JST)

    assert disable_dictionary_term_with_audit(
        dictionary,
        "LOCAL_FACILITY",
        "さくら病院",
        logger,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
    )
    assert "さくら病院" not in dictionary.categories.get("LOCAL_FACILITY", [])

    assert enable_dictionary_term_with_audit(
        dictionary,
        "LOCAL_FACILITY",
        "さくら病院",
        logger,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
    )
    assert "さくら病院" in dictionary.categories["LOCAL_FACILITY"]
    add_logs = logger.fetch_recent(5, action="DICT_ADD")
    assert len(add_logs) == 1
    assert "reactivated=1" in add_logs[0]["note"]
    assert "さくら病院" not in add_logs[0]["note"]

    # 未来ログを差し込んで時刻巻き戻し異常を発生させると全辞書転送・編集がブロックされる
    logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="future.txt",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        timestamp=t_normal + timedelta(days=3),
        enforce_clock_guard=False,
    )
    with pytest.raises(ClockAnomalyError):
        export_dictionary_to_usb(
            dictionary,
            usb,
            logger,
            auth,
            scope="all_active",
            consent_confirmed=True,
            admin_pin="1234",
            operator_id="admin01",
            operator_name="管理 太郎",
            operator_role="admin",
            now=t_normal,
        )
    with pytest.raises(ClockAnomalyError):
        add_dictionary_term_with_audit(
            dictionary,
            "LOCAL_ORG",
            "ブロック確認社",
            logger,
            operator_id="admin01",
            operator_name="管理 太郎",
            operator_role="admin",
        )
