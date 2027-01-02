"""監査ログの時刻防衛ドメイン（信頼基準時刻算出・異常検知・アンカー／非信頼行判定）."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from src.common import format_iso as _format_iso, parse_iso as _parse_iso
from src.config import CLOCK_FUTURE_JUMP_DAYS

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
        "USB_EJECT",
        "SYSTEM_POWEROFF",
        "SYSTEM_REBOOT",
        "MAINTENANCE_MODE_ENTER",
    }
)
CLOCK_UNTRUSTED_MARKER = "clock_untrusted=1"

META_LAST_ANOMALY_SIG_KEY = "last_clock_anomaly_signature"
META_LAST_CLOCK_CHECK_AT_KEY = "last_clock_check_at"
META_LAST_CLOCK_CHECK_ACTION_KEY = "last_clock_check_action"
META_CLOCK_MONITOR_STARTED_AT_KEY = "clock_monitor_started_at"


def sanitize_audit_note_value(value: str) -> str:
    """構造化 note（'; ' 区切り）に埋め込む自由記述値から区切り文字・改行を無害化する."""
    cleaned = str(value or "").replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    cleaned = cleaned.replace(";", "；")
    return cleaned.strip()


def has_clock_untrusted_marker(note: str) -> bool:
    """';' 区切りの独立トークンとして CLOCK_UNTRUSTED_MARKER が存在するかを厳密判定する."""
    if not note:
        return False
    return any(part.strip() == CLOCK_UNTRUSTED_MARKER for part in str(note).split(";"))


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


@dataclass(frozen=True)
class RetentionPruneResult:
    """保持期間ローテーションの実行結果."""

    pruned_count: int
    pruned_until_id: int | None
    checkpoint_id: int | None
    skipped_reason: str = ""
    cutoff_timestamp: str = ""


def is_valid_time_anchor_row(row: dict[str, Any]) -> bool:
    """有効な時刻アンカー行（成功した TIME_ADJUST / TIME_CHECK）かを判定する."""
    action = str(row.get("action", ""))
    status = str(row.get("status", ""))
    return action in {"TIME_ADJUST", "TIME_CHECK"} and status in {"PASS", "INFO"}


def is_untrusted_clock_row(row: dict[str, Any]) -> bool:
    """時刻異常時・失敗校正時など、信頼基準時刻から除外すべき行かを判定する."""
    action = str(row.get("action", ""))
    if action == "CLOCK_ANOMALY":
        return True
    if action in {"TIME_ADJUST", "TIME_CHECK"} and str(row.get("status", "")) not in {"PASS", "INFO"}:
        return True
    return has_clock_untrusted_marker(str(row.get("note", "")))


def compute_clock_reference_from_rows(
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
        if is_untrusted_clock_row(row):
            continue
        dt = _parse_iso(str(row.get("timestamp", "")))
        if dt is None:
            continue
        if oldest_trusted is None or dt < oldest_trusted:
            oldest_trusted = dt
        if is_valid_time_anchor_row(row):
            anchor_id = int(row["id"])
            anchor_ts = dt
            anchor_action = str(row["action"])

    trusted_latest: datetime | None = None
    for row in rows:
        if is_untrusted_clock_row(row):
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
