"""監査ログ ハッシュチェーン算出・全件検証・提出用 CSV＋検証レポート生成モジュール."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime
import hashlib
import io
import json
from pathlib import Path
from typing import Any

from src.audit_migration import LEGACY_MARKER
from src.audit_policy import PlanPolicy
from src.common import (
    atomic_write_bytes,
    compute_bytes_sha256,
    format_iso,
    parse_iso,
    write_utf8_lf,
)
from src.config import USB_AUDIT_EXPORT_DIRNAME

GENESIS_HASH = "GENESIS"

# audit_and_auth_spec.md §4.5 の監査提出用 CSV 規定 16 カラム
AUDIT_CSV_COLUMNS: tuple[str, ...] = (
    "id",
    "timestamp",
    "operator_id",
    "operator_name",
    "action",
    "status",
    "filename",
    "input_sha256",
    "output_sha256",
    "dictionary_sha256",
    "entity_counts_json",
    "recheck_warnings_count",
    "manual_edited",
    "note",
    "prev_hash",
    "entry_hash",
)


@dataclass(frozen=True)
class ChainIssue:
    """ハッシュチェーン整合性検証で検出された不整合 1 件."""

    row_id: int
    reason: str


@dataclass(frozen=True)
class AuditVerificationResult:
    """全件ハッシュチェーン検証の実行結果."""

    ok: bool
    total_rows: int
    verified_rows: int
    legacy_rows: int
    tampered_ids: tuple[int, ...]
    issues: tuple[ChainIssue, ...]
    pruned_checkpoint_count: int
    latest_prune_note: str
    checked_at: str


@dataclass(frozen=True)
class AuditExportResult:
    """監査提出用 USB エクスポート（CSV + 検証レポート TXT）の実行結果."""

    dest_dir: Path
    csv_path: Path
    report_path: Path
    csv_sha256: str
    exported_count: int
    date_from: str | None
    date_to: str | None
    verification: AuditVerificationResult


def compute_entry_hash(prev_hash: str, fields: dict[str, Any]) -> str:
    """監査レコード全主要フィールド＋prev_hash の正規化 JSON から SHA-256 を算出する."""
    payload = {
        "prev_hash": str(prev_hash),
        "timestamp": str(fields.get("timestamp", "")),
        "operator_id": str(fields.get("operator_id", "")),
        "operator_name": str(fields.get("operator_name", "")),
        "operator_role": str(fields.get("operator_role", "")),
        "action": str(fields.get("action", "")),
        "status": str(fields.get("status", "")),
        "filename": str(fields.get("filename", "")),
        "input_sha256": str(fields.get("input_sha256", "")),
        "output_sha256": str(fields.get("output_sha256", "")),
        "dictionary_sha256": str(fields.get("dictionary_sha256", "")),
        "entity_counts_json": str(fields.get("entity_counts_json", "{}")),
        "recheck_warnings_count": int(fields.get("recheck_warnings_count", 0)),
        "manual_edited": int(fields.get("manual_edited", 0)),
        "processing_ms": int(fields.get("processing_ms", 0)),
        "note": str(fields.get("note", "")),
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def parse_prune_checkpoint(note: str) -> dict[str, Any] | None:
    """RETENTION_PRUNE チェックポイント JSON を解析する."""
    if not note:
        return None
    try:
        data = json.loads(note)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    if "pruned_tail_hash" not in data or "pruned_until_id" not in data:
        return None
    return data


def verify_audit_rows(
    rows: list[dict[str, Any]],
    *,
    checked_at: str,
) -> AuditVerificationResult:
    """id 昇順の監査レコード一覧に対して全件ハッシュチェーン整合性を検証する."""
    total_rows = len(rows)
    issues: list[ChainIssue] = []
    tampered_id_set: set[int] = set()

    def _record_issue(row_id: int, reason: str) -> None:
        tampered_id_set.add(row_id)
        issues.append(ChainIssue(row_id=row_id, reason=reason))

    # 1. 先頭の連続する LEGACY 移行ブロックを分離
    idx = 0
    while idx < total_rows:
        r = rows[idx]
        if r["prev_hash"] == LEGACY_MARKER and r["entry_hash"] == LEGACY_MARKER:
            idx += 1
        else:
            break
    legacy_rows = idx
    chain_rows = rows[idx:]

    if not chain_rows:
        return AuditVerificationResult(
            ok=True,
            total_rows=total_rows,
            verified_rows=0,
            legacy_rows=legacy_rows,
            tampered_ids=(),
            issues=(),
            pruned_checkpoint_count=0,
            latest_prune_note="",
            checked_at=checked_at,
        )

    # 2. 各チェーン行の entry_hash 再計算と連鎖チェック
    valid_prune_checkpoints: list[tuple[int, dict[str, Any], str]] = []
    prev_row: dict[str, Any] | None = None

    for pos, row in enumerate(chain_rows):
        rid = int(row["id"])
        if row["prev_hash"] == LEGACY_MARKER or row["entry_hash"] == LEGACY_MARKER:
            _record_issue(rid, "チェーン開始後に LEGACY マーカーが混入しています。")
            prev_row = row
            continue

        expected_hash = compute_entry_hash(str(row["prev_hash"]), row)
        row_hash_valid = expected_hash == str(row["entry_hash"])
        if not row_hash_valid:
            _record_issue(rid, "entry_hash が再計算値と一致しません（レコード内容の改変疑い）。")

        if pos > 0 and prev_row is not None:
            if str(row["prev_hash"]) != str(prev_row["entry_hash"]):
                _record_issue(
                    rid,
                    "prev_hash が直前行の entry_hash と一致しません（途中行の削除または挿入疑い）。",
                )

        if row["action"] == "RETENTION_PRUNE" and row_hash_valid:
            cp = parse_prune_checkpoint(str(row["note"]))
            if cp is not None:
                valid_prune_checkpoints.append((rid, cp, str(row["note"])))

        prev_row = row

    # 3. チェーン先頭行の起点検証（GENESIS または正規 RETENTION_PRUNE チェックポイント）
    first_row = chain_rows[0]
    first_id = int(first_row["id"])
    first_prev = str(first_row["prev_hash"])

    latest_prune_note = valid_prune_checkpoints[-1][2] if valid_prune_checkpoints else ""

    if first_prev != GENESIS_HASH:
        matched_checkpoint = False
        if valid_prune_checkpoints:
            _, latest_cp, _ = valid_prune_checkpoints[-1]
            cp_tail = str(latest_cp.get("pruned_tail_hash", "")).strip().lower()
            try:
                cp_until_id = int(latest_cp.get("pruned_until_id", -1))
                cp_pruned_count = int(latest_cp.get("pruned_count", 0))
            except (TypeError, ValueError):
                cp_until_id = -1
                cp_pruned_count = 0
            tail_is_hex64 = len(cp_tail) == 64 and all(c in "0123456789abcdef" for c in cp_tail)
            if tail_is_hex64 and cp_tail == first_prev.lower() and 0 < cp_until_id < first_id and cp_pruned_count >= 1:
                matched_checkpoint = True

        if not matched_checkpoint:
            _record_issue(
                first_id,
                "先頭行の prev_hash が GENESIS または正規の RETENTION_PRUNE チェックポイントと一致しません（先頭行の欠損疑い）。",
            )

    tampered_ids = tuple(sorted(tampered_id_set))
    return AuditVerificationResult(
        ok=len(tampered_ids) == 0,
        total_rows=total_rows,
        verified_rows=len(chain_rows),
        legacy_rows=legacy_rows,
        tampered_ids=tampered_ids,
        issues=tuple(issues),
        pruned_checkpoint_count=len(valid_prune_checkpoints),
        latest_prune_note=latest_prune_note,
        checked_at=checked_at,
    )


_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_CSV_TEXT_NEUTRALIZE_COLS = frozenset({"operator_id", "operator_name", "filename", "note"})


def _neutralize_csv_cell(col: str, val: Any) -> Any:
    """Excel での CSV 数式インジェクションを防ぐため、自由テキスト列の危険先頭記号を無害化する."""
    if col not in _CSV_TEXT_NEUTRALIZE_COLS or not isinstance(val, str) or not val:
        return val
    if val[0] in _CSV_FORMULA_PREFIXES:
        return "'" + val
    return val


def filter_audit_rows_by_date(
    all_rows: list[dict[str, Any]],
    *,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[dict[str, Any]]:
    """監査ログ行一覧を指定期間（JST 日付境界、両端含む）で絞り込む（SSOT）."""
    if date_from is None and date_to is None:
        return list(all_rows)
    filtered: list[dict[str, Any]] = []
    for item in all_rows:
        dt = parse_iso(str(item.get("timestamp", "")))
        if dt is None:
            continue
        d = dt.date()
        if date_from is not None and d < date_from:
            continue
        if date_to is not None and d > date_to:
            continue
        filtered.append(item)
    return filtered


def _unique_audit_export_pair(
    dest_dir: Path,
    csv_stem: str,
    report_stem: str,
) -> tuple[Path, Path]:
    """CSV と改ざん検証レポート TXT に常に同じ連番を採番する."""
    idx = 1
    while True:
        suffix_num = "" if idx == 1 else f"_{idx}"
        csv_cand = dest_dir / f"{csv_stem}{suffix_num}.csv"
        rep_cand = dest_dir / f"{report_stem}{suffix_num}.txt"
        if not csv_cand.exists() and not rep_cand.exists():
            return csv_cand, rep_cand
        idx += 1


def build_audit_csv_bytes(
    rows: list[dict[str, Any]],
    *,
    csv_encoding: str = "utf-8-sig",
) -> bytes:
    """監査提出用 CSV（規定 16 カラム・LF 改行）をエンコード済みバイト列で生成する."""
    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf, lineterminator="\n")
    writer.writerow(AUDIT_CSV_COLUMNS)
    for row in rows:
        writer.writerow([_neutralize_csv_cell(col, row.get(col, "")) for col in AUDIT_CSV_COLUMNS])
    return csv_buf.getvalue().encode(csv_encoding)


def build_audit_verify_report_text(
    *,
    now_dt: datetime,
    operator_id: str,
    operator_name: str,
    date_from: date | None,
    date_to: date | None,
    rows: list[dict[str, Any]],
    prune_rows: list[dict[str, Any]],
    verification: AuditVerificationResult,
    active_policy: PlanPolicy,
    csv_name: str,
    csv_sha256: str,
    csv_encoding: str,
) -> str:
    """監査提出用の改ざん検証レポート TXT 本文（audit_and_auth_spec.md §4.5 全要件）を構築する."""
    clock_anomalies = [r for r in rows if r.get("action") == "CLOCK_ANOMALY"]
    time_adjusts = [r for r in rows if r.get("action") == "TIME_ADJUST"]

    period_label = (
        f"{date_from.isoformat() if date_from else '指定なし'} ～ "
        f"{date_to.isoformat() if date_to else '指定なし'}"
    )
    verdict_line = (
        "PASS: 改ざん検知 0 件"
        if verification.ok
        else f"FAIL: 改ざん検知 {len(verification.tampered_ids)} 件 (該当 ID: {', '.join(str(i) for i in verification.tampered_ids)})"
    )

    lines: list[str] = [
        "========================================================================",
        "AI CleanGate 監査ログ整合性検証レポート",
        "========================================================================",
        f"検証・出力日時       : {format_iso(now_dt)}",
        f"出力実行管理者       : {operator_name} ({operator_id})",
        f"出力対象期間         : {period_label}",
        f"出力レコード件数     : {len(rows)} 件",
        "",
        "[1. 全件ハッシュチェーン整合性検証結果]",
        f"判定                 : {verdict_line}",
        f"DB 総レコード件数    : {verification.total_rows} 件",
        f"チェーン検証対象     : {verification.verified_rows} 件",
        f"レガシー移行レコード : {verification.legacy_rows} 件",
    ]
    if verification.issues:
        lines.append("検出された不整合詳細 :")
        for issue in verification.issues:
            lines.append(f"  - ID={issue.row_id}: {issue.reason}")

    lines.extend(
        [
            "",
            "[2. 保持ポリシーおよびローテーション履歴]",
            f"適用プラン           : {active_policy.plan} ({active_policy.description})",
            f"保持期間             : {active_policy.audit_retention_days} 日間",
            f"RETENTION_PRUNE 履歴 : {'あり' if prune_rows else 'なし'} ({len(prune_rows)} 件)",
        ]
    )
    if active_policy.is_fallback:
        lines.append(f"設定ファイル注意     : {active_policy.fallback_reason}")
    for pr in prune_rows[-10:]:
        lines.append(f"  - ID={pr['id']} [{pr['timestamp']}] {pr['note']}")

    lines.extend(
        [
            "",
            "[3. 対象期間内の時刻異常・時刻校正履歴]",
            f"CLOCK_ANOMALY（時刻異常）件数 : {len(clock_anomalies)} 件",
        ]
    )
    for ca in clock_anomalies:
        lines.append(
            f"  - ID={ca['id']} [{ca['timestamp']}] operator={ca['operator_id']} status={ca['status']} note={ca['note']}"
        )
    lines.append(f"TIME_ADJUST（時刻校正）件数   : {len(time_adjusts)} 件")
    for ta in time_adjusts:
        lines.append(
            f"  - ID={ta['id']} [{ta['timestamp']}] operator={ta['operator_id']} status={ta['status']} note={ta['note']}"
        )

    lines.extend(
        [
            "",
            "[4. 同梱 CSV ファイル整合性情報]",
            f"CSV ファイル名       : {csv_name}",
            f"CSV SHA-256          : {csv_sha256}",
            f"CSV 文字コード       : {csv_encoding}",
            "========================================================================",
            "",
        ]
    )
    return "\n".join(lines)


def write_audit_export_files(
    *,
    usb_mount: Path,
    all_rows: list[dict[str, Any]],
    now_dt: datetime,
    operator_id: str,
    operator_name: str,
    date_from: date | None,
    date_to: date | None,
    active_policy: PlanPolicy,
    csv_encoding: str = "utf-8-sig",
) -> tuple[AuditExportResult, str]:
    """検証・期間抽出・USB:/監査ログ_出力/ への CSV＋検証レポート書き出しを実行する."""
    verification = verify_audit_rows(all_rows, checked_at=format_iso(now_dt))
    rows = filter_audit_rows_by_date(all_rows, date_from=date_from, date_to=date_to)
    prune_rows = [r for r in all_rows if r.get("action") == "RETENTION_PRUNE"]

    # ファイル名の日付レンジ決定
    today_compact = now_dt.strftime("%Y%m%d")
    first_dt = parse_iso(str(rows[0].get("timestamp", ""))) if rows else None
    if date_from is not None:
        start_compact = date_from.strftime("%Y%m%d")
    elif first_dt is not None:
        start_compact = first_dt.strftime("%Y%m%d")
    else:
        start_compact = today_compact

    last_dt = parse_iso(str(rows[-1].get("timestamp", ""))) if rows else None
    if date_to is not None:
        end_compact = date_to.strftime("%Y%m%d")
    elif last_dt is not None:
        end_compact = last_dt.strftime("%Y%m%d")
    else:
        end_compact = today_compact

    dest_dir = Path(usb_mount) / USB_AUDIT_EXPORT_DIRNAME
    dest_dir.mkdir(parents=True, exist_ok=True)

    csv_path, report_path = _unique_audit_export_pair(
        dest_dir,
        f"audit_log_{start_compact}_{end_compact}",
        f"audit_verify_report_{today_compact}",
    )

    csv_bytes = build_audit_csv_bytes(rows, csv_encoding=csv_encoding)
    atomic_write_bytes(csv_path, csv_bytes)
    csv_sha256 = compute_bytes_sha256(csv_bytes)

    report_text = build_audit_verify_report_text(
        now_dt=now_dt,
        operator_id=operator_id,
        operator_name=operator_name,
        date_from=date_from,
        date_to=date_to,
        rows=rows,
        prune_rows=prune_rows,
        verification=verification,
        active_policy=active_policy,
        csv_name=csv_path.name,
        csv_sha256=csv_sha256,
        csv_encoding=csv_encoding,
    )
    write_utf8_lf(report_path, report_text)

    export_note = (
        f"period={start_compact}_{end_compact}; count={len(rows)}; "
        f"csv={csv_path.name}; report={report_path.name}; "
        f"verify_ok={int(verification.ok)}; csv_sha256={csv_sha256}"
    )
    result = AuditExportResult(
        dest_dir=dest_dir,
        csv_path=csv_path,
        report_path=report_path,
        csv_sha256=csv_sha256,
        exported_count=len(rows),
        date_from=date_from.isoformat() if date_from else None,
        date_to=date_to.isoformat() if date_to else None,
        verification=verification,
    )
    return result, export_note
