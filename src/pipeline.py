"""DATA/01_RawData 〜 05_Error_Files のパイプラインおよび USB 受渡制御."""

from __future__ import annotations

import glob
import json
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger, ClockAnomalyError, sanitize_audit_note_value
from src.auth import AuthStore, assert_active_permission
from src.common import (
    OperatorContext,
    compute_bytes_sha256,
    compute_file_sha256 as compute_sha256,
    compute_text_sha256,
    normalize_newlines_lf,
    resolve_operator,
    unique_path,
)
from src.config import (
    DEFAULT_PATHS,
    LOCAL_DICT_PATH,
    SUPPORTED_EXTENSIONS,
    USB_ERROR_DIRNAME,
    USB_EXCLUDED_SCAN_DIRS,
    USB_OUTPUT_DIRNAME,
    DataPaths,
    load_custom_dict_categories_feature,
)
from src.dictionary import CustomDictionaryCategory, LocalDictionary, validate_recheck_exclusion_term
from src.loaders import extract_text_with_info, write_utf8_lf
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
    conversion_summary: str = ""


@dataclass
class ExportSummary:
    exported_count: int
    dest_dir: Path
    exported_names: list[str]
    deleted_source_count: int = 0


def _meta_path(item_id: str, paths: DataPaths) -> Path:
    return paths.processing / f"{item_id}.meta.json"


def _anonymized_path(item_id: str, paths: DataPaths) -> Path:
    return paths.anonymized / f"{item_id}_anonymized.txt"


def _clean_path(item_id: str, paths: DataPaths) -> Path:
    return paths.clean / f"{item_id}_clean.txt"


def _mapping_path(item_id: str, paths: DataPaths) -> Path:
    return paths.mappings / f"{item_id}.mapping.json"


def _draft_path(item_id: str, paths: DataPaths) -> Path:
    return paths.processing / f"{item_id}.draft.json"


def _allocate_item_id(stem: str, file_hash: str, paths: DataPaths) -> str:
    """同一ファイル名・同一ハッシュの重複投入でも item_id が衝突しないよう一意 ID を採番する."""
    base = f"{stem}_{file_hash[:8]}"
    candidate = base
    seq = 2
    while _meta_path(candidate, paths).exists() or _anonymized_path(candidate, paths).exists():
        candidate = f"{base}_{seq}"
        seq += 1
    return candidate


def _resolve_proc_file(meta: dict[str, Any], paths: DataPaths) -> Path | None:
    """処理中の生データコピーのパスを返す（新形式 proc_filename 優先・旧形式 filename 互換）."""
    proc_filename = str(meta.get("proc_filename", "")).strip()
    if proc_filename:
        return paths.processing / proc_filename
    orig_filename = str(meta.get("filename", "")).strip()
    if orig_filename:
        return paths.processing / orig_filename
    return None


def save_item_draft(
    item_id: str,
    draft_text: str,
    operator_id: str,
    *,
    paths: DataPaths = DEFAULT_PATHS,
) -> None:
    """手動修正途中の未確定テキストを同一担当者向けに一時保護保存する."""
    if not item_id or not operator_id.strip():
        return
    paths.ensure_dirs()
    payload = {
        "item_id": item_id,
        "operator_id": operator_id.strip(),
        "draft_text": draft_text,
    }
    write_utf8_lf(_draft_path(item_id, paths), json.dumps(payload, ensure_ascii=False))


def load_item_draft(
    item_id: str,
    operator_id: str,
    *,
    paths: DataPaths = DEFAULT_PATHS,
) -> str | None:
    """同一担当者の未確定ドラフトが存在すれば返す（別担当者・破損時は None）."""
    dp = _draft_path(item_id, paths)
    if not dp.is_file():
        return None
    try:
        data = json.loads(dp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if str(data.get("operator_id", "")).strip() != operator_id.strip():
        return None
    draft_text = data.get("draft_text")
    return str(draft_text) if isinstance(draft_text, str) else None


def clear_item_draft(item_id: str, *, paths: DataPaths = DEFAULT_PATHS) -> None:
    """対象アイテムの一時ドラフトを削除する."""
    if not item_id:
        return
    _draft_path(item_id, paths).unlink(missing_ok=True)


def _resolve_dictionary_sha256(
    local_dict_source: Path | LocalDictionary,
    fallback: str = "",
) -> str:
    if isinstance(local_dict_source, LocalDictionary):
        return local_dict_source.dictionary_sha256
    if fallback:
        return fallback
    try:
        return LocalDictionary(local_dict_source).dictionary_sha256
    except Exception:
        return ""


def _list_regular_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.iterdir() if p.is_file() and not p.name.startswith("."))


def list_raw_files(paths: DataPaths = DEFAULT_PATHS) -> list[Path]:
    paths.ensure_dirs()
    return _list_regular_files(paths.raw)


def list_pending_reviews(paths: DataPaths = DEFAULT_PATHS) -> list[dict[str, Any]]:
    """03_Anonymized にあり、確認・保存待ちのアイテム一覧を返す（破損メタはスキップして UI 停止を防止）."""
    paths.ensure_dirs()
    items: list[dict[str, Any]] = []
    for meta_file in sorted(paths.processing.glob("*.meta.json")):
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            item_id = str(data.get("item_id", "")).strip()
            if not item_id or not str(data.get("filename", "")).strip():
                continue
            anon_file = _anonymized_path(item_id, paths)
            if not anon_file.exists():
                continue
            data["anonymized_text"] = anon_file.read_text(encoding="utf-8")
            data.setdefault("reviewed", False)
            items.append(data)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return items


def item_needs_attention(item: dict[str, Any]) -> bool:
    """警告が残っており、かつ人間による確認OKがまだ完了していないかを判定する."""
    return bool(item.get("recheck_warnings")) and not bool(item.get("reviewed", False))


def _ensure_local_dictionary(local_dict_source: Path | LocalDictionary) -> LocalDictionary:
    """Path または LocalDictionary から LocalDictionary インスタンスを 1 回だけ解決する."""
    if isinstance(local_dict_source, LocalDictionary):
        return local_dict_source
    return LocalDictionary(local_dict_source)


def get_pending_owner(paths: DataPaths = DEFAULT_PATHS) -> tuple[str, str] | None:
    """確認待ちアイテムに記録されている担当者 (operator_id, display_name) を軽量走査で返す."""
    paths.ensure_dirs()
    for meta_file in sorted(paths.processing.glob("*.meta.json")):
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            item_id = str(data.get("item_id", "")).strip()
            if not item_id or not _anonymized_path(item_id, paths).exists():
                continue
            owner_id = str(data.get("owner_operator_id", "")).strip()
            if owner_id:
                owner_name = str(data.get("owner_display_name", "")).strip() or owner_id
                return owner_id, owner_name
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return None


def find_other_pending_owner(
    current_operator_id: str,
    paths: DataPaths = DEFAULT_PATHS,
) -> tuple[str, str] | None:
    """現在ログイン中の担当者とは異なる前担当者の未保存作業が残っていればその情報を返す."""
    owner = get_pending_owner(paths)
    if owner is None:
        return None
    owner_id, owner_name = owner
    if owner_id != current_operator_id.strip():
        return owner_id, owner_name
    return None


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
    """USB の DATA/01_RawData 内にある対応拡張子ファイル一覧を返す（旧 4 ステップ互換 API：テスト・バッチ検証用）."""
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
    """USB の 01_RawData からローカル 01_RawData へファイルを取り込む（旧 4 ステップ互換 API：テスト・バッチ検証用）."""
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
    """ローカル 04_CleanData を USB の 04_CleanData へ書き出す（旧 4 ステップ互換 API：テスト・バッチ検証用）."""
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
    """ローカル 05_Error_Files を USB の 05_Error_Files へ書き出す（旧 4 ステップ互換 API：テスト・バッチ検証用）."""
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
    operator: OperatorContext | None = None,
    operator_id: str = "",
    operator_name: str = "",
    operator_role: str = "",
    display_filename: str | None = None,
) -> ProcessOutcome:
    """01_RawData の 1 ファイルを匿名化し、03_Anonymized（または失敗時 05_Error_Files）へ送る."""
    op_raw = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
        normalize=False,
    )
    op_norm = op_raw.normalized()
    logger.assert_clock_safe(operator=op_norm)
    paths.ensure_dirs()
    t0 = time.perf_counter()
    file_hash = compute_sha256(raw_path)
    dict_sha256 = anonymizer.dictionary.dictionary_sha256
    orig_filename = Path(display_filename).name if display_filename else raw_path.name
    orig_stem = Path(orig_filename).stem or raw_path.stem
    orig_suffix = Path(orig_filename).suffix or raw_path.suffix
    item_id = _allocate_item_id(orig_stem, file_hash, paths)
    proc_filename = f"{item_id}_raw{orig_suffix}"
    proc_copy = paths.processing / proc_filename

    try:
        shutil.copy2(raw_path, proc_copy)
        extracted = extract_text_with_info(proc_copy)
        original_text = extracted.text
        result = anonymizer.anonymize(original_text, score_threshold=score_threshold)
        warnings = recheck_anonymized_text(result.anonymized_text, anonymizer.dictionary)
        initial_anon_sha256 = compute_text_sha256(result.anonymized_text)

        # 仮出力を 03_Anonymized へ保存（UTF-8 BOMなし・LF）
        write_utf8_lf(_anonymized_path(item_id, paths), result.anonymized_text)

        # 対照表は処理中のみローカル専用領域へ一時保存（承認・隔離・破棄時に即消去）
        mapping_file = _mapping_path(item_id, paths)
        write_utf8_lf(mapping_file, json.dumps(result.mapping, ensure_ascii=False, indent=2))

        # 目視確認 UI 用のメタデータを 02_Processing へ保存
        meta = {
            "item_id": item_id,
            "filename": orig_filename,
            "proc_filename": proc_filename,
            "file_sha256": file_hash,
            "dictionary_sha256": dict_sha256,
            "initial_anonymized_sha256": initial_anon_sha256,
            "manual_edited": False,
            "owner_operator_id": op_raw.operator_id.strip(),
            "owner_display_name": op_raw.operator_name.strip(),
            "engine_mode": result.engine_mode,
            "source_encoding": extracted.source_encoding,
            "source_newline": extracted.source_newline,
            "encoding_converted": extracted.encoding_converted,
            "newline_converted": extracted.newline_converted,
            "conversion_summary": extracted.conversion_summary,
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
            "initial_warn": bool(warnings),
            "reviewed": False,
        }
        write_utf8_lf(_meta_path(item_id, paths), json.dumps(meta, ensure_ascii=False, indent=2))

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        status = "WARN" if warnings else "PASS"
        logger.log_event(
            filename=orig_filename,
            input_sha256=file_hash,
            dictionary_sha256=dict_sha256,
            action="ANONYMIZE",
            status=status,
            entity_counts=result.entity_counts,
            recheck_warnings_count=len(warnings),
            processing_ms=elapsed_ms,
            note=f"engine={result.engine_mode}; {extracted.conversion_summary}",
            operator=op_norm,
        )
        # 監査記録完了後に 01_RawData から削除（02_Processing 内に処理中として保持、承認時に消去）
        raw_path.unlink(missing_ok=True)
        return ProcessOutcome(
            filename=orig_filename,
            item_id=item_id,
            success=True,
            recheck_warnings=warnings,
            entity_counts=result.entity_counts,
            processing_ms=elapsed_ms,
            conversion_summary=extracted.conversion_summary,
        )

    except ClockAnomalyError:
        proc_copy.unlink(missing_ok=True)
        _anonymized_path(item_id, paths).unlink(missing_ok=True)
        _mapping_path(item_id, paths).unlink(missing_ok=True)
        _meta_path(item_id, paths).unlink(missing_ok=True)
        raise
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        err_dest = paths.error / orig_filename
        if err_dest.exists():
            err_dest = unique_path(paths.error, orig_stem, orig_suffix)
        if raw_path.exists():
            shutil.move(str(raw_path), str(err_dest))
        proc_copy.unlink(missing_ok=True)
        _anonymized_path(item_id, paths).unlink(missing_ok=True)
        _mapping_path(item_id, paths).unlink(missing_ok=True)
        _meta_path(item_id, paths).unlink(missing_ok=True)
        write_utf8_lf(paths.error / f"{err_dest.name}.error.txt", f"Error: {exc}\n")

        logger.log_event(
            filename=orig_filename,
            input_sha256=file_hash,
            dictionary_sha256=dict_sha256,
            action="ANONYMIZE",
            status="ERROR",
            processing_ms=elapsed_ms,
            note=str(exc),
            operator=op_norm,
        )
        return ProcessOutcome(
            filename=orig_filename,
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
    operator: OperatorContext | None = None,
    operator_id: str = "",
    operator_name: str = "",
    operator_role: str = "",
) -> Path:
    """目視確認・手動修正済みのテキストを再検査し、04_CleanData へ確定出力する（旧 4 ステップ互換 API：テスト・バッチ検証用）."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    logger.assert_clock_safe(operator=op)
    meta_file = _meta_path(item_id, paths)
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    warnings = recheck_anonymized_text(final_text, local_dict_source)

    dict_sha256 = _resolve_dictionary_sha256(local_dict_source, str(meta.get("dictionary_sha256", "")))
    initial_sha = str(meta.get("initial_anonymized_sha256", ""))
    manual_edited = bool(meta.get("manual_edited", False)) or (
        bool(initial_sha) and compute_text_sha256(final_text) != initial_sha
    )

    out_path = _clean_path(item_id, paths)
    existed_before = out_path.exists()

    # 出力書込から監査ログ確定までを単一保護区間とし、途中失敗時は新規出力物を巻き戻して一時データを保全
    try:
        write_utf8_lf(out_path, final_text)
        out_sha256 = compute_sha256(out_path)
        logger.log_event(
            filename=meta["filename"],
            input_sha256=meta["file_sha256"],
            output_sha256=out_sha256,
            dictionary_sha256=dict_sha256,
            action="APPROVE_EXPORT",
            status="WARN" if warnings else "PASS",
            entity_counts=meta.get("entity_counts", {}),
            recheck_warnings_count=len(warnings),
            manual_edited=manual_edited,
            note=f"output={out_path.name}",
            operator=op,
        )
    except Exception:
        if not existed_before:
            out_path.unlink(missing_ok=True)
        raise

    # 監査記録確定後に処理済みの一時データ・生データコピー・対照表・下書きを削除
    _cleanup_pending_item(meta, paths=paths)
    return out_path


def quarantine_item(
    item_id: str,
    reason: str,
    logger: AuditLogger,
    *,
    edited_text: str | None = None,
    paths: DataPaths = DEFAULT_PATHS,
    operator: OperatorContext | None = None,
    operator_id: str = "",
    operator_name: str = "",
    operator_role: str = "",
) -> None:
    """目視確認で NG と判断されたファイルの生データ(RawData)と匿名化後(Anonymized)を 05_Error_Files へ隔離する."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    logger.assert_clock_safe(operator=op)
    paths.ensure_dirs()
    meta_file = _meta_path(item_id, paths)
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    orig_filename = meta["filename"]
    orig_suffix = Path(orig_filename).suffix or ".txt"

    created_error_files: list[Path] = []

    def _track_if_new(dest: Path) -> None:
        if not dest.exists():
            created_error_files.append(dest)

    try:
        # 1. 処理前の生データ (RawData) を調査用として 05_Error_Files へ複製保存（元ファイルは監査確定後に削除）
        proc_file = _resolve_proc_file(meta, paths)
        raw_dest = paths.error / f"{item_id}_raw{orig_suffix}"
        if proc_file is not None and proc_file.exists():
            _track_if_new(raw_dest)
            shutil.copy2(str(proc_file), str(raw_dest))
        else:
            fallback_raw = paths.error / f"{item_id}_raw.txt"
            _track_if_new(fallback_raw)
            write_utf8_lf(fallback_raw, meta.get("original_text", ""))

        # 2. 匿名化後のデータ (Anonymized) を調査用として 05_Error_Files へ保存
        anon_file = _anonymized_path(item_id, paths)
        anon_dest = paths.error / f"{item_id}_anonymized.txt"
        if edited_text is not None:
            _track_if_new(anon_dest)
            write_utf8_lf(anon_dest, edited_text)
        elif anon_file.exists():
            _track_if_new(anon_dest)
            shutil.copy2(str(anon_file), str(anon_dest))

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
        reason_dest = paths.error / f"{item_id}_reason.txt"
        _track_if_new(reason_dest)
        write_utf8_lf(reason_dest, reason_body)

        # 4. 監査ログのコミット完了を先に確定（失敗時は作成した隔離出力を巻き戻し元データを保全）
        logger.log_event(
            filename=orig_filename,
            input_sha256=meta["file_sha256"],
            dictionary_sha256=str(meta.get("dictionary_sha256", "")),
            action="QUARANTINE",
            status="WARN",
            note=reason,
            operator=op,
        )
    except Exception:
        for created in created_error_files:
            created.unlink(missing_ok=True)
        raise

    # 5. 監査確定後にローカル一時ファイルを削除
    _cleanup_pending_item(meta, paths=paths)


# ==============================================================================
# シンプル UI 用パイプライン（フォルダ不問・即時匿名化・詳細再編集・一括出力）
# ==============================================================================
def ingest_uploaded_file(
    filename: str,
    data: bytes,
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    *,
    score_threshold: float = 0.5,
    paths: DataPaths = DEFAULT_PATHS,
    operator: OperatorContext | None = None,
    operator_id: str = "",
    operator_name: str = "",
    operator_role: str = "",
) -> ProcessOutcome:
    """画面から投入されたファイル（バイト列）をローカル作業領域へ受け取り、即座に匿名化・再検査する."""
    op_raw = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
        normalize=False,
    )
    logger.assert_clock_safe(operator=op_raw.normalized())
    paths.ensure_dirs()
    safe_name = Path(filename).name
    if not safe_name or safe_name in {".", ".."}:
        safe_name = "uploaded.txt"
    raw_dest = paths.raw / safe_name
    if raw_dest.exists():
        raw_dest = unique_path(paths.raw, Path(safe_name).stem or "uploaded", Path(safe_name).suffix)
    raw_dest.write_bytes(data)
    return process_raw_file(
        raw_dest,
        anonymizer,
        logger,
        score_threshold=score_threshold,
        paths=paths,
        operator=op_raw,
        display_filename=safe_name,
    )


def save_item_review(
    item_id: str,
    edited_text: str,
    *,
    local_dict_source: Path | LocalDictionary = LOCAL_DICT_PATH,
    paths: DataPaths = DEFAULT_PATHS,
) -> list[RecheckWarning]:
    """詳細ウィンドウでの確認・手動修正内容を保存し、確認済フラグを立てる（保存前なら再編集可能）."""
    meta_file = _meta_path(item_id, paths)
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    warnings = recheck_anonymized_text(edited_text, local_dict_source)

    write_utf8_lf(_anonymized_path(item_id, paths), edited_text)
    initial_sha = str(meta.get("initial_anonymized_sha256", ""))
    edited_sha = compute_text_sha256(edited_text)
    meta["manual_edited"] = (edited_sha != initial_sha) if initial_sha else True
    meta["recheck_warnings"] = [
        {
            "rule_name": w.rule_name,
            "matched_text": w.matched_text,
            "message": w.message,
        }
        for w in warnings
    ]
    meta["reviewed"] = True
    write_utf8_lf(meta_file, json.dumps(meta, ensure_ascii=False, indent=2))
    _draft_path(item_id, paths).unlink(missing_ok=True)
    return warnings


def _unique_dest_path(dest_dir: Path, orig_filename: str) -> Path:
    """出力先に同名ファイルがある場合は連番を付与し、上書き事故を防ぐ."""
    stem = Path(orig_filename).stem or "document"
    return unique_path(dest_dir, f"{stem}_安全化", ".txt")


_USB_SOURCE_DELETE_EXCLUDED_DIRS: frozenset[str] = USB_EXCLUDED_SCAN_DIRS


def _index_usb_candidate_paths(
    usb_mount: Path,
    target_names: set[str],
) -> dict[str, list[Path]]:
    """USB 内を 1 回だけ走査し、除外フォルダ外の同名候補ファイル一覧をインデックス化する."""
    indexed: dict[str, list[Path]] = {}
    if not target_names or not usb_mount.is_dir():
        return indexed

    def _walk(directory: Path) -> None:
        try:
            entries = list(directory.iterdir())
        except OSError:
            return
        for entry in entries:
            if entry.name.startswith("."):
                continue
            if entry.is_dir():
                if entry.name in _USB_SOURCE_DELETE_EXCLUDED_DIRS:
                    continue
                _walk(entry)
            elif entry.is_file() and entry.name in target_names:
                indexed.setdefault(entry.name, []).append(entry)

    _walk(usb_mount)
    return indexed


def _find_matching_from_index(
    indexed_paths: dict[str, list[Path]],
    filename: str,
    expected_hashes: set[str],
) -> list[Path]:
    """事前インデックス済みの候補パスから SHA-256 完全一致ファイル一覧を非破壊で特定する."""
    candidates = indexed_paths.get(filename)
    if not candidates or not expected_hashes:
        return []
    matched: list[Path] = []
    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            if compute_sha256(candidate) in expected_hashes:
                matched.append(candidate)
        except OSError:
            continue
    return matched


def _delete_paths_from_index(
    indexed_paths: dict[str, list[Path]],
    filename: str,
    targets: list[Path],
) -> int:
    """特定済みの一致パス群を実削除し、インデックスから除外する."""
    if not targets:
        return 0
    target_set = set(targets)
    deleted = 0
    failed: set[Path] = set()
    for target in targets:
        try:
            if target.is_file():
                target.unlink(missing_ok=True)
                deleted += 1
        except OSError:
            failed.add(target)
    if filename in indexed_paths:
        indexed_paths[filename] = [
            p for p in indexed_paths[filename] if (p not in target_set) or (p in failed)
        ]
    return deleted


def _delete_matching_from_index(
    indexed_paths: dict[str, list[Path]],
    filename: str,
    expected_hashes: set[str],
) -> int:
    """事前インデックス済みの候補パスから SHA-256 完全一致ファイルのみを安全削除する."""
    matched = _find_matching_from_index(indexed_paths, filename, expected_hashes)
    return _delete_paths_from_index(indexed_paths, filename, matched)


def delete_matching_usb_sources(
    usb_mount: Path,
    targets: list[tuple[str, str]],
) -> int:
    """USB 内から (ファイル名, SHA-256) が完全一致する元ファイルのみを安全に削除する."""
    if not targets or not usb_mount.is_dir():
        return 0

    target_map: dict[str, set[str]] = {}
    for fname, sha in targets:
        if fname and sha:
            target_map.setdefault(fname, set()).add(sha)
    if not target_map:
        return 0

    indexed = _index_usb_candidate_paths(usb_mount, set(target_map.keys()))
    deleted = 0
    for fname, hashes in target_map.items():
        deleted += _delete_matching_from_index(indexed, fname, hashes)
    return deleted


def _evaluate_pending_item(
    item: dict[str, Any],
    *,
    local_dict_source: Path | LocalDictionary,
) -> tuple[list[RecheckWarning], str, bool, str]:
    """承認待ちアイテムの再検査・辞書ハッシュ・手動編集判定のみを非破壊で行う."""
    final_text = item["anonymized_text"]
    reviewed_tag = "manual" if item.get("reviewed") else "auto"

    warnings = recheck_anonymized_text(final_text, local_dict_source)
    dict_sha256 = _resolve_dictionary_sha256(
        local_dict_source, str(item.get("dictionary_sha256", ""))
    )
    initial_sha = str(item.get("initial_anonymized_sha256", ""))
    manual_edited = bool(item.get("manual_edited", False)) or (
        bool(initial_sha) and compute_text_sha256(final_text) != initial_sha
    )
    return warnings, dict_sha256, manual_edited, reviewed_tag


def _cleanup_pending_item(
    item: dict[str, Any],
    *,
    paths: DataPaths,
) -> None:
    """承認待ちアイテムに紐づくローカル一時データ（仮匿名化・対照表・下書き・生コピー・メタ）を消去する."""
    item_id = str(item.get("item_id", "")).strip()
    if item_id:
        _anonymized_path(item_id, paths).unlink(missing_ok=True)
        _mapping_path(item_id, paths).unlink(missing_ok=True)
        _draft_path(item_id, paths).unlink(missing_ok=True)
        _meta_path(item_id, paths).unlink(missing_ok=True)
    proc_file = _resolve_proc_file(item, paths)
    if proc_file is not None:
        proc_file.unlink(missing_ok=True)


def finalize_and_export_to_usb(
    usb_mount: Path,
    logger: AuditLogger,
    *,
    local_dict_source: Path | LocalDictionary = LOCAL_DICT_PATH,
    delete_usb_source: bool = False,
    paths: DataPaths = DEFAULT_PATHS,
    operator: OperatorContext | None = None,
    operator_id: str = "",
    operator_name: str = "",
    operator_role: str = "",
) -> ExportSummary:
    """確認待ちアイテムを一括承認して USB/安全化済み へ書き出し、監査確定後にローカル一時データを消去する."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    logger.assert_clock_safe(operator=op)
    paths.ensure_dirs()
    dest_dir = usb_mount / USB_OUTPUT_DIRNAME
    dest_dir.mkdir(parents=True, exist_ok=True)

    pending = list_pending_reviews(paths)
    exported_names: list[str] = []
    deleted_src_total = 0
    resolved_dict = _ensure_local_dictionary(local_dict_source) if pending else local_dict_source

    # 元ファイル自動削除 ON 時は USB 内を 1 回だけ事前走査して候補パスをインデックス化（O(M)）
    usb_source_index: dict[str, list[Path]] = {}
    if delete_usb_source and pending:
        target_names = {
            str(it.get("filename", ""))
            for it in pending
            if it.get("filename") and it.get("file_sha256")
        }
        usb_source_index = _index_usb_candidate_paths(usb_mount, target_names)

    for item in pending:
        orig_filename = item["filename"]
        orig_sha = str(item.get("file_sha256", ""))
        final_text = item["anonymized_text"]

        # 1. 非破壊の再検査・一致 USB 元特定を先に完了する（出力書込前の例外でゴミを残さない）
        warnings, dict_sha256, manual_edited, reviewed_tag = _evaluate_pending_item(
            item,
            local_dict_source=resolved_dict,
        )

        matching_usb_sources: list[Path] = []
        if delete_usb_source and orig_filename and orig_sha:
            matching_usb_sources = _find_matching_from_index(usb_source_index, orig_filename, {orig_sha})

        # 2. USB 書込から監査ログ確定までを保護区間とし、失敗時は新規出力物を巻き戻してローカル/USB 元を保全
        out_path = _unique_dest_path(dest_dir, orig_filename)
        try:
            write_utf8_lf(out_path, final_text)
            out_sha256 = compute_sha256(out_path)
            logger.log_event(
                filename=orig_filename,
                input_sha256=orig_sha,
                output_sha256=out_sha256,
                dictionary_sha256=dict_sha256,
                action="APPROVE_EXPORT",
                status="WARN" if warnings else "PASS",
                entity_counts=item.get("entity_counts", {}),
                recheck_warnings_count=len(warnings),
                manual_edited=manual_edited,
                note=(
                    f"output={out_path.name}; review={reviewed_tag}; "
                    f"delete_usb_source={int(bool(delete_usb_source))}; "
                    f"deleted_src_count={len(matching_usb_sources)}"
                ),
                operator=op,
            )
        except Exception:
            out_path.unlink(missing_ok=True)
            raise

        # 3. 監査確定後にローカル一時データを削除し、その後 USB 元ファイルを削除
        exported_names.append(out_path.name)
        _cleanup_pending_item(item, paths=paths)

        if matching_usb_sources:
            item_deleted_src = _delete_paths_from_index(
                usb_source_index,
                orig_filename,
                matching_usb_sources,
            )
            deleted_src_total += item_deleted_src

    # 旧フロー等で 04_CleanData に残っていたファイルがあれば併せて搬出・消去
    for cf in list_clean_files(paths):
        dest_file = dest_dir / cf.name
        if dest_file.exists():
            dest_file = _unique_dest_path(dest_dir, cf.name)
        shutil.copy2(cf, dest_file)
        cf.unlink(missing_ok=True)
        exported_names.append(dest_file.name)

    return ExportSummary(
        exported_count=len(exported_names),
        dest_dir=dest_dir,
        exported_names=exported_names,
        deleted_source_count=deleted_src_total,
    )


def finalize_and_collect_downloads(
    logger: AuditLogger,
    *,
    local_dict_source: Path | LocalDictionary = LOCAL_DICT_PATH,
    paths: DataPaths = DEFAULT_PATHS,
    operator: OperatorContext | None = None,
    operator_id: str = "",
    operator_name: str = "",
    operator_role: str = "",
) -> list[tuple[str, bytes]]:
    """USB 未接続時のフォールバック: 一括承認してダウンロード用 (ファイル名, UTF-8バイト列) を返す."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    logger.assert_clock_safe(operator=op)
    paths.ensure_dirs()
    pending = list_pending_reviews(paths)
    results: list[tuple[str, bytes]] = []
    used_names: set[str] = set()
    resolved_dict = _ensure_local_dictionary(local_dict_source) if pending else local_dict_source

    for item in pending:
        orig_filename = item["filename"]
        final_text = item["anonymized_text"]
        normalized = normalize_newlines_lf(final_text)

        stem = Path(orig_filename).stem or "document"
        out_name = f"{stem}_安全化.txt"
        idx = 2
        while out_name in used_names:
            out_name = f"{stem}_安全化_{idx}.txt"
            idx += 1
        used_names.add(out_name)

        out_bytes = normalized.encode("utf-8")
        out_sha256 = compute_bytes_sha256(out_bytes)

        warnings, dict_sha256, manual_edited, reviewed_tag = _evaluate_pending_item(
            item,
            local_dict_source=resolved_dict,
        )

        # 監査ログ確定を先行させ、失敗時はローカル一時データを保全する
        logger.log_event(
            filename=orig_filename,
            input_sha256=item.get("file_sha256", ""),
            output_sha256=out_sha256,
            dictionary_sha256=dict_sha256,
            action="APPROVE_DOWNLOAD",
            status="WARN" if warnings else "PASS",
            entity_counts=item.get("entity_counts", {}),
            recheck_warnings_count=len(warnings),
            manual_edited=manual_edited,
            note=f"download={out_name}; review={reviewed_tag}",
            operator=op,
        )

        _cleanup_pending_item(item, paths=paths)
        results.append((out_name, out_bytes))

    return results


def export_quarantined_to_usb_root(
    usb_mount: Path,
    *,
    paths: DataPaths = DEFAULT_PATHS,
) -> tuple[int, Path]:
    """ローカル 05_Error_Files の隔離ファイルを USB/要確認_隔離 へ書き出す."""
    err_files = list_error_files(paths)
    dest_dir = usb_mount / USB_ERROR_DIRNAME
    if not err_files:
        return 0, dest_dir
    dest_dir.mkdir(parents=True, exist_ok=True)
    for ef in err_files:
        shutil.copy2(ef, dest_dir / ef.name)
    return len(err_files), dest_dir


def discard_pending_items(
    paths: DataPaths = DEFAULT_PATHS,
    *,
    logger: AuditLogger | None = None,
    operator: OperatorContext | None = None,
    operator_id: str = "",
    operator_name: str = "",
    operator_role: str = "",
    reason: str = "",
) -> int:
    """保存前の処理待ち一時ファイル（生データ・仮匿名化・メタ）を破棄して初期状態へ戻す."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    if logger is not None:
        logger.assert_clock_safe(operator=op)
    paths.ensure_dirs()
    count = 0
    discarded_names: list[str] = []
    prev_owners: list[str] = []
    for meta_file in list(paths.processing.glob("*.meta.json")):
        fallback_item_id = meta_file.name[: -len(".meta.json")]
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None

        try:
            if isinstance(data, dict):
                item_id = str(data.get("item_id", "") or fallback_item_id).strip()
                orig_filename = str(data.get("filename", "") or "").strip()
                owner_id = str(data.get("owner_operator_id", "") or "").strip()
                if owner_id and owner_id not in prev_owners:
                    prev_owners.append(owner_id)
                if orig_filename:
                    discarded_names.append(orig_filename)
                proc_file = _resolve_proc_file(data, paths)
                if proc_file is not None:
                    proc_file.unlink(missing_ok=True)
            else:
                item_id = fallback_item_id
                discarded_names.append(meta_file.name)

            if item_id:
                _anonymized_path(item_id, paths).unlink(missing_ok=True)
                _mapping_path(item_id, paths).unlink(missing_ok=True)
                _draft_path(item_id, paths).unlink(missing_ok=True)
                if not isinstance(data, dict):
                    for orphan_proc in paths.processing.glob(f"{glob.escape(item_id)}_*"):
                        if orphan_proc.is_file():
                            orphan_proc.unlink(missing_ok=True)
            meta_file.unlink(missing_ok=True)
            count += 1
        except (OSError, TypeError, AttributeError):
            continue
    for df in list(paths.processing.glob("*.draft.json")):
        df.unlink(missing_ok=True)
    for mf in list(paths.mappings.glob("*.mapping.json")):
        mf.unlink(missing_ok=True)
    for rf in list_raw_files(paths):
        rf.unlink(missing_ok=True)

    if logger is not None and count > 0:
        note_parts = [f"count={count}"]
        if prev_owners:
            note_parts.append(f"prev_owner={','.join(prev_owners)}")
        if reason:
            safe_reason = sanitize_audit_note_value(reason)
            if safe_reason:
                note_parts.append(f"reason={safe_reason}")
        logger.log_event(
            filename=", ".join(discarded_names[:10]),
            file_sha256="",
            action="DISCARD",
            status="INFO",
            note="; ".join(note_parts),
            operator=op,
        )
    return count


def _prepare_dict_audit_op(
    logger: AuditLogger,
    *,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
    assert_clock: bool = True,
) -> OperatorContext:
    """辞書・カテゴリ・誤検出除外 CRUD の操作者解決と時刻防衛チェックを共通化する."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    if assert_clock:
        logger.assert_clock_safe(operator=op)
    return op


def _log_dict_audit_event(
    logger: AuditLogger,
    dictionary: LocalDictionary,
    *,
    action: str,
    note: str,
    operator: OperatorContext,
) -> None:
    """語句本文を平文保存しない辞書・カテゴリ・誤検出除外の共通監査記録ヘルパー."""
    logger.log_event(
        action=action,
        status="INFO",
        dictionary_sha256=dictionary.dictionary_sha256,
        note=note,
        operator=operator,
    )


def add_dictionary_term_with_audit(
    dictionary: LocalDictionary,
    category: str,
    term: str,
    logger: AuditLogger,
    *,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> bool:
    """辞書へ語句を追加し、語句本文を平文保存せずに DICT_ADD 監査ログを記録する."""
    op = _prepare_dict_audit_op(
        logger,
        operator=operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    added = dictionary.add_term(category, term, added_by=op.operator_id)
    if added:
        _log_dict_audit_event(
            logger,
            dictionary,
            action="DICT_ADD",
            note=f"category={category}; count=1; dictionary_sha256={dictionary.dictionary_sha256}",
            operator=op,
        )
    return added


def disable_dictionary_term_with_audit(
    dictionary: LocalDictionary,
    category: str,
    term: str,
    logger: AuditLogger,
    *,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> bool:
    """辞書から語句を論理無効化し、語句本文を平文保存せずに DICT_DELETE 監査ログを記録する."""
    op = _prepare_dict_audit_op(
        logger,
        operator=operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    disabled = dictionary.disable_term(category, term, operator_id=op.operator_id)
    if disabled:
        _log_dict_audit_event(
            logger,
            dictionary,
            action="DICT_DELETE",
            note=f"category={category}; count=1; dictionary_sha256={dictionary.dictionary_sha256}",
            operator=op,
        )
    return disabled


def enable_dictionary_term_with_audit(
    dictionary: LocalDictionary,
    category: str,
    term: str,
    logger: AuditLogger,
    *,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> bool:
    """論理無効化済みの語句を再有効化し、語句本文を平文保存せずに DICT_ADD 監査ログを記録する."""
    op = _prepare_dict_audit_op(
        logger,
        operator=operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    enabled = dictionary.enable_term(category, term, operator_id=op.operator_id)
    if enabled:
        _log_dict_audit_event(
            logger,
            dictionary,
            action="DICT_ADD",
            note=f"category={category}; count=1; reactivated=1; dictionary_sha256={dictionary.dictionary_sha256}",
            operator=op,
        )
    return enabled


def _assert_custom_category_admin(
    op: OperatorContext,
    *,
    auth_store: AuthStore | None = None,
    flag_path: Path | None = None,
) -> int:
    """隠しフラグ（ファイル存在＋JSON フラグ true）と管理者権限を二重検証し上限数を返す."""
    enabled, max_categories = load_custom_dict_categories_feature(flag_path)
    if not enabled:
        raise PermissionError("この端末では辞書の種類追加機能は有効化されていません。")
    assert_active_permission(
        op.operator_id,
        op.operator_role,
        "manage_settings",
        auth_store=auth_store,
        role_error_message="辞書の種類管理は管理者のみ実行できます。",
        active_error_message="辞書の種類管理は有効な管理者アカウントのみ実行できます。",
    )
    return max_categories


def add_dictionary_category_with_audit(
    dictionary: LocalDictionary,
    display_label: str,
    logger: AuditLogger,
    *,
    category_key: str = "",
    short_label: str = "",
    auth_store: AuthStore | None = None,
    flag_path: Path | None = None,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> CustomDictionaryCategory:
    """隠し設定有効時かつ管理者のみ、カスタム辞書カテゴリを追加し DICT_CATEGORY_ADD を記録する."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    max_categories = _assert_custom_category_admin(op, auth_store=auth_store, flag_path=flag_path)
    logger.assert_clock_safe(operator=op)
    created = dictionary.add_custom_category(
        display_label,
        category_key=category_key,
        short_label=short_label,
        created_by=op.operator_id,
        max_categories=max_categories,
    )
    logger.log_event(
        action="DICT_CATEGORY_ADD",
        status="INFO",
        dictionary_sha256=dictionary.dictionary_sha256,
        note=f"category_key={created.category_key}",
        operator=op,
    )
    return created


def disable_dictionary_category_with_audit(
    dictionary: LocalDictionary,
    category_key: str,
    logger: AuditLogger,
    *,
    auth_store: AuthStore | None = None,
    flag_path: Path | None = None,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> bool:
    """隠し設定有効時かつ管理者のみ、カスタム辞書カテゴリを論理無効化し DICT_CATEGORY_DISABLE を記録する."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    _assert_custom_category_admin(op, auth_store=auth_store, flag_path=flag_path)
    logger.assert_clock_safe(operator=op)
    disabled = dictionary.disable_custom_category(category_key)
    if disabled:
        logger.log_event(
            action="DICT_CATEGORY_DISABLE",
            status="INFO",
            dictionary_sha256=dictionary.dictionary_sha256,
            note=f"category_key={str(category_key).strip().upper()}",
            operator=op,
        )
    return disabled


def enable_dictionary_category_with_audit(
    dictionary: LocalDictionary,
    category_key: str,
    logger: AuditLogger,
    *,
    auth_store: AuthStore | None = None,
    flag_path: Path | None = None,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> bool:
    """隠し設定有効時かつ管理者のみ、無効化済みカスタム辞書カテゴリを再有効化し監査ログを記録する."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    max_categories = _assert_custom_category_admin(op, auth_store=auth_store, flag_path=flag_path)
    logger.assert_clock_safe(operator=op)
    enabled = dictionary.enable_custom_category(category_key, max_categories=max_categories)
    if enabled:
        logger.log_event(
            action="DICT_CATEGORY_ADD",
            status="INFO",
            dictionary_sha256=dictionary.dictionary_sha256,
            note=f"category_key={str(category_key).strip().upper()}; reactivated=1",
            operator=op,
        )
    return enabled


def _assert_recheck_exclusion_admin(
    op: OperatorContext,
    *,
    auth_store: AuthStore | None = None,
) -> None:
    """誤検出除外リスト管理の管理者権限および DB 上の有効管理者を二重検証する."""
    assert_active_permission(
        op.operator_id,
        op.operator_role,
        "manage_settings",
        auth_store=auth_store,
        role_error_message="誤検出の除外リスト管理は管理者のみ実行できます。",
        active_error_message="誤検出の除外リスト管理は有効な管理者アカウントのみ実行できます。",
    )


def refresh_pending_recheck_warnings(
    local_dict_source: Path | LocalDictionary,
    *,
    paths: DataPaths = DEFAULT_PATHS,
) -> int:
    """保留中ファイルの再検査警告一覧を最新の辞書・誤検出除外リストで再同期する."""
    if not paths.processing.is_dir():
        return 0
    dictionary = (
        local_dict_source
        if isinstance(local_dict_source, LocalDictionary)
        else LocalDictionary(local_dict_source)
    )
    updated = 0
    for meta_file in sorted(paths.processing.glob("*.meta.json")):
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict):
            continue
        item_id = str(meta.get("item_id", "")).strip()
        if not item_id:
            continue
        anon_file = _anonymized_path(item_id, paths)
        if not anon_file.is_file():
            continue
        try:
            anon_text = anon_file.read_text(encoding="utf-8")
        except OSError:
            continue
        warnings = recheck_anonymized_text(anon_text, dictionary)
        new_serialized = [
            {
                "rule_name": w.rule_name,
                "matched_text": w.matched_text,
                "message": w.message,
            }
            for w in warnings
        ]
        if meta.get("recheck_warnings") != new_serialized:
            meta["recheck_warnings"] = new_serialized
            write_utf8_lf(meta_file, json.dumps(meta, ensure_ascii=False, indent=2))
            updated += 1
    return updated


def add_recheck_exclusion_with_audit(
    dictionary: LocalDictionary,
    term: str,
    logger: AuditLogger,
    *,
    note: str = "",
    auth_store: AuthStore | None = None,
    paths: DataPaths | None = None,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> bool:
    """管理者のみ敬称チェックの誤検出除外語句を追加し、語句本文を平文保存せずに監査ログへ記録する."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    _assert_recheck_exclusion_admin(op, auth_store=auth_store)
    logger.assert_clock_safe(operator=op)
    cleaned = validate_recheck_exclusion_term(term)
    was_inactive = any(
        str(r["term"]) == cleaned and int(r.get("is_active", 1)) == 0
        for r in dictionary.list_recheck_exclusions(include_inactive=True)
    )
    added = dictionary.add_recheck_exclusion(cleaned, added_by=op.operator_id, note=note)
    if added:
        note_parts = [
            "rule=REMAINING_HONORIFIC_NAME",
            "count=1",
            f"exclusions_sha256={dictionary.recheck_exclusions_sha256}",
        ]
        if was_inactive:
            note_parts.append("reactivated=1")
        logger.log_event(
            action="RECHECK_EXCL_ADD",
            status="INFO",
            dictionary_sha256=dictionary.dictionary_sha256,
            note="; ".join(note_parts),
            operator=op,
        )
        if paths is not None:
            refresh_pending_recheck_warnings(dictionary, paths=paths)
    return added


def disable_recheck_exclusion_with_audit(
    dictionary: LocalDictionary,
    term: str,
    logger: AuditLogger,
    *,
    auth_store: AuthStore | None = None,
    paths: DataPaths | None = None,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> bool:
    """管理者のみ敬称チェックの誤検出除外語句を論理無効化し、語句本文を平文保存せずに監査ログへ記録する."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    _assert_recheck_exclusion_admin(op, auth_store=auth_store)
    logger.assert_clock_safe(operator=op)
    disabled = dictionary.disable_recheck_exclusion(term, operator_id=op.operator_id)
    if disabled:
        logger.log_event(
            action="RECHECK_EXCL_DELETE",
            status="INFO",
            dictionary_sha256=dictionary.dictionary_sha256,
            note=(
                "rule=REMAINING_HONORIFIC_NAME; count=1; "
                f"exclusions_sha256={dictionary.recheck_exclusions_sha256}"
            ),
            operator=op,
        )
        if paths is not None:
            refresh_pending_recheck_warnings(dictionary, paths=paths)
    return disabled


def enable_recheck_exclusion_with_audit(
    dictionary: LocalDictionary,
    term: str,
    logger: AuditLogger,
    *,
    auth_store: AuthStore | None = None,
    paths: DataPaths | None = None,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> bool:
    """管理者のみ論理無効化済みの誤検出除外語句を再有効化し、語句本文を平文保存せずに監査ログへ記録する."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    _assert_recheck_exclusion_admin(op, auth_store=auth_store)
    logger.assert_clock_safe(operator=op)
    enabled = dictionary.enable_recheck_exclusion(term, operator_id=op.operator_id)
    if enabled:
        logger.log_event(
            action="RECHECK_EXCL_ADD",
            status="INFO",
            dictionary_sha256=dictionary.dictionary_sha256,
            note=(
                "rule=REMAINING_HONORIFIC_NAME; count=1; reactivated=1; "
                f"exclusions_sha256={dictionary.recheck_exclusions_sha256}"
            ),
            operator=op,
        )
        if paths is not None:
            refresh_pending_recheck_warnings(dictionary, paths=paths)
    return enabled
