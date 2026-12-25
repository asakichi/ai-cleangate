"""SQLite 監査ログ基盤（追記専用・SHA-256 ハッシュチェーン・保持ローテーション・提出用エクスポート）.

生データ本文は一切記録しない（audit_and_auth_spec.md §1・§4 準拠）。
"""

from __future__ import annotations

from contextlib import closing
import csv
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import hashlib
import io
import json
from pathlib import Path
import sqlite3
from typing import Any, Callable

from src.common import (
    JST,
    OperatorContext,
    compute_bytes_sha256,
    compute_file_sha256 as compute_sha256,
    compute_text_sha256,
    connect_sqlite,
    format_iso as _format_iso,
    now_jst as _now_jst,
    parse_iso as _parse_iso,
    resolve_operator,
    unique_path as _unique_output_path,
    write_utf8_lf as _write_utf8_lf,
)
from src.config import CLOCK_FUTURE_JUMP_DAYS, PLAN_POLICY_PATH, USB_AUDIT_EXPORT_DIRNAME

GENESIS_HASH = "GENESIS"
LEGACY_MARKER = "LEGACY"

DEFAULT_PLAN = "standard"
DEFAULT_RETENTION_DAYS = 1825
DIRECT_RETENTION_DAYS = 7
FUTURE_JUMP_GUARD_DAYS = CLOCK_FUTURE_JUMP_DAYS

# 時刻異常発生中であっても管理者ログイン・時刻校正・監査閲覧をデッドロックさせない制御イベント
CLOCK_GUARD_BYPASS_ACTIONS: frozenset[str] = frozenset(
    {
        "CLOCK_ANOMALY",
        "TIME_CHECK",
        "TIME_ADJUST",
        "LOGIN_OK",
        "LOGIN_FAIL",
        "LOGOUT",
        "AUTO_LOCK",
        "USER_ADD",
        "USER_DISABLE",
        "USER_PIN_RESET",
        "AUDIT_VERIFY",
        "AUDIT_EXPORT",
        "RETENTION_PRUNE",
    }
)
CLOCK_UNTRUSTED_MARKER = "clock_untrusted=1"
_META_LAST_ANOMALY_SIG_KEY = "last_clock_anomaly_signature"
_META_LAST_CLOCK_CHECK_AT_KEY = "last_clock_check_at"
_META_LAST_CLOCK_CHECK_ACTION_KEY = "last_clock_check_action"
_META_CLOCK_MONITOR_STARTED_AT_KEY = "clock_monitor_started_at"


class ClockAnomalyError(RuntimeError):
    """OS 時刻異常（巻き戻し・未来飛び・リリース下限違反）により業務処理・ログ書込をブロックした例外."""

    def __init__(
        self,
        anomaly_kind: str,
        message: str,
        *,
        now_iso: str = "",
        reference_iso: str = "",
    ) -> None:
        super().__init__(message)
        self.anomaly_kind = anomaly_kind
        self.message = message
        self.now_iso = now_iso
        self.reference_iso = reference_iso


@dataclass(frozen=True)
class ClockReferenceState:
    """audit_logs から算出した時刻防衛用の信頼基準状態."""

    trusted_latest_ts: datetime | None
    latest_anchor_id: int | None
    latest_check_or_adjust_ts: datetime | None
    latest_check_or_adjust_action: str
    oldest_trusted_ts: datetime | None
    last_anomaly_signature: str = ""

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

_PLAN_DESCRIPTIONS: dict[str, str] = {
    "standard": "標準プラン（5年間保持）",
    "direct": "直販プラン（7日間ローテーション）",
}


@dataclass(frozen=True)
class PlanPolicy:
    """config/plan_policy.json から読み込む監査ログ保持ポリシー（UI 変更不可）."""

    plan: str
    audit_retention_days: int
    description: str
    source_path: Path | None = None
    fallback_reason: str = ""

    @property
    def is_fallback(self) -> bool:
        return bool(self.fallback_reason)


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
class RetentionPruneResult:
    """保持期間ローテーションの実行結果."""

    pruned_count: int
    pruned_until_id: int | None
    checkpoint_id: int | None
    skipped_reason: str = ""
    cutoff_timestamp: str = ""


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


def load_plan_policy(policy_path: Path = PLAN_POLICY_PATH) -> PlanPolicy:
    """config/plan_policy.json を読み込む。欠損・破損時は安全側（標準 1825 日）へフォールバックする."""
    path = Path(policy_path)
    if not path.is_file():
        return PlanPolicy(
            plan=DEFAULT_PLAN,
            audit_retention_days=DEFAULT_RETENTION_DAYS,
            description=_PLAN_DESCRIPTIONS[DEFAULT_PLAN],
            source_path=path,
            fallback_reason="保持ポリシー設定ファイルが見つからないため既定値（5年間保持）を適用しています。",
        )

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("JSON ルートがオブジェクトではありません。")
        plan = str(raw.get("plan", "")).strip() or DEFAULT_PLAN
        days_val = raw.get("audit_retention_days")
        if isinstance(days_val, bool) or not isinstance(days_val, int) or days_val < 1:
            raise ValueError("audit_retention_days は 1 以上の整数である必要があります。")
        desc = str(raw.get("description", "")).strip() or _PLAN_DESCRIPTIONS.get(
            plan, f"{plan}（{days_val}日間保持）"
        )
        return PlanPolicy(
            plan=plan,
            audit_retention_days=days_val,
            description=desc,
            source_path=path,
        )
    except (OSError, ValueError, TypeError) as exc:
        return PlanPolicy(
            plan=DEFAULT_PLAN,
            audit_retention_days=DEFAULT_RETENTION_DAYS,
            description=_PLAN_DESCRIPTIONS[DEFAULT_PLAN],
            source_path=path,
            fallback_reason=f"保持ポリシー設定の読み込みに失敗したため既定値（5年間保持）を適用しています（{exc}）。",
        )


def resolve_export_date_range(
    preset: str,
    *,
    today: date | None = None,
    custom_from: date | None = None,
    custom_to: date | None = None,
) -> tuple[date | None, date | None]:
    """UI・テスト共通の監査ログ出力期間プリセットを (開始日, 終了日) へ解決する."""
    ref = today or _now_jst().date()
    if preset == "all":
        return None, None
    if preset == "this_month":
        return ref.replace(day=1), ref
    if preset == "last_month":
        first_this_month = ref.replace(day=1)
        last_prev = first_this_month - timedelta(days=1)
        return last_prev.replace(day=1), last_prev
    if preset == "this_fiscal_year":
        fy_year = ref.year if ref.month >= 4 else ref.year - 1
        return date(fy_year, 4, 1), ref
    if preset == "custom":
        if custom_from is not None and custom_to is not None and custom_from > custom_to:
            raise ValueError("開始日は終了日以前の日付を指定してください。")
        return custom_from, custom_to
    raise ValueError(f"未対応の期間プリセットです: {preset}")


def _parse_prune_checkpoint(note: str) -> dict[str, Any] | None:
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


def _is_valid_time_anchor_row(row: dict[str, Any]) -> bool:
    action = str(row.get("action", ""))
    status = str(row.get("status", ""))
    return action in {"TIME_ADJUST", "TIME_CHECK"} and status in {"PASS", "INFO"}


def _is_untrusted_clock_row(row: dict[str, Any]) -> bool:
    action = str(row.get("action", ""))
    if action == "CLOCK_ANOMALY":
        return True
    if action in {"TIME_ADJUST", "TIME_CHECK"} and str(row.get("status", "")) not in {"PASS", "INFO"}:
        return True
    note = str(row.get("note", ""))
    return CLOCK_UNTRUSTED_MARKER in note


def _compute_clock_reference_from_rows(
    rows: list[dict[str, Any]],
    *,
    last_anomaly_signature: str = "",
) -> ClockReferenceState:
    """audit_logs 全行（id 昇順）から信頼基準時刻 T_last と最終点検・校正情報を算出する.

    - CLOCK_ANOMALY 行・異常中に記録されたバイパス行（clock_untrusted=1）・失敗した TIME_ADJUST 行を除外
    - 最新の成功 TIME_ADJUST / TIME_CHECK をアンカーとし、それ以降の信頼行から T_last を算出
    """
    anchor_id: int | None = None
    anchor_ts: datetime | None = None
    anchor_action = ""
    oldest_trusted: datetime | None = None

    for row in rows:
        if _is_untrusted_clock_row(row):
            continue
        dt = _parse_iso(str(row.get("timestamp", "")))
        if dt is None:
            continue
        if oldest_trusted is None or dt < oldest_trusted:
            oldest_trusted = dt
        if _is_valid_time_anchor_row(row):
            anchor_id = int(row["id"])
            anchor_ts = dt
            anchor_action = str(row["action"])

    trusted_latest: datetime | None = None
    for row in rows:
        if _is_untrusted_clock_row(row):
            continue
        rid = int(row["id"])
        if anchor_id is not None and rid < anchor_id:
            continue
        dt = _parse_iso(str(row.get("timestamp", "")))
        if dt is None:
            continue
        if trusted_latest is None or dt > trusted_latest:
            trusted_latest = dt

    return ClockReferenceState(
        trusted_latest_ts=trusted_latest,
        latest_anchor_id=anchor_id,
        latest_check_or_adjust_ts=anchor_ts,
        latest_check_or_adjust_action=anchor_action,
        oldest_trusted_ts=oldest_trusted,
        last_anomaly_signature=last_anomaly_signature,
    )


def detect_clock_anomaly(
    now_dt: datetime,
    trusted_latest: datetime | None,
    *,
    release_floor_ts: datetime | None = None,
    release_floor_label: str = "",
) -> tuple[str, str, str, str] | None:
    """現在時刻の異常を判定し、異常時は (kind, message, reference_iso, signature) を返す."""
    now_iso = _format_iso(now_dt)
    if trusted_latest is not None:
        ref_iso = _format_iso(trusted_latest)
        if now_dt < trusted_latest:
            delta_sec = int((trusted_latest - now_dt).total_seconds())
            msg = (
                f"端末の時刻が過去の監査記録（{ref_iso}）より巻き戻っています"
                f"（現在時刻: {now_iso} / 約 {delta_sec} 秒逆行）。"
                "ボタン電池切れや時刻ズレの可能性があるため、匿名化・保存処理を一時停止しています。"
            )
            return ("rollback", msg, ref_iso, f"rollback:{ref_iso}")

        if (now_dt - trusted_latest) > timedelta(days=FUTURE_JUMP_GUARD_DAYS):
            delta_days = int((now_dt - trusted_latest).total_seconds() // 86400)
            msg = (
                f"前回の記録（{ref_iso}）から {delta_days} 日以上経過しています"
                f"（現在時刻: {now_iso}）。"
                "時刻の異常な進み、または長期休業明けの確認が必要なため、匿名化・保存処理を一時停止しています。"
            )
            return ("future_jump", msg, ref_iso, f"future_jump:{ref_iso}")

    if release_floor_ts is not None and now_dt < release_floor_ts:
        floor_iso = _format_iso(release_floor_ts)
        src_desc = f"（{release_floor_label}）" if release_floor_label else ""
        msg = (
            f"端末の時刻（{now_iso}）が配布パッケージの作成日時{src_desc}（{floor_iso}）より過去になっています。"
            "ボタン電池切れ等の可能性があるため、匿名化・保存処理を一時停止しています。"
        )
        return ("release_floor", msg, floor_iso, f"release_floor:{floor_iso}")

    return None


# 後方互換エイリアス
_detect_clock_anomaly = detect_clock_anomaly


class AuditLogger:
    """匿名化・承認・認証・辞書操作の追記専用監査ログを管理する（DATA/db/audit.db）."""

    def __init__(
        self,
        db_path: Path,
        *,
        legacy_db_path: Path | None = None,
        policy_path: Path = PLAN_POLICY_PATH,
        enforce_clock_guard: bool = False,
        release_floor_provider: Callable[[], tuple[datetime | None, str]] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.legacy_db_path = Path(legacy_db_path) if legacy_db_path is not None else None
        self.policy_path = Path(policy_path)
        self.enforce_clock_guard = bool(enforce_clock_guard)
        self.release_floor_provider = release_floor_provider
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self, *, manual_tx: bool = False) -> sqlite3.Connection:
        return connect_sqlite(self.db_path, timeout=5.0, manual_tx=manual_tx)

    @staticmethod
    def _create_audit_logs_table_sql(table_name: str = "audit_logs") -> str:
        return f"""
            CREATE TABLE IF NOT EXISTS {table_name} (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                operator_id TEXT NOT NULL DEFAULT 'SYSTEM',
                operator_name TEXT NOT NULL DEFAULT 'システム',
                operator_role TEXT NOT NULL DEFAULT 'system',
                action TEXT NOT NULL,
                status TEXT NOT NULL,
                filename TEXT NOT NULL DEFAULT '',
                input_sha256 TEXT NOT NULL DEFAULT '',
                output_sha256 TEXT NOT NULL DEFAULT '',
                dictionary_sha256 TEXT NOT NULL DEFAULT '',
                entity_counts_json TEXT NOT NULL DEFAULT '{{}}',
                recheck_warnings_count INTEGER NOT NULL DEFAULT 0,
                manual_edited INTEGER NOT NULL DEFAULT 0,
                processing_ms INTEGER NOT NULL DEFAULT 0,
                note TEXT NOT NULL DEFAULT '',
                prev_hash TEXT NOT NULL,
                entry_hash TEXT NOT NULL
            )
        """

    def _init_db(self) -> None:
        with closing(self._connect(manual_tx=True)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS audit_meta (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    )
                    """
                )
                table_exists = (
                    conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'audit_logs'"
                    ).fetchone()
                    is not None
                )
                if not table_exists:
                    conn.execute(self._create_audit_logs_table_sql("audit_logs"))
                else:
                    cols = {
                        str(row["name"])
                        for row in conn.execute("PRAGMA table_info(audit_logs)").fetchall()
                    }
                    required_cols = {
                        "input_sha256",
                        "output_sha256",
                        "dictionary_sha256",
                        "manual_edited",
                        "prev_hash",
                        "entry_hash",
                    }
                    if not required_cols.issubset(cols):
                        self._migrate_inplace_schema(conn, cols)

                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_audit_logs_ts ON audit_logs(timestamp)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_audit_logs_action ON audit_logs(action)"
                )

                if self.legacy_db_path is not None:
                    self._maybe_migrate_legacy_db(conn, self.legacy_db_path)

                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    def _migrate_inplace_schema(self, conn: sqlite3.Connection, existing_cols: set[str]) -> None:
        """Step A 以前の旧スキーマ audit_logs を非破壊で新スキーマ（LEGACY 引き継ぎ）へ移行する."""
        conn.execute("ALTER TABLE audit_logs RENAME TO audit_logs_legacy_tmp")
        conn.execute(self._create_audit_logs_table_sql("audit_logs"))

        op_id_expr = "COALESCE(operator_id, 'SYSTEM')" if "operator_id" in existing_cols else "'SYSTEM'"
        op_name_expr = (
            "COALESCE(operator_name, 'システム')" if "operator_name" in existing_cols else "'システム'"
        )
        op_role_expr = (
            "COALESCE(operator_role, 'system')" if "operator_role" in existing_cols else "'system'"
        )
        if "input_sha256" in existing_cols:
            in_hash_expr = "COALESCE(input_sha256, '')"
        elif "file_sha256" in existing_cols:
            in_hash_expr = "COALESCE(file_sha256, '')"
        else:
            in_hash_expr = "''"

        out_hash_expr = "COALESCE(output_sha256, '')" if "output_sha256" in existing_cols else "''"
        dict_hash_expr = (
            "COALESCE(dictionary_sha256, '')" if "dictionary_sha256" in existing_cols else "''"
        )
        manual_expr = "COALESCE(manual_edited, 0)" if "manual_edited" in existing_cols else "0"
        counts_expr = (
            "COALESCE(entity_counts_json, '{}')" if "entity_counts_json" in existing_cols else "'{}'"
        )
        warn_expr = (
            "COALESCE(recheck_warnings_count, 0)"
            if "recheck_warnings_count" in existing_cols
            else "0"
        )
        proc_expr = "COALESCE(processing_ms, 0)" if "processing_ms" in existing_cols else "0"
        note_expr = "COALESCE(note, '')" if "note" in existing_cols else "''"
        fname_expr = "COALESCE(filename, '')" if "filename" in existing_cols else "''"

        conn.execute(
            f"""
            INSERT INTO audit_logs (
                id, timestamp, operator_id, operator_name, operator_role,
                action, status, filename, input_sha256, output_sha256,
                dictionary_sha256, entity_counts_json, recheck_warnings_count,
                manual_edited, processing_ms, note, prev_hash, entry_hash
            )
            SELECT
                id, timestamp, {op_id_expr}, {op_name_expr}, {op_role_expr},
                action, status, {fname_expr}, {in_hash_expr}, {out_hash_expr},
                {dict_hash_expr}, {counts_expr}, {warn_expr},
                {manual_expr}, {proc_expr}, {note_expr}, ?, ?
            FROM audit_logs_legacy_tmp
            ORDER BY id ASC
            """,
            (LEGACY_MARKER, LEGACY_MARKER),
        )
        conn.execute("DROP TABLE audit_logs_legacy_tmp")
        conn.execute(
            "INSERT OR REPLACE INTO audit_meta (key, value) VALUES ('schema_migrated_at', ?)",
            (_format_iso(_now_jst()),),
        )

    def _maybe_migrate_legacy_db(self, conn: sqlite3.Connection, legacy_path: Path) -> None:
        """旧 DATA/02_Processing/audit_log.db が存在し未移行の場合、先頭 LEGACY ブロックとしてコピー移行する."""
        try:
            if legacy_path.resolve() == self.db_path.resolve():
                return
        except OSError:
            if legacy_path == self.db_path:
                return

        if not legacy_path.is_file():
            return

        already = conn.execute(
            "SELECT value FROM audit_meta WHERE key = 'legacy_db_migrated'"
        ).fetchone()
        if already is not None:
            return

        existing_rows = [
            dict(r) for r in conn.execute("SELECT * FROM audit_logs ORDER BY id ASC").fetchall()
        ]
        # すでにハッシュチェーン行が存在する場合は先頭挿入による ID・チェーン不整合を避けるためスキップ
        has_chained_rows = any(
            str(r["prev_hash"]) != LEGACY_MARKER or str(r["entry_hash"]) != LEGACY_MARKER
            for r in existing_rows
        )
        if has_chained_rows:
            conn.execute(
                "INSERT OR REPLACE INTO audit_meta (key, value) VALUES ('legacy_db_migrated', ?)",
                (f"skipped_chained_non_empty:{_format_iso(_now_jst())}",),
            )
            return

        with closing(sqlite3.connect(str(legacy_path), timeout=5.0)) as legacy_conn:
            legacy_conn.row_factory = sqlite3.Row
            has_table = (
                legacy_conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'audit_logs'"
                ).fetchone()
                is not None
            )
            if not has_table:
                conn.execute(
                    "INSERT OR REPLACE INTO audit_meta (key, value) VALUES ('legacy_db_migrated', ?)",
                    (f"empty_source:{_format_iso(_now_jst())}",),
                )
                return

            legacy_cols = {
                str(r["name"]) for r in legacy_conn.execute("PRAGMA table_info(audit_logs)").fetchall()
            }
            legacy_rows = legacy_conn.execute("SELECT * FROM audit_logs ORDER BY id ASC").fetchall()

        # 既存行がすべて LEGACY（MVP -> Step A -> Step B 連続移行直後）の場合は旧 DB 行を先頭へ統合する
        if existing_rows and legacy_rows:
            conn.execute("DELETE FROM audit_logs")

        def _insert_legacy_dict(row_dict: dict[str, Any], *, from_legacy_db: bool) -> None:
            if from_legacy_db:
                raw_in = (
                    row_dict.get("input_sha256")
                    if "input_sha256" in legacy_cols
                    else row_dict.get("file_sha256")
                )
            else:
                raw_in = row_dict.get("input_sha256")
            conn.execute(
                """
                INSERT INTO audit_logs (
                    timestamp, operator_id, operator_name, operator_role,
                    action, status, filename, input_sha256, output_sha256,
                    dictionary_sha256, entity_counts_json, recheck_warnings_count,
                    manual_edited, processing_ms, note, prev_hash, entry_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(row_dict.get("timestamp") or ""),
                    str(row_dict.get("operator_id") or "SYSTEM"),
                    str(row_dict.get("operator_name") or "システム"),
                    str(row_dict.get("operator_role") or "system"),
                    str(row_dict.get("action") or "LEGACY"),
                    str(row_dict.get("status") or "INFO"),
                    str(row_dict.get("filename") or ""),
                    str(raw_in or ""),
                    str(row_dict.get("output_sha256") or ""),
                    str(row_dict.get("dictionary_sha256") or ""),
                    str(row_dict.get("entity_counts_json") or "{}"),
                    int(row_dict.get("recheck_warnings_count") or 0),
                    int(row_dict.get("manual_edited") or 0),
                    int(row_dict.get("processing_ms") or 0),
                    str(row_dict.get("note") or ""),
                    LEGACY_MARKER,
                    LEGACY_MARKER,
                ),
            )

        migrated = 0
        for row in legacy_rows:
            _insert_legacy_dict(dict(row), from_legacy_db=True)
            migrated += 1

        if existing_rows and legacy_rows:
            for ex_row in existing_rows:
                _insert_legacy_dict(ex_row, from_legacy_db=False)

        conn.execute(
            "INSERT OR REPLACE INTO audit_meta (key, value) VALUES ('legacy_db_migrated', ?)",
            (_format_iso(_now_jst()),),
        )
        conn.execute(
            "INSERT OR REPLACE INTO audit_meta (key, value) VALUES ('legacy_db_migrated_count', ?)",
            (str(migrated),),
        )

    def get_plan_policy(self) -> PlanPolicy:
        """現在の監査ログ保持ポリシー設定を読み込む."""
        return load_plan_policy(self.policy_path)

    _TRUSTED_CLOCK_WHERE_SQL = (
        "action != 'CLOCK_ANOMALY' "
        "AND NOT (action IN ('TIME_ADJUST', 'TIME_CHECK') AND status NOT IN ('PASS', 'INFO')) "
        "AND instr(note, ?) = 0 "
        "AND timestamp != ''"
    )

    def _read_clock_reference_in_tx(self, conn: sqlite3.Connection) -> ClockReferenceState:
        """SQLite 集約クエリで時刻防衛用の信頼基準状態を取得する（全行ロード回避・破損値時は安全フォールバック）."""
        meta_rows = conn.execute(
            "SELECT key, value FROM audit_meta WHERE key IN (?, ?, ?, ?)",
            (
                _META_LAST_ANOMALY_SIG_KEY,
                _META_LAST_CLOCK_CHECK_AT_KEY,
                _META_LAST_CLOCK_CHECK_ACTION_KEY,
                _META_CLOCK_MONITOR_STARTED_AT_KEY,
            ),
        ).fetchall()
        meta = {str(r["key"]): str(r["value"]) for r in meta_rows}
        last_sig = meta.get(_META_LAST_ANOMALY_SIG_KEY, "")

        # 1. 最新の有効アンカー（TIME_ADJUST / TIME_CHECK の成功行）を降順で探索
        anchor_row = conn.execute(
            """
            SELECT id, timestamp, action
            FROM audit_logs
            WHERE action IN ('TIME_ADJUST', 'TIME_CHECK')
              AND status IN ('PASS', 'INFO')
              AND instr(note, ?) = 0
              AND timestamp != ''
            ORDER BY id DESC
            LIMIT 1
            """,
            (CLOCK_UNTRUSTED_MARKER,),
        ).fetchone()

        need_fallback = False
        anchor_id: int | None = None
        anchor_ts: datetime | None = None
        anchor_action = ""
        if anchor_row is not None:
            parsed_anchor = _parse_iso(str(anchor_row["timestamp"]))
            if parsed_anchor is None:
                need_fallback = True
            else:
                anchor_id = int(anchor_row["id"])
                anchor_ts = parsed_anchor
                anchor_action = str(anchor_row["action"])

        # 2. アンカー以降の最大信頼時刻と全体の最古信頼時刻を SQL で 1 行集約取得
        trusted_latest: datetime | None = None
        oldest_trusted: datetime | None = None
        if not need_fallback:
            if anchor_id is not None:
                max_row = conn.execute(
                    f"SELECT MAX(timestamp) AS ts FROM audit_logs WHERE id >= ? AND {self._TRUSTED_CLOCK_WHERE_SQL}",
                    (anchor_id, CLOCK_UNTRUSTED_MARKER),
                ).fetchone()
            else:
                max_row = conn.execute(
                    f"SELECT MAX(timestamp) AS ts FROM audit_logs WHERE {self._TRUSTED_CLOCK_WHERE_SQL}",
                    (CLOCK_UNTRUSTED_MARKER,),
                ).fetchone()

            if max_row is not None and max_row["ts"] is not None:
                trusted_latest = _parse_iso(str(max_row["ts"]))
                if trusted_latest is None:
                    need_fallback = True

        if not need_fallback:
            min_row = conn.execute(
                f"SELECT MIN(timestamp) AS ts FROM audit_logs WHERE {self._TRUSTED_CLOCK_WHERE_SQL}",
                (CLOCK_UNTRUSTED_MARKER,),
            ).fetchone()
            if min_row is not None and min_row["ts"] is not None:
                oldest_trusted = _parse_iso(str(min_row["ts"]))
                if oldest_trusted is None:
                    need_fallback = True

        if need_fallback:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, timestamp, action, status, note FROM audit_logs ORDER BY id ASC"
                ).fetchall()
            ]
            ref = _compute_clock_reference_from_rows(rows, last_anomaly_signature=last_sig)
        else:
            ref = ClockReferenceState(
                trusted_latest_ts=trusted_latest,
                latest_anchor_id=anchor_id,
                latest_check_or_adjust_ts=anchor_ts,
                latest_check_or_adjust_action=anchor_action,
                oldest_trusted_ts=oldest_trusted,
                last_anomaly_signature=last_sig,
            )

        # 7 日ローテーション（直販プラン）で TIME_CHECK/TIME_ADJUST や最古行が削除されても
        # 30 日点検リマインド基準を維持できるよう audit_meta 永続値と統合する
        meta_check_ts = _parse_iso(meta.get(_META_LAST_CLOCK_CHECK_AT_KEY))
        meta_check_action = meta.get(_META_LAST_CLOCK_CHECK_ACTION_KEY, "")
        latest_check_ts = ref.latest_check_or_adjust_ts
        latest_check_action = ref.latest_check_or_adjust_action
        if meta_check_ts is not None and (latest_check_ts is None or meta_check_ts > latest_check_ts):
            latest_check_ts = meta_check_ts
            latest_check_action = meta_check_action or "TIME_CHECK"

        meta_started_ts = _parse_iso(meta.get(_META_CLOCK_MONITOR_STARTED_AT_KEY))
        oldest_merged = ref.oldest_trusted_ts
        if meta_started_ts is not None and (oldest_merged is None or meta_started_ts < oldest_merged):
            oldest_merged = meta_started_ts

        return ClockReferenceState(
            trusted_latest_ts=ref.trusted_latest_ts,
            latest_anchor_id=ref.latest_anchor_id,
            latest_check_or_adjust_ts=latest_check_ts,
            latest_check_or_adjust_action=latest_check_action,
            oldest_trusted_ts=oldest_merged,
            last_anomaly_signature=last_sig,
        )

    def get_clock_reference_state(self) -> ClockReferenceState:
        """audit_logs から時刻防衛用の信頼基準時刻・最終点検時刻・直近異常署名を取得する."""
        with closing(self._connect()) as conn:
            return self._read_clock_reference_in_tx(conn)

    def _resolve_release_floor(self) -> tuple[datetime | None, str]:
        if self.release_floor_provider is None:
            return None, ""
        try:
            floor_ts, label = self.release_floor_provider()
            if floor_ts is not None:
                return _now_jst(floor_ts), str(label or "")
        except Exception:
            return None, ""
        return None, ""

    def _record_anomaly_in_tx(
        self,
        conn: sqlite3.Connection,
        *,
        ts_iso: str,
        anomaly_kind: str,
        reference_iso: str,
        signature: str,
        last_signature: str,
        operator_id: str,
        operator_name: str,
        operator_role: str,
        detail: str = "",
    ) -> int | None:
        if signature == last_signature:
            return None
        note_parts = [
            f"kind={anomaly_kind}",
            f"now={ts_iso}",
            f"reference={reference_iso}",
        ]
        if detail:
            note_parts.append(detail)
        row_id = self._append_row_in_tx(
            conn,
            timestamp=ts_iso,
            operator_id=operator_id,
            operator_name=operator_name,
            operator_role=operator_role,
            action="CLOCK_ANOMALY",
            status="BLOCKED",
            filename="",
            input_sha256="",
            output_sha256="",
            dictionary_sha256="",
            entity_counts_json="{}",
            recheck_warnings_count=0,
            manual_edited=0,
            processing_ms=0,
            note="; ".join(note_parts),
        )
        conn.execute(
            "INSERT OR REPLACE INTO audit_meta (key, value) VALUES (?, ?)",
            (_META_LAST_ANOMALY_SIG_KEY, signature),
        )
        return row_id

    def record_clock_anomaly_if_new(
        self,
        *,
        anomaly_kind: str,
        reference_iso: str,
        signature: str,
        now: datetime | None = None,
        operator_id: str = "SYSTEM",
        operator_name: str = "システム",
        operator_role: str = "system",
        detail: str = "",
    ) -> int | None:
        """同一異常エピソードにつき 1 回だけ CLOCK_ANOMALY を監査ログへ記録する."""
        ts_iso = _format_iso(_now_jst(now))
        op_id = (operator_id or "SYSTEM").strip() or "SYSTEM"
        op_name = (operator_name or ("システム" if op_id == "SYSTEM" else op_id)).strip()
        op_role = (operator_role or "system").strip() or "system"
        with closing(self._connect(manual_tx=True)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                meta_row = conn.execute(
                    "SELECT value FROM audit_meta WHERE key = ?",
                    (_META_LAST_ANOMALY_SIG_KEY,),
                ).fetchone()
                last_sig = str(meta_row["value"]) if meta_row is not None else ""
                row_id = self._record_anomaly_in_tx(
                    conn,
                    ts_iso=ts_iso,
                    anomaly_kind=anomaly_kind,
                    reference_iso=reference_iso,
                    signature=signature,
                    last_signature=last_sig,
                    operator_id=op_id,
                    operator_name=op_name,
                    operator_role=op_role,
                    detail=detail,
                )
                conn.execute("COMMIT")
                return row_id
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    def assert_clock_safe(
        self,
        *,
        now: datetime | None = None,
        operator: OperatorContext | None = None,
        operator_id: str = "SYSTEM",
        operator_name: str = "システム",
        operator_role: str = "system",
        force: bool = False,
    ) -> None:
        """時刻異常時は CLOCK_ANOMALY を記録した上で ClockAnomalyError を送出する."""
        if not force and not self.enforce_clock_guard:
            return
        now_dt = _now_jst(now)
        ts_iso = _format_iso(now_dt)
        floor_ts, floor_label = self._resolve_release_floor()
        op = resolve_operator(
            operator,
            operator_id=operator_id,
            operator_name=operator_name,
            operator_role=operator_role,
        )

        with closing(self._connect(manual_tx=True)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                ref_state = self._read_clock_reference_in_tx(conn)
                anomaly = detect_clock_anomaly(
                    now_dt,
                    ref_state.trusted_latest_ts,
                    release_floor_ts=floor_ts,
                    release_floor_label=floor_label,
                )
                if anomaly is None:
                    conn.execute("COMMIT")
                    return
                kind, msg, ref_iso, sig = anomaly
                self._record_anomaly_in_tx(
                    conn,
                    ts_iso=ts_iso,
                    anomaly_kind=kind,
                    reference_iso=ref_iso,
                    signature=sig,
                    last_signature=ref_state.last_anomaly_signature,
                    operator_id=op.operator_id,
                    operator_name=op.operator_name,
                    operator_role=op.operator_role,
                    detail="trigger=pre_operation",
                )
                conn.execute("COMMIT")
                raise ClockAnomalyError(kind, msg, now_iso=ts_iso, reference_iso=ref_iso)
            except ClockAnomalyError:
                raise
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    def _append_row_in_tx(
        self,
        conn: sqlite3.Connection,
        *,
        timestamp: str,
        operator_id: str,
        operator_name: str,
        operator_role: str,
        action: str,
        status: str,
        filename: str,
        input_sha256: str,
        output_sha256: str,
        dictionary_sha256: str,
        entity_counts_json: str,
        recheck_warnings_count: int,
        manual_edited: int,
        processing_ms: int,
        note: str,
    ) -> int:
        last_row = conn.execute(
            "SELECT entry_hash FROM audit_logs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if last_row is None or str(last_row["entry_hash"]) == LEGACY_MARKER:
            prev_hash = GENESIS_HASH
        else:
            prev_hash = str(last_row["entry_hash"])

        fields = {
            "timestamp": timestamp,
            "operator_id": operator_id,
            "operator_name": operator_name,
            "operator_role": operator_role,
            "action": action,
            "status": status,
            "filename": filename,
            "input_sha256": input_sha256,
            "output_sha256": output_sha256,
            "dictionary_sha256": dictionary_sha256,
            "entity_counts_json": entity_counts_json,
            "recheck_warnings_count": recheck_warnings_count,
            "manual_edited": manual_edited,
            "processing_ms": processing_ms,
            "note": note,
        }
        entry_hash = compute_entry_hash(prev_hash, fields)

        cur = conn.execute(
            """
            INSERT INTO audit_logs (
                timestamp, operator_id, operator_name, operator_role,
                action, status, filename, input_sha256, output_sha256,
                dictionary_sha256, entity_counts_json, recheck_warnings_count,
                manual_edited, processing_ms, note, prev_hash, entry_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                timestamp,
                operator_id,
                operator_name,
                operator_role,
                action,
                status,
                filename,
                input_sha256,
                output_sha256,
                dictionary_sha256,
                entity_counts_json,
                recheck_warnings_count,
                manual_edited,
                processing_ms,
                note,
                prev_hash,
                entry_hash,
            ),
        )
        return int(cur.lastrowid)

    def log_event(
        self,
        *,
        action: str,
        status: str,
        filename: str = "",
        input_sha256: str = "",
        file_sha256: str = "",
        output_sha256: str = "",
        dictionary_sha256: str = "",
        entity_counts: dict[str, int] | None = None,
        recheck_warnings_count: int = 0,
        manual_edited: bool | int = False,
        processing_ms: int = 0,
        note: str = "",
        operator: OperatorContext | None = None,
        operator_id: str = "SYSTEM",
        operator_name: str = "システム",
        operator_role: str = "system",
        timestamp: datetime | str | None = None,
        enforce_clock_guard: bool | None = None,
    ) -> int:
        """ハッシュチェーン付き監査レコードを原子的に追記し、新規レコード ID を返す."""
        if isinstance(timestamp, datetime):
            ts_dt = _now_jst(timestamp)
            ts_iso = _format_iso(ts_dt)
        elif isinstance(timestamp, str) and timestamp.strip():
            ts_iso = timestamp.strip()
            ts_dt = _parse_iso(ts_iso) or _now_jst()
        else:
            ts_dt = _now_jst()
            ts_iso = _format_iso(ts_dt)

        counts_json = json.dumps(entity_counts or {}, ensure_ascii=False, sort_keys=True)
        op = resolve_operator(
            operator,
            operator_id=operator_id,
            operator_name=operator_name,
            operator_role=operator_role,
        )
        op_id = op.operator_id
        op_name = op.operator_name
        op_role = op.operator_role
        resolved_input_sha = (input_sha256 or file_sha256 or "").strip()
        manual_flag = 1 if bool(manual_edited) else 0
        clean_action = str(action).strip()
        clean_status = str(status).strip()
        clean_note = str(note or "")

        should_guard = self.enforce_clock_guard if enforce_clock_guard is None else bool(enforce_clock_guard)
        floor_ts, floor_label = self._resolve_release_floor() if should_guard else (None, "")

        with closing(self._connect(manual_tx=True)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if should_guard:
                    ref_state = self._read_clock_reference_in_tx(conn)
                    anomaly = detect_clock_anomaly(
                        ts_dt,
                        ref_state.trusted_latest_ts,
                        release_floor_ts=floor_ts,
                        release_floor_label=floor_label,
                    )
                    if anomaly is not None:
                        kind, msg, ref_iso, sig = anomaly
                        if clean_action not in CLOCK_GUARD_BYPASS_ACTIONS:
                            self._record_anomaly_in_tx(
                                conn,
                                ts_iso=ts_iso,
                                anomaly_kind=kind,
                                reference_iso=ref_iso,
                                signature=sig,
                                last_signature=ref_state.last_anomaly_signature,
                                operator_id=op_id,
                                operator_name=op_name,
                                operator_role=op_role,
                                detail=f"blocked_action={clean_action}",
                            )
                            conn.execute("COMMIT")
                            raise ClockAnomalyError(kind, msg, now_iso=ts_iso, reference_iso=ref_iso)
                        if (
                            clean_action not in {"CLOCK_ANOMALY", "TIME_CHECK", "TIME_ADJUST"}
                            and CLOCK_UNTRUSTED_MARKER not in clean_note
                        ):
                            clean_note = (
                                f"{clean_note}; {CLOCK_UNTRUSTED_MARKER}"
                                if clean_note
                                else CLOCK_UNTRUSTED_MARKER
                            )
                    elif (
                        ref_state.last_anomaly_signature
                        and clean_action in CLOCK_GUARD_BYPASS_ACTIONS
                        and clean_action not in {"CLOCK_ANOMALY", "TIME_CHECK", "TIME_ADJUST"}
                        and CLOCK_UNTRUSTED_MARKER not in clean_note
                    ):
                        clean_note = (
                            f"{clean_note}; {CLOCK_UNTRUSTED_MARKER}"
                            if clean_note
                            else CLOCK_UNTRUSTED_MARKER
                        )

                row_id = self._append_row_in_tx(
                    conn,
                    timestamp=ts_iso,
                    operator_id=op_id,
                    operator_name=op_name,
                    operator_role=op_role,
                    action=clean_action,
                    status=clean_status,
                    filename=str(filename or ""),
                    input_sha256=resolved_input_sha,
                    output_sha256=str(output_sha256 or "").strip(),
                    dictionary_sha256=str(dictionary_sha256 or "").strip(),
                    entity_counts_json=counts_json,
                    recheck_warnings_count=int(recheck_warnings_count),
                    manual_edited=manual_flag,
                    processing_ms=int(processing_ms),
                    note=clean_note,
                )
                if clean_action in {"TIME_CHECK", "TIME_ADJUST"} and clean_status in {"PASS", "INFO"}:
                    conn.execute(
                        "DELETE FROM audit_meta WHERE key = ?",
                        (_META_LAST_ANOMALY_SIG_KEY,),
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO audit_meta (key, value) VALUES (?, ?)",
                        (_META_LAST_CLOCK_CHECK_AT_KEY, ts_iso),
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO audit_meta (key, value) VALUES (?, ?)",
                        (_META_LAST_CLOCK_CHECK_ACTION_KEY, clean_action),
                    )

                is_trusted_row = (
                    clean_action != "CLOCK_ANOMALY"
                    and CLOCK_UNTRUSTED_MARKER not in clean_note
                    and not (
                        clean_action in {"TIME_CHECK", "TIME_ADJUST"}
                        and clean_status not in {"PASS", "INFO"}
                    )
                )
                if is_trusted_row:
                    conn.execute(
                        "INSERT OR IGNORE INTO audit_meta (key, value) VALUES (?, ?)",
                        (_META_CLOCK_MONITOR_STARTED_AT_KEY, ts_iso),
                    )
                conn.execute("COMMIT")
                return row_id
            except ClockAnomalyError:
                raise
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    def fetch_recent(
        self,
        limit: int = 100,
        *,
        action: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if action:
            clauses.append("action = ?")
            params.append(action)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT * FROM audit_logs {where_sql} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def fetch_by_date_range(
        self,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[dict[str, Any]]:
        """指定期間（JST 日付基準・両端含む）の監査レコードを id 昇順で取得する."""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM audit_logs ORDER BY id ASC").fetchall()

        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            if date_from is None and date_to is None:
                result.append(item)
                continue
            dt = _parse_iso(str(item.get("timestamp", "")))
            if dt is None:
                continue
            d = dt.date()
            if date_from is not None and d < date_from:
                continue
            if date_to is not None and d > date_to:
                continue
            result.append(item)
        return result

    def _verify_rows(
        self,
        rows: list[dict[str, Any]],
        *,
        checked_at: str,
    ) -> AuditVerificationResult:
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
                cp = _parse_prune_checkpoint(str(row["note"]))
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
                # 最新の有効な RETENTION_PRUNE チェックポイントと照合
                _, latest_cp, _ = valid_prune_checkpoints[-1]
                cp_tail = str(latest_cp.get("pruned_tail_hash", ""))
                try:
                    cp_until_id = int(latest_cp.get("pruned_until_id", -1))
                except (TypeError, ValueError):
                    cp_until_id = -1
                if cp_tail == first_prev and cp_until_id < first_id:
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

    def verify_chain(
        self,
        *,
        record_audit: bool = False,
        operator_id: str = "SYSTEM",
        operator_name: str = "システム",
        operator_role: str = "system",
        now: datetime | None = None,
    ) -> AuditVerificationResult:
        """全レコードのハッシュチェーンを検証する。record_audit=True 時は AUDIT_VERIFY を追記する."""
        checked_at = _format_iso(_now_jst(now))
        with closing(self._connect()) as conn:
            rows = [
                dict(r)
                for r in conn.execute("SELECT * FROM audit_logs ORDER BY id ASC").fetchall()
            ]

        result = self._verify_rows(rows, checked_at=checked_at)

        if record_audit:
            note_parts = [
                f"total={result.total_rows}",
                f"verified={result.verified_rows}",
                f"legacy={result.legacy_rows}",
                f"tampered={len(result.tampered_ids)}",
            ]
            if result.tampered_ids:
                ids_str = ",".join(str(i) for i in result.tampered_ids[:20])
                note_parts.append(f"tampered_ids={ids_str}")
            self.log_event(
                action="AUDIT_VERIFY",
                status="PASS" if result.ok else "WARN",
                note="; ".join(note_parts),
                operator_id=operator_id,
                operator_name=operator_name,
                operator_role=operator_role,
                timestamp=checked_at,
            )

        return result

    def prune_expired_logs(
        self,
        *,
        policy: PlanPolicy | None = None,
        now: datetime | None = None,
        enforce_clock_guard: bool = True,
    ) -> RetentionPruneResult:
        """保持期間を超過した先頭連続レコードを RETENTION_PRUNE チェックポイント付きで安全にローテーションする."""
        active_policy = policy or self.get_plan_policy()
        now_dt = _now_jst(now)
        cutoff_dt = now_dt - timedelta(days=active_policy.audit_retention_days)
        cutoff_iso = _format_iso(cutoff_dt)

        with closing(self._connect(manual_tx=True)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                rows = [
                    dict(r)
                    for r in conn.execute("SELECT * FROM audit_logs ORDER BY id ASC").fetchall()
                ]
                if not rows:
                    conn.execute("COMMIT")
                    return RetentionPruneResult(
                        pruned_count=0,
                        pruned_until_id=None,
                        checkpoint_id=None,
                        cutoff_timestamp=cutoff_iso,
                    )

                # 安全弁①: 既存チェーンに不整合がある場合は証拠保全のため削除しない
                pre_verify = self._verify_rows(rows, checked_at=_format_iso(now_dt))
                if not pre_verify.ok:
                    conn.execute("COMMIT")
                    return RetentionPruneResult(
                        pruned_count=0,
                        pruned_until_id=None,
                        checkpoint_id=None,
                        skipped_reason="integrity_error",
                        cutoff_timestamp=cutoff_iso,
                    )

                # 安全弁②: OS 時計異常（巻き戻し／30日超の未来飛び）時は誤消去を防止してスキップ
                if enforce_clock_guard:
                    ref_state = _compute_clock_reference_from_rows(rows)
                    clock_anomaly = detect_clock_anomaly(now_dt, ref_state.trusted_latest_ts)
                    if clock_anomaly is not None:
                        anomaly_kind = clock_anomaly[0]
                        skip_code = (
                            "clock_rollback_guard"
                            if anomaly_kind == "rollback"
                            else "clock_future_jump_guard"
                        )
                        conn.execute("COMMIT")
                        return RetentionPruneResult(
                            pruned_count=0,
                            pruned_until_id=None,
                            checkpoint_id=None,
                            skipped_reason=skip_code,
                            cutoff_timestamp=cutoff_iso,
                        )

                # チェーンの途中欠損を防ぎつつ、電池切れ直後の 1970 年 CLOCK_ANOMALY 等が
                # 翌日に誤削除されないよう、非信頼時刻行は後続の信頼行が期限切れになった時点で初めて削除対象へ含める
                expired_rows: list[dict[str, Any]] = []
                pending_untrusted: list[dict[str, Any]] = []
                for row in rows:
                    if _is_untrusted_clock_row(row):
                        pending_untrusted.append(row)
                        continue
                    row_dt = _parse_iso(str(row["timestamp"]))
                    if row_dt is not None and row_dt < cutoff_dt:
                        expired_rows.extend(pending_untrusted)
                        pending_untrusted.clear()
                        expired_rows.append(row)
                    else:
                        break

                if not expired_rows:
                    conn.execute("COMMIT")
                    return RetentionPruneResult(
                        pruned_count=0,
                        pruned_until_id=None,
                        checkpoint_id=None,
                        cutoff_timestamp=cutoff_iso,
                    )

                # ローテーションで削除される行に最終点検や最古信頼時刻が含まれる場合も audit_meta へ保全する
                pre_ref = _compute_clock_reference_from_rows(rows)
                if pre_ref.latest_check_or_adjust_ts is not None:
                    existing_meta_chk = conn.execute(
                        "SELECT value FROM audit_meta WHERE key = ?",
                        (_META_LAST_CLOCK_CHECK_AT_KEY,),
                    ).fetchone()
                    existing_chk_dt = (
                        _parse_iso(str(existing_meta_chk["value"]))
                        if existing_meta_chk is not None
                        else None
                    )
                    if existing_chk_dt is None or pre_ref.latest_check_or_adjust_ts > existing_chk_dt:
                        conn.execute(
                            "INSERT OR REPLACE INTO audit_meta (key, value) VALUES (?, ?)",
                            (_META_LAST_CLOCK_CHECK_AT_KEY, _format_iso(pre_ref.latest_check_or_adjust_ts)),
                        )
                        conn.execute(
                            "INSERT OR REPLACE INTO audit_meta (key, value) VALUES (?, ?)",
                            (_META_LAST_CLOCK_CHECK_ACTION_KEY, pre_ref.latest_check_or_adjust_action),
                        )
                if pre_ref.oldest_trusted_ts is not None:
                    existing_meta_start = conn.execute(
                        "SELECT value FROM audit_meta WHERE key = ?",
                        (_META_CLOCK_MONITOR_STARTED_AT_KEY,),
                    ).fetchone()
                    existing_start_dt = (
                        _parse_iso(str(existing_meta_start["value"]))
                        if existing_meta_start is not None
                        else None
                    )
                    if existing_start_dt is None or pre_ref.oldest_trusted_ts < existing_start_dt:
                        conn.execute(
                            "INSERT OR REPLACE INTO audit_meta (key, value) VALUES (?, ?)",
                            (_META_CLOCK_MONITOR_STARTED_AT_KEY, _format_iso(pre_ref.oldest_trusted_ts)),
                        )

                last_expired = expired_rows[-1]
                pruned_until_id = int(last_expired["id"])
                checkpoint_payload = {
                    "plan": active_policy.plan,
                    "retention_days": active_policy.audit_retention_days,
                    "pruned_count": len(expired_rows),
                    "pruned_until_id": pruned_until_id,
                    "pruned_from": str(expired_rows[0]["timestamp"]),
                    "pruned_to": str(last_expired["timestamp"]),
                    "pruned_tail_hash": str(last_expired["entry_hash"]),
                }
                checkpoint_note = json.dumps(
                    checkpoint_payload, ensure_ascii=False, separators=(",", ":")
                )

                checkpoint_id = self._append_row_in_tx(
                    conn,
                    timestamp=_format_iso(now_dt),
                    operator_id="SYSTEM",
                    operator_name="システム",
                    operator_role="system",
                    action="RETENTION_PRUNE",
                    status="INFO",
                    filename="",
                    input_sha256="",
                    output_sha256="",
                    dictionary_sha256="",
                    entity_counts_json="{}",
                    recheck_warnings_count=0,
                    manual_edited=0,
                    processing_ms=0,
                    note=checkpoint_note,
                )

                conn.execute("DELETE FROM audit_logs WHERE id <= ?", (pruned_until_id,))
                conn.execute("COMMIT")
                return RetentionPruneResult(
                    pruned_count=len(expired_rows),
                    pruned_until_id=pruned_until_id,
                    checkpoint_id=checkpoint_id,
                    cutoff_timestamp=cutoff_iso,
                )
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    def export_audit_package(
        self,
        usb_mount: Path,
        *,
        operator_id: str,
        operator_name: str,
        operator_role: str = "admin",
        date_from: date | None = None,
        date_to: date | None = None,
        policy: PlanPolicy | None = None,
        now: datetime | None = None,
        csv_encoding: str = "utf-8-sig",
    ) -> AuditExportResult:
        """USB:/監査ログ_出力/ へ監査提出用 CSV と改ざん検証レポート TXT を出力し AUDIT_EXPORT を記録する."""
        if date_from is not None and date_to is not None and date_from > date_to:
            raise ValueError("開始日は終了日以前の日付を指定してください。")

        now_dt = _now_jst(now)
        active_policy = policy or self.get_plan_policy()

        # 単一の読み取りスナップショットから検証・期間抽出・RETENTION_PRUNE 履歴を一貫算出する
        with closing(self._connect()) as conn:
            all_rows = [
                dict(r)
                for r in conn.execute("SELECT * FROM audit_logs ORDER BY id ASC").fetchall()
            ]

        verification = self._verify_rows(all_rows, checked_at=_format_iso(now_dt))
        if date_from is None and date_to is None:
            rows = all_rows
        else:
            rows = []
            for item in all_rows:
                dt = _parse_iso(str(item.get("timestamp", "")))
                if dt is None:
                    continue
                d = dt.date()
                if date_from is not None and d < date_from:
                    continue
                if date_to is not None and d > date_to:
                    continue
                rows.append(item)
        prune_rows = [r for r in all_rows if r.get("action") == "RETENTION_PRUNE"]

        # ファイル名の日付レンジ決定
        today_compact = now_dt.strftime("%Y%m%d")
        if date_from is not None:
            start_compact = date_from.strftime("%Y%m%d")
        elif rows and _parse_iso(str(rows[0].get("timestamp", ""))) is not None:
            start_compact = _parse_iso(str(rows[0]["timestamp"])).strftime("%Y%m%d")  # type: ignore[union-attr]
        else:
            start_compact = today_compact

        if date_to is not None:
            end_compact = date_to.strftime("%Y%m%d")
        elif rows and _parse_iso(str(rows[-1].get("timestamp", ""))) is not None:
            end_compact = _parse_iso(str(rows[-1]["timestamp"])).strftime("%Y%m%d")  # type: ignore[union-attr]
        else:
            end_compact = today_compact

        dest_dir = Path(usb_mount) / USB_AUDIT_EXPORT_DIRNAME
        dest_dir.mkdir(parents=True, exist_ok=True)

        csv_path = _unique_output_path(dest_dir, f"audit_log_{start_compact}_{end_compact}", ".csv")
        report_path = _unique_output_path(dest_dir, f"audit_verify_report_{today_compact}", ".txt")

        # 1. CSV 生成（UTF-8 with BOM 既定・LF 改行）
        csv_buf = io.StringIO()
        writer = csv.writer(csv_buf, lineterminator="\n")
        writer.writerow(AUDIT_CSV_COLUMNS)
        for row in rows:
            writer.writerow([row.get(col, "") for col in AUDIT_CSV_COLUMNS])
        csv_bytes = csv_buf.getvalue().encode(csv_encoding)
        csv_path.write_bytes(csv_bytes)
        csv_sha256 = compute_bytes_sha256(csv_bytes)

        # 2. 改ざん検証レポート TXT 生成（audit_and_auth_spec.md §4.5 全要件）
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
            f"検証・出力日時       : {_format_iso(now_dt)}",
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
                f"CSV ファイル名       : {csv_path.name}",
                f"CSV SHA-256          : {csv_sha256}",
                f"CSV 文字コード       : {csv_encoding}",
                "========================================================================",
                "",
            ]
        )
        _write_utf8_lf(report_path, "\n".join(lines))

        # 3. エクスポート実行自体を監査ログへ記録
        export_note = (
            f"period={start_compact}_{end_compact}; count={len(rows)}; "
            f"csv={csv_path.name}; report={report_path.name}; "
            f"verify_ok={int(verification.ok)}; csv_sha256={csv_sha256}"
        )
        self.log_event(
            action="AUDIT_EXPORT",
            status="PASS" if verification.ok else "WARN",
            filename=csv_path.name,
            output_sha256=csv_sha256,
            note=export_note,
            operator_id=operator_id,
            operator_name=operator_name,
            operator_role=operator_role,
            timestamp=now_dt,
        )

        return AuditExportResult(
            dest_dir=dest_dir,
            csv_path=csv_path,
            report_path=report_path,
            csv_sha256=csv_sha256,
            exported_count=len(rows),
            date_from=date_from.isoformat() if date_from else None,
            date_to=date_to.isoformat() if date_to else None,
            verification=verification,
        )
