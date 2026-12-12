"""DATA/01_RawData 〜 05_Error_Files のパイプライン制御."""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger, compute_sha256
from src.config import (
    DIR_ANONYMIZED,
    DIR_CLEAN,
    DIR_ERROR,
    DIR_PROCESSING,
    DIR_RAW,
    LOCAL_DICT_PATH,
    MAPPING_DIR,
    ensure_data_dirs,
)
from src.loaders import DocumentLoadError, extract_text, write_utf8_lf
from src.rechecker import RecheckWarning, recheck_anonymized_text


@dataclass
class ProcessOutcome:
    filename: str
    item_id: str
    success: bool
    recheck_warnings: list[RecheckWarning]
    entity_counts: dict[str, int]
    processing_ms: int
    error_message: str = ""


def _meta_path(item_id: str) -> Path:
    return DIR_PROCESSING / f"{item_id}.meta.json"


def _anonymized_path(item_id: str) -> Path:
    return DIR_ANONYMIZED / f"{item_id}_anonymized.txt"


def _clean_path(item_id: str) -> Path:
    return DIR_CLEAN / f"{item_id}_clean.txt"


def list_raw_files() -> list[Path]:
    ensure_data_dirs()
    return sorted(p for p in DIR_RAW.iterdir() if p.is_file() and not p.name.startswith("."))


def list_pending_reviews() -> list[dict[str, Any]]:
    """03_Anonymized にあり、目視確認待ちのアイテム一覧を返す."""
    ensure_data_dirs()
    items: list[dict[str, Any]] = []
    for meta_file in sorted(DIR_PROCESSING.glob("*.meta.json")):
        data = json.loads(meta_file.read_text(encoding="utf-8"))
        item_id = data["item_id"]
        anon_file = _anonymized_path(item_id)
        if anon_file.exists():
            data["anonymized_text"] = anon_file.read_text(encoding="utf-8")
            items.append(data)
    return items


def list_clean_files() -> list[Path]:
    ensure_data_dirs()
    return sorted(p for p in DIR_CLEAN.iterdir() if p.is_file() and not p.name.startswith("."))


def list_error_files() -> list[Path]:
    ensure_data_dirs()
    return sorted(p for p in DIR_ERROR.iterdir() if p.is_file() and not p.name.startswith("."))


def process_raw_file(
    raw_path: Path,
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    score_threshold: float = 0.5,
) -> ProcessOutcome:
    """01_RawData の 1 ファイルを匿名化し、03_Anonymized（または失敗時 05_Error_Files）へ送る."""
    ensure_data_dirs()
    t0 = time.perf_counter()
    file_hash = compute_sha256(raw_path)
    item_id = f"{raw_path.stem}_{file_hash[:8]}"
    proc_copy = DIR_PROCESSING / raw_path.name

    try:
        shutil.copy2(raw_path, proc_copy)
        original_text = extract_text(proc_copy)
        result = anonymizer.anonymize(original_text, score_threshold=score_threshold)
        warnings = recheck_anonymized_text(result.anonymized_text, LOCAL_DICT_PATH)

        # 仮出力を 03_Anonymized へ保存（UTF-8 BOMなし・LF）
        write_utf8_lf(_anonymized_path(item_id), result.anonymized_text)

        # 対照表はローカル専用領域のみへ保存
        mapping_file = MAPPING_DIR / f"{item_id}.mapping.json"
        write_utf8_lf(mapping_file, json.dumps(result.mapping, ensure_ascii=False, indent=2))

        # 目視確認 UI 用のメタデータを 02_Processing へ保存
        meta = {
            "item_id": item_id,
            "filename": raw_path.name,
            "file_sha256": file_hash,
            "engine_mode": result.engine_mode,
            "original_text": result.original_text,
            "entity_counts": result.entity_counts,
            "matches": [
                {
                    "start": m.start,
                    "end": m.end,
                    "entity_type": m.entity_type,
                    "score": m.score,
                    "text": m.text,
                    "source": m.source,
                }
                for m in result.matches
            ],
            "recheck_warnings": [
                {
                    "rule_name": w.rule_name,
                    "matched_text": w.matched_text,
                    "message": w.message,
                }
                for w in warnings
            ],
        }
        write_utf8_lf(_meta_path(item_id), json.dumps(meta, ensure_ascii=False, indent=2))

        # 元ファイルは 01_RawData から削除（02_Processing 内に処理中として保持、承認時に消去）
        raw_path.unlink(missing_ok=True)

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        status = "RECHECK_WARN" if warnings else "PASS"
        logger.log_event(
            filename=raw_path.name,
            file_sha256=file_hash,
            action="ANONYMIZE",
            status=status,
            entity_counts=result.entity_counts,
            recheck_warnings_count=len(warnings),
            processing_ms=elapsed_ms,
            note=f"engine={result.engine_mode}",
        )
        return ProcessOutcome(
            filename=raw_path.name,
            item_id=item_id,
            success=True,
            recheck_warnings=warnings,
            entity_counts=result.entity_counts,
            processing_ms=elapsed_ms,
        )

    except (DocumentLoadError, Exception) as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        err_dest = DIR_ERROR / raw_path.name
        if raw_path.exists():
            shutil.move(str(raw_path), str(err_dest))
        proc_copy.unlink(missing_ok=True)
        write_utf8_lf(DIR_ERROR / f"{raw_path.name}.error.txt", f"Error: {exc}\n")

        logger.log_event(
            filename=raw_path.name,
            file_sha256=file_hash,
            action="ANONYMIZE",
            status="ERROR",
            processing_ms=elapsed_ms,
            note=str(exc),
        )
        return ProcessOutcome(
            filename=raw_path.name,
            item_id=item_id,
            success=False,
            recheck_warnings=[],
            entity_counts={},
            processing_ms=elapsed_ms,
            error_message=str(exc),
        )


def approve_to_clean(item_id: str, final_text: str, logger: AuditLogger) -> Path:
    """目視確認・手動修正済みのテキストを再検査し、04_CleanData へ確定出力する."""
    meta_file = _meta_path(item_id)
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    warnings = recheck_anonymized_text(final_text, LOCAL_DICT_PATH)

    out_path = _clean_path(item_id)
    write_utf8_lf(out_path, final_text)

    # 処理済みの一時データ・生データコピーを削除（対照表はローカル管理または規定に従い保持/削除）
    _anonymized_path(item_id).unlink(missing_ok=True)
    (DIR_PROCESSING / meta["filename"]).unlink(missing_ok=True)
    meta_file.unlink(missing_ok=True)

    logger.log_event(
        filename=meta["filename"],
        file_sha256=meta["file_sha256"],
        action="APPROVE",
        status="APPROVED_WITH_WARN" if warnings else "APPROVED",
        entity_counts=meta.get("entity_counts", {}),
        recheck_warnings_count=len(warnings),
        note=f"output={out_path.name}",
    )
    return out_path


def quarantine_item(item_id: str, reason: str, logger: AuditLogger) -> None:
    """目視確認で NG と判断されたファイルを 05_Error_Files へ隔離する."""
    meta_file = _meta_path(item_id)
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    proc_file = DIR_PROCESSING / meta["filename"]
    if proc_file.exists():
        shutil.move(str(proc_file), str(DIR_ERROR / meta["filename"]))
    _anonymized_path(item_id).unlink(missing_ok=True)
    meta_file.unlink(missing_ok=True)
    write_utf8_lf(DIR_ERROR / f"{meta['filename']}.quarantine.txt", f"Reason: {reason}\n")

    logger.log_event(
        filename=meta["filename"],
        file_sha256=meta["file_sha256"],
        action="QUARANTINE",
        status="NG_QUARANTINED",
        note=reason,
    )
