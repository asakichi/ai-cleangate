"""AI CleanGate MVP ユニット・統合テスト."""

from __future__ import annotations

import json
from pathlib import Path

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger
from src.config import LOCAL_DICT_PATH, DataPaths
from src.dictionary import LocalDictionary
from src.loaders import extract_text, write_utf8_lf
from src.pipeline import (
    approve_to_clean,
    export_clean_to_usb,
    export_errors_to_usb,
    import_from_usb,
    list_clean_files,
    list_raw_files,
    process_raw_file,
    quarantine_item,
)
from src.rechecker import recheck_anonymized_text
from src.ui_components import render_highlighted_anonymized, render_highlighted_original, render_stepper


def test_regex_and_local_dict_anonymization() -> None:
    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    sample = (
        "連絡先: 090-1234-5678 / test@example.jp / 〒665-0035 "
        "兵庫県宝塚市逆瀬川1-2-3 の宝塚NPOセンターへ。マイナンバー: 1234-5678-9012"
    )
    res = engine.anonymize(sample)

    assert "090-1234-5678" not in res.anonymized_text
    assert "test@example.jp" not in res.anonymized_text
    assert "665-0035" not in res.anonymized_text
    assert "1234-5678-9012" not in res.anonymized_text
    assert "宝塚NPOセンター" not in res.anonymized_text
    assert "[JP_PHONE_001]" in res.anonymized_text
    assert "[EMAIL_ADDRESS_001]" in res.anonymized_text

    warnings = recheck_anonymized_text(res.anonymized_text, engine.dictionary)
    assert warnings == []


def test_consistent_tag_replacement() -> None:
    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    sample = "電話1: 090-1111-2222、再掲: 090-1111-2222、別番号: 080-3333-4444"
    res = engine.anonymize(sample)
    assert res.anonymized_text.count("[JP_PHONE_001]") == 2
    assert "[JP_PHONE_002]" in res.anonymized_text
    assert res.mapping["[JP_PHONE_001]"] == "090-1111-2222"


def test_rechecker_detects_remaining_pii() -> None:
    dirty = "担当者: 山田太郎さん、連絡先: 090-9999-8888、場所: 宝塚市役所"
    warnings = recheck_anonymized_text(dirty, LOCAL_DICT_PATH)
    rule_names = {w.rule_name for w in warnings}
    assert "REMAINING_PHONE" in rule_names
    assert "REMAINING_HONORIFIC_NAME" in rule_names
    assert any(r.startswith("REMAINING_LOCAL_DICT") for r in rule_names)


def test_utf8_no_bom_and_lf_output(tmp_path: Path) -> None:
    out_file = tmp_path / "sample.txt"
    write_utf8_lf(out_file, "あいう\r\nえお\rかきく")
    raw = out_file.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in raw
    assert extract_text(out_file) == "あいう\nえお\nかきく"


def test_audit_logger_records_without_raw_body(tmp_path: Path) -> None:
    db = tmp_path / "audit.db"
    logger = AuditLogger(db)
    logger.log_event(
        filename="dummy.txt",
        file_sha256="abc123",
        action="ANONYMIZE",
        status="PASS",
        entity_counts={"JP_PHONE": 1},
        recheck_warnings_count=0,
        processing_ms=12,
    )
    rows = logger.fetch_recent(10)
    assert len(rows) == 1
    assert rows[0]["filename"] == "dummy.txt"
    assert rows[0]["status"] == "PASS"


def test_local_dictionary_add_and_dedup(tmp_path: Path) -> None:
    dict_file = tmp_path / "dict.json"
    dict_file.write_text(
        json.dumps({"description": "test", "categories": {"LOCAL_FACILITY": ["逆瀬川駅"]}}, ensure_ascii=False),
        encoding="utf-8",
    )
    ld = LocalDictionary(dict_file)
    assert ld.add_term("LOCAL_FACILITY", "宝塚大劇場") is True
    assert ld.add_term("LOCAL_FACILITY", "宝塚大劇場") is False  # 重複追加は拒否
    assert ld.add_term("LOCAL_FACILITY", "   ") is False

    reloaded = LocalDictionary(dict_file)
    assert "宝塚大劇場" in reloaded.categories["LOCAL_FACILITY"]
    assert reloaded.compiled_patterns()["LOCAL_FACILITY"].search("昨日、宝塚大劇場へ行きました") is not None


def test_quarantine_saves_raw_and_anonymized(tmp_path: Path) -> None:
    paths = DataPaths(tmp_path / "LOCAL_DATA")
    paths.ensure_dirs()
    raw_file = paths.raw / "sample_ng.txt"
    write_utf8_lf(raw_file, "担当者: 山田太郎 電話: 090-1234-5678")

    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    logger = AuditLogger(paths.audit_db)
    outcome = process_raw_file(raw_file, engine, logger, paths=paths)
    assert outcome.success

    quarantine_item(outcome.item_id, "人名漏れ調査用", logger, paths=paths)
    assert (paths.error / f"{outcome.item_id}_raw.txt").exists()
    assert (paths.error / f"{outcome.item_id}_anonymized.txt").exists()
    assert (paths.error / f"{outcome.item_id}_reason.txt").exists()

    usb_root = tmp_path / "USB_DATA"
    exported_err = export_errors_to_usb(usb_root, paths=paths)
    assert exported_err == 3
    assert (usb_root / "05_Error_Files" / f"{outcome.item_id}_raw.txt").exists()


def test_full_usb_roundtrip_pipeline(tmp_path: Path) -> None:
    """USB 取込 ➔ 匿名化 ➔ 承認 ➔ USB 搬出＆ローカル消去の一貫フローを検証."""
    usb_data = tmp_path / "USB" / "DATA"
    (usb_data / "01_RawData").mkdir(parents=True)
    write_utf8_lf(usb_data / "01_RawData" / "case01.txt", "電話: 090-1234-5678 / 施設: 逆瀬川駅")

    paths = DataPaths(tmp_path / "LOCAL_DATA")
    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    logger = AuditLogger(paths.audit_db)

    # STEP 1: USB 取込（元データ削除）
    assert import_from_usb(usb_data, remove_source=True, paths=paths) == 1
    assert not (usb_data / "01_RawData" / "case01.txt").exists()
    raws = list_raw_files(paths)
    assert len(raws) == 1

    # STEP 2: 匿名化
    outcome = process_raw_file(raws[0], engine, logger, paths=paths)
    assert outcome.success
    assert outcome.recheck_warnings == []

    # STEP 3: 承認
    anon_text = (paths.anonymized / f"{outcome.item_id}_anonymized.txt").read_text(encoding="utf-8")
    out_clean = approve_to_clean(outcome.item_id, anon_text, logger, local_dict_source=engine.dictionary, paths=paths)
    assert out_clean.exists()

    # STEP 4: USB 搬出＆ローカル自動消去
    assert export_clean_to_usb(usb_data, remove_local=True, paths=paths) == 1
    assert list_clean_files(paths) == []
    usb_out = usb_data / "04_CleanData" / out_clean.name
    assert usb_out.exists()
    content = usb_out.read_text(encoding="utf-8")
    assert "090-1234-5678" not in content
    assert "逆瀬川駅" not in content


def test_ui_highlight_escapes_html_and_marks_entities() -> None:
    text = "<script>山田太郎</script> 090-1234-5678"
    matches = [
        {"start": 8, "end": 12, "entity_type": "PERSON"},
        {"start": 22, "end": 35, "entity_type": "JP_PHONE"},
    ]
    out_html = render_highlighted_original(text, matches)
    assert "<script>" not in out_html
    assert "&lt;script&gt;" in out_html
    assert "山田太郎" in out_html
    assert "氏名" in out_html
    assert "電話" in out_html

    stepper_html = render_stepper(
        active_step=2,
        recommended_step=2,
        raw_count=3,
        pending_count=0,
        clean_count=0,
    )
    assert "is-recommended" in stepper_html
    assert "3 件" in stepper_html

    anon_html = render_highlighted_anonymized(
        "担当: [PERSON_001] / 残存: 090-1234-5678 <tag>",
        recheck_anonymized_text("担当: [PERSON_001] / 残存: 090-1234-5678 <tag>", LOCAL_DICT_PATH),
    )
    assert "cg-hl-masked" in anon_html
    assert "cg-hl-danger" in anon_html
    assert "&lt;tag&gt;" in anon_html
