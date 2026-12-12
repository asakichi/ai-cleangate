"""AI CleanGate MVP ユニットテスト."""

from __future__ import annotations

import os
from pathlib import Path

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger
from src.config import LOCAL_DICT_PATH
from src.loaders import extract_text, write_utf8_lf
from src.rechecker import recheck_anonymized_text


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

    warnings = recheck_anonymized_text(res.anonymized_text, LOCAL_DICT_PATH)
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
