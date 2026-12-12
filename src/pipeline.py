"""DATA/01_RawData 〜 05_Error_Files のパイプラインおよび USB 受渡制御."""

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
    DEFAULT_PATHS,
    LOCAL_DICT_PATH,
    SUPPORTED_EXTENSIONS,
    DataPaths,
)
from src.dictionary import LocalDictionary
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


def _meta_path(item_id: str, paths: DataPaths) -> Path:
    return paths.processing / f"{item_id}.meta.json"


def _anonymized_path(item_id: str, paths: DataPaths) -> Path:
    return paths.anonymized / f"{item_id}_anonymized.txt"


def _clean_path(item_id: str, paths: DataPaths) -> Path:
    return paths.clean / f"{item_id}_clean.txt"


def _list_regular_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.iterdir() if p.is_file() and not p.name.startswith("."))


def list_raw_files(paths: DataPaths = DEFAULT_PATHS) -> list[Path]:
    paths.ensure_dirs()
    return _list_regular_files(paths.raw)


def list_pending_reviews(paths: DataPaths = DEFAULT_PATHS) -> list[dict[str, Any]]:
    """03_Anonymized にあり、目視確認待ちのアイテム一覧を返す."""
    paths.ensure_dirs()
    items: list[dict[str, Any]] = []
    for meta_file in sorted(paths.processing.glob("*.meta.json")):
        data = json.loads(meta_file.read_text(encoding="utf-8"))
        item_id = data["item_id"]
        anon_file = _anonymized_path(item_id, paths)
        if anon_file.exists():
            data["anonymized_text"] = anon_file.read_text(encoding="utf-8")
            items.append(data)
    return items


def list_clean_files(paths: DataPaths = DEFAULT_PATHS) -> list[Path]:
    paths.ensure_dirs()
    return _list_regular_files(paths.clean)


def list_error_files(paths: DataPaths = DEFAULT_PATHS) -> list[Path]:
    paths.ensure_dirs()
    return _list_regular_files(paths.error)


# ==============================================================================
# USB 連携操作（UI 層からファイル I/O を分離）
# ==============================================================================
def list_usb_raw_files(usb_data_root: Path) -> list[Path]:
    """USB の DATA/01_RawData 内にある対応拡張子ファイル一覧を返す."""
    usb_raw_dir = usb_data_root / "01_RawData"
    if not usb_raw_dir.is_dir():
        return []
    return sorted(
        p for p in usb_raw_dir.iterdir()
        if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in SUPPORTED_EXTENSIONS
    )


def import_from_usb(
    usb_data_root: Path,
    *,
    remove_source: bool = True,
    paths: DataPaths = DEFAULT_PATHS,
) -> int:
    """USB の 01_RawData からローカル 01_RawData へファイルを取り込む."""
    paths.ensure_dirs()
    targets = list_usb_raw_files(usb_data_root)
    count = 0
    for src in targets:
        shutil.copy2(src, paths.raw / src.name)
        if remove_source:
            src.unlink(missing_ok=True)
        count += 1
    return count


def export_clean_to_usb(
    usb_data_root: Path,
    *,
    remove_local: bool = True,
    paths: DataPaths = DEFAULT_PATHS,
) -> int:
    """ローカル 04_CleanData を USB の 04_CleanData へ書き出す."""
    clean_files = list_clean_files(paths)
    if not clean_files:
        return 0

    dest_dir = usb_data_root / "04_CleanData"
    dest_dir.mkdir(parents=True, exist_ok=True)
    count = 0
    for cf in clean_files:
        shutil.copy2(cf, dest_dir / cf.name)
        if remove_local:
            cf.unlink(missing_ok=True)
        count += 1
    return count


def export_errors_to_usb(
    usb_data_root: Path,
    *,
    paths: DataPaths = DEFAULT_PATHS,
) -> int:
    """ローカル 05_Error_Files を USB の 05_Error_Files へ書き出す."""
    err_files = list_error_files(paths)
    if not err_files:
        return 0

    dest_dir = usb_data_root / "05_Error_Files"
    dest_dir.mkdir(parents=True, exist_ok=True)
    for ef in err_files:
        shutil.copy2(ef, dest_dir / ef.name)
    return len(err_files)


def clear_error_files(paths: DataPaths = DEFAULT_PATHS) -> int:
    """ローカル 05_Error_Files を消去する."""
    err_files = list_error_files(paths)
    for ef in err_files:
        ef.unlink(missing_ok=True)
    return len(err_files)


# ==============================================================================
# 匿名化・承認・隔離パイプライン
# ==============================================================================
def process_raw_file(
    raw_path: Path,
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    *,
    score_threshold: float = 0.5,
    paths: DataPaths = DEFAULT_PATHS,
) -> ProcessOutcome:
    """01_RawData の 1 ファイルを匿名化し、03_Anonymized（または失敗時 05_Error_Files）へ送る."""
    paths.ensure_dirs()
    t0 = time.perf_counter()
    file_hash = compute_sha256(raw_path)
    item_id = f"{raw_path.stem}_{file_hash[:8]}"
    proc_copy = paths.processing / raw_path.name

    try:
        shutil.copy2(raw_path, proc_copy)
        original_text = extract_text(proc_copy)
        result = anonymizer.anonymize(original_text, score_threshold=score_threshold)
        warnings = recheck_anonymized_text(result.anonymized_text, anonymizer.dictionary)

        # 仮出力を 03_Anonymized へ保存（UTF-8 BOMなし・LF）
        write_utf8_lf(_anonymized_path(item_id, paths), result.anonymized_text)

        # 対照表はローカル専用領域のみへ保存
        mapping_file = paths.mappings / f"{item_id}.mapping.json"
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
        write_utf8_lf(_meta_path(item_id, paths), json.dumps(meta, ensure_ascii=False, indent=2))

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
        err_dest = paths.error / raw_path.name
        if raw_path.exists():
            shutil.move(str(raw_path), str(err_dest))
        proc_copy.unlink(missing_ok=True)
        write_utf8_lf(paths.error / f"{raw_path.name}.error.txt", f"Error: {exc}\n")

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


def approve_to_clean(
    item_id: str,
    final_text: str,
    logger: AuditLogger,
    *,
    local_dict_source: Path | LocalDictionary = LOCAL_DICT_PATH,
    paths: DataPaths = DEFAULT_PATHS,
) -> Path:
    """目視確認・手動修正済みのテキストを再検査し、04_CleanData へ確定出力する."""
    meta_file = _meta_path(item_id, paths)
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    warnings = recheck_anonymized_text(final_text, local_dict_source)

    out_path = _clean_path(item_id, paths)
    write_utf8_lf(out_path, final_text)

    # 処理済みの一時データ・生データコピーを削除
    _anonymized_path(item_id, paths).unlink(missing_ok=True)
    (paths.processing / meta["filename"]).unlink(missing_ok=True)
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


def quarantine_item(
    item_id: str,
    reason: str,
    logger: AuditLogger,
    *,
    edited_text: str | None = None,
    paths: DataPaths = DEFAULT_PATHS,
) -> None:
    """目視確認で NG と判断されたファイルの生データ(RawData)と匿名化後(Anonymized)を 05_Error_Files へ隔離する."""
    meta_file = _meta_path(item_id, paths)
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    orig_filename = meta["filename"]
    orig_suffix = Path(orig_filename).suffix or ".txt"

    # 1. 処理前の生データ (RawData) を調査用として 05_Error_Files へ保存
    proc_file = paths.processing / orig_filename
    raw_dest = paths.error / f"{item_id}_raw{orig_suffix}"
    if proc_file.exists():
        shutil.move(str(proc_file), str(raw_dest))
    else:
        write_utf8_lf(paths.error / f"{item_id}_raw.txt", meta.get("original_text", ""))

    # 2. 匿名化後のデータ (Anonymized) を調査用として 05_Error_Files へ保存
    anon_file = _anonymized_path(item_id, paths)
    anon_dest = paths.error / f"{item_id}_anonymized.txt"
    if edited_text is not None:
        write_utf8_lf(anon_dest, edited_text)
        anon_file.unlink(missing_ok=True)
    elif anon_file.exists():
        shutil.move(str(anon_file), str(anon_dest))

    # 3. 隔離理由・再検査警告の記録
    warnings_lines = [
        f"- [{w['rule_name']}] {w['matched_text']}: {w['message']}"
        for w in meta.get("recheck_warnings", [])
    ]
    reason_body = (
        f"OriginalFilename: {orig_filename}\n"
        f"SHA256: {meta['file_sha256']}\n"
        f"Reason: {reason}\n"
        f"RecheckWarnings:\n"
        + ("\n".join(warnings_lines) if warnings_lines else "(なし)")
        + "\n"
    )
    write_utf8_lf(paths.error / f"{item_id}_reason.txt", reason_body)
    meta_file.unlink(missing_ok=True)

    logger.log_event(
        filename=orig_filename,
        file_sha256=meta["file_sha256"],
        action="QUARANTINE",
        status="NG_QUARANTINED",
        note=reason,
    )
