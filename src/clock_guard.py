"""オフライン時刻防衛モジュール（異常検知・30日定期点検・管理者時刻校正ヘルパー連携）.

audit_and_auth_spec.md §5 準拠:
- 起動時・処理前の時刻異常検知（巻き戻し / 30日超の未来飛び / RELEASE_INFO.txt 下限違反）
- 同一異常エピソードごとの CLOCK_ANOMALY 重複抑止記録
- 30 日定期点検リマインドと TIME_CHECK 記録（長期休業明けの未来飛び承認解除兼用）
- 管理者 PIN 再認証＋最小権限ヘルパー（/usr/local/sbin/cleangate-set-time）による TIME_ADJUST
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import os
from pathlib import Path
import platform
import re
import subprocess
from typing import Callable, Sequence

from src.audit_log import (
    JST,
    AuditLogger,
    ClockAnomalyError,
    _detect_clock_anomaly,
    _format_iso,
    _now_jst,
)
from src.auth import AuthStore, has_permission
from src.config import (
    CLOCK_HELPER_PATH,
    CLOCK_LARGE_DELTA_SECONDS,
    CLOCK_LARGE_ROLLBACK_SECONDS,
    CLOCK_REMINDER_DAYS,
    LOCAL_RELEASE_INFO_PATH,
    RELEASE_INFO_FILENAME,
    find_usb_mounts,
)

# RELEASE_INFO.txt の Built At 行（例: "Built At : 2026-12-25 14:17:14 +09:00"）
_BUILT_AT_RE = re.compile(r"^\s*Built\s+At\s*:\s*(.+?)\s*$", re.IGNORECASE)
_TARGET_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
_MIN_VALID_YEAR = 2020
_MAX_VALID_YEAR = 2099


@dataclass(frozen=True)
class ReleaseFloorInfo:
    """RELEASE_INFO.txt から取得した配布パッケージ作成日時（下限時刻）."""

    built_at: datetime
    source_path: Path
    source_kind: str  # "usb" | "local"

    @property
    def label(self) -> str:
        prefix = "更新USB" if self.source_kind == "usb" else "ローカル控え"
        return f"{prefix}: {self.source_path.name}"


@dataclass(frozen=True)
class ClockStatus:
    """現在の端末時刻に対するオフライン時刻防衛の評価結果."""

    ok: bool
    now: datetime
    anomaly_kind: str  # "" | "rollback" | "future_jump" | "release_floor"
    message: str
    trusted_latest: datetime | None
    release_floor: ReleaseFloorInfo | None
    last_check_or_adjust: datetime | None
    last_check_or_adjust_action: str
    days_since_last_check: int | None
    reminder_due: bool
    can_resolve_by_time_check: bool
    signature: str = ""
    reference_iso: str = ""

    @property
    def now_iso(self) -> str:
        return _format_iso(self.now)

    @property
    def trusted_latest_iso(self) -> str:
        return _format_iso(self.trusted_latest) if self.trusted_latest is not None else ""

    @property
    def last_check_or_adjust_iso(self) -> str:
        return _format_iso(self.last_check_or_adjust) if self.last_check_or_adjust is not None else ""


@dataclass(frozen=True)
class TimeAdjustResult:
    """管理者によるオフライン時刻校正（TIME_ADJUST）の実行結果."""

    ok: bool
    before_ts: datetime
    after_ts: datetime
    delta_seconds: int
    message: str
    audit_row_id: int | None = None
    helper_output: str = ""
    auth_failed: bool = False


def parse_release_info_built_at(path: Path) -> datetime | None:
    """RELEASE_INFO.txt から Built At 日時を JST の datetime として読み取る."""
    file_path = Path(path)
    if not file_path.is_file():
        return None
    try:
        content = file_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None

    for line in content.splitlines():
        m = _BUILT_AT_RE.match(line)
        if not m:
            continue
        raw = m.group(1).strip()
        if not raw:
            continue
        normalized = raw
        if normalized.endswith(" JST"):
            normalized = normalized[:-4].strip() + "+09:00"
        # "2026-12-25 14:17:14 +09:00" → "2026-12-25 14:17:14+09:00"
        normalized = re.sub(r"\s+([+-]\d{2}:?\d{2})$", r"\1", normalized)
        try:
            dt = datetime.fromisoformat(normalized)
            return _now_jst(dt)
        except ValueError:
            pass
        for fmt in ("%Y-%m-%d %H:%M:%S%z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                dt = datetime.strptime(normalized, fmt)
                return _now_jst(dt)
            except ValueError:
                continue
    return None


def find_release_floor(
    *,
    usb_mounts: Sequence[Path] | None = None,
    local_release_info: Path | None = LOCAL_RELEASE_INFO_PATH,
) -> ReleaseFloorInfo | None:
    """接続中の USB（UPDATE/RELEASE_INFO.txt 等）およびローカル控えから最新の作成日時を取得する."""
    candidates: list[ReleaseFloorInfo] = []

    mounts = list(find_usb_mounts(require_writable=False)) if usb_mounts is None else list(usb_mounts)
    for mount in mounts:
        mount_path = Path(mount)
        for rel in (Path("UPDATE") / RELEASE_INFO_FILENAME, Path(RELEASE_INFO_FILENAME)):
            cand = mount_path / rel
            dt = parse_release_info_built_at(cand)
            if dt is not None:
                candidates.append(ReleaseFloorInfo(built_at=dt, source_path=cand, source_kind="usb"))

    if local_release_info is not None:
        local_path = Path(local_release_info)
        dt = parse_release_info_built_at(local_path)
        if dt is not None:
            candidates.append(ReleaseFloorInfo(built_at=dt, source_path=local_path, source_kind="local"))

    if not candidates:
        return None
    # 最も新しいリリース作成日時を下限基準として採用（同値時は USB を優先）
    candidates.sort(key=lambda info: (info.built_at, 1 if info.source_kind == "usb" else 0), reverse=True)
    return candidates[0]


def is_clock_helper_available(helper_path: Path = CLOCK_HELPER_PATH) -> tuple[bool, str]:
    """Ubuntu 側の最小権限時刻校正ヘルパーが利用可能か判定する."""
    if platform.system().lower() != "linux":
        return (
            False,
            "Windows 開発環境では OS 時刻の直接変更は実行されません（Ubuntu 本番・評価機でのみ有効です）。",
        )
    path = Path(helper_path)
    if not path.is_file():
        return (
            False,
            f"時刻校正ヘルパー（{path}）が未設置です。端末で sudo bash ~/ai-cleangate/scripts/setup-clock-helper.sh を実行してください。",
        )
    if not os.access(path, os.X_OK):
        return (
            False,
            f"時刻校正ヘルパー（{path}）に実行権限がありません。setup-clock-helper.sh を再実行してください。",
        )
    return True, f"時刻校正ヘルパー利用可能（{path}）"


def requires_adjust_reason(delta_seconds: int) -> bool:
    """案A③: 1 分超の巻き戻し、または 1 日超の変更時は変更理由の入力を必須とする."""
    if delta_seconds < -CLOCK_LARGE_ROLLBACK_SECONDS:
        return True
    if abs(delta_seconds) > CLOCK_LARGE_DELTA_SECONDS:
        return True
    return False


def format_delta_human(delta_seconds: int) -> str:
    """補正差分（秒）を人間が判読しやすい日本語表記へ整形する."""
    sign = "+" if delta_seconds >= 0 else "-"
    total = abs(int(delta_seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}日")
    if hours:
        parts.append(f"{hours}時間")
    if minutes:
        parts.append(f"{minutes}分")
    if seconds or not parts:
        parts.append(f"{seconds}秒")
    return f"{sign}{''.join(parts)}（{sign}{total}秒）"


def _default_helper_executor(target_time_str: str, helper_path: Path = CLOCK_HELPER_PATH) -> tuple[bool, str]:
    """sudo -n /usr/local/sbin/cleangate-set-time をシェル展開なしで安全実行する."""
    available, reason = is_clock_helper_available(helper_path)
    if not available:
        return False, reason
    try:
        proc = subprocess.run(
            ["sudo", "-n", str(helper_path), target_time_str],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except OSError as exc:
        return False, f"時刻校正ヘルパーの起動に失敗しました: {exc}"
    except subprocess.TimeoutExpired:
        return False, "時刻校正ヘルパーの実行がタイムアウトしました。"

    combined = "\n".join(s.strip() for s in (proc.stdout, proc.stderr) if s and s.strip())
    if proc.returncode != 0:
        detail = combined or f"終了コード {proc.returncode}"
        return (
            False,
            f"OS 時刻の更新に失敗しました（sudoers 未設定または権限不足の可能性があります）: {detail}",
        )
    return True, combined or "OS 時刻およびハードウェアクロック（RTC）を更新しました。"


class ClockGuard:
    """オフライン時刻防衛の評価・点検記録・管理者時刻校正を統括するサービス."""

    def __init__(
        self,
        logger: AuditLogger,
        *,
        helper_path: Path = CLOCK_HELPER_PATH,
        local_release_info: Path | None = LOCAL_RELEASE_INFO_PATH,
        helper_executor: Callable[[str], tuple[bool, str]] | None = None,
    ) -> None:
        self.logger = logger
        self.helper_path = Path(helper_path)
        self.local_release_info = local_release_info
        self._helper_executor = helper_executor

    def make_release_floor_provider(
        self,
        *,
        usb_mounts: Sequence[Path] | None = None,
    ) -> Callable[[], tuple[datetime | None, str]]:
        """AuditLogger へ渡すリリース下限日時プロバイダを生成する."""

        def _provider() -> tuple[datetime | None, str]:
            info = find_release_floor(
                usb_mounts=usb_mounts,
                local_release_info=self.local_release_info,
            )
            if info is None:
                return None, ""
            return info.built_at, info.label

        return _provider

    def evaluate(
        self,
        *,
        now: datetime | None = None,
        usb_mounts: Sequence[Path] | None = None,
        record_anomaly: bool = True,
        operator_id: str = "SYSTEM",
        operator_name: str = "システム",
        operator_role: str = "system",
    ) -> ClockStatus:
        """現在の OS 時刻を評価し、異常時は重複抑止付きで CLOCK_ANOMALY を記録する."""
        now_dt = _now_jst(now)
        ref_state = self.logger.get_clock_reference_state()
        floor_info = find_release_floor(
            usb_mounts=usb_mounts,
            local_release_info=self.local_release_info,
        )

        # 30 日定期点検リマインドの計算（最終 TIME_CHECK/TIME_ADJUST、未実施時は最古信頼ログ基準）
        baseline_for_reminder = ref_state.latest_check_or_adjust_ts or ref_state.oldest_trusted_ts
        days_since: int | None = None
        reminder_due = False
        if baseline_for_reminder is not None and now_dt >= baseline_for_reminder:
            elapsed = now_dt - baseline_for_reminder
            days_since = int(elapsed.total_seconds() // 86400)
            reminder_due = elapsed >= timedelta(days=CLOCK_REMINDER_DAYS)

        anomaly = _detect_clock_anomaly(
            now_dt,
            ref_state.trusted_latest_ts,
            release_floor_ts=floor_info.built_at if floor_info is not None else None,
            release_floor_label=floor_info.label if floor_info is not None else "",
        )
        if anomaly is not None:
            kind, msg, ref_iso, sig = anomaly
            if record_anomaly:
                detail = f"source={floor_info.label}" if kind == "release_floor" and floor_info else ""
                self.logger.record_clock_anomaly_if_new(
                    anomaly_kind=kind,
                    reference_iso=ref_iso,
                    signature=sig,
                    now=now_dt,
                    operator_id=operator_id,
                    operator_name=operator_name,
                    operator_role=operator_role,
                    detail=detail,
                )
            return ClockStatus(
                ok=False,
                now=now_dt,
                anomaly_kind=kind,
                message=msg,
                trusted_latest=ref_state.trusted_latest_ts,
                release_floor=floor_info,
                last_check_or_adjust=ref_state.latest_check_or_adjust_ts,
                last_check_or_adjust_action=ref_state.latest_check_or_adjust_action,
                days_since_last_check=days_since,
                reminder_due=False,
                can_resolve_by_time_check=(kind == "future_jump"),
                signature=sig,
                reference_iso=ref_iso,
            )

        return ClockStatus(
            ok=True,
            now=now_dt,
            anomaly_kind="",
            message="端末の時刻は正常です。",
            trusted_latest=ref_state.trusted_latest_ts,
            release_floor=floor_info,
            last_check_or_adjust=ref_state.latest_check_or_adjust_ts,
            last_check_or_adjust_action=ref_state.latest_check_or_adjust_action,
            days_since_last_check=days_since,
            reminder_due=reminder_due,
            can_resolve_by_time_check=False,
        )

    def record_time_check(
        self,
        *,
        operator_id: str,
        operator_name: str,
        operator_role: str,
        note: str = "",
        now: datetime | None = None,
        usb_mounts: Sequence[Path] | None = None,
    ) -> int:
        """管理者による定期時刻点検（ズレなし確認）および長期休業明けの未来飛び承認解除を記録する."""
        if not has_permission(operator_role, "manage_clock"):
            raise PermissionError("時刻点検の記録は管理者のみ実行できます。")

        now_dt = _now_jst(now)
        status = self.evaluate(
            now=now_dt,
            usb_mounts=usb_mounts,
            record_anomaly=False,
        )
        if not status.ok and not status.can_resolve_by_time_check:
            raise ValueError(
                "時刻巻き戻し・リリース日時下限違反は「ズレなし確認」では解除できません。"
                "正しい現在時刻へ時刻校正を実行してください。"
            )

        note_parts = ["result=ok"]
        if status.anomaly_kind == "future_jump":
            note_parts.append("resolved_future_jump=1")
            if status.trusted_latest_iso:
                note_parts.append(f"prev_reference={status.trusted_latest_iso}")
        clean_note = note.strip()
        if clean_note:
            note_parts.append(f"note={clean_note}")

        return self.logger.log_event(
            action="TIME_CHECK",
            status="PASS",
            note="; ".join(note_parts),
            operator_id=operator_id,
            operator_name=operator_name,
            operator_role=operator_role,
            timestamp=now_dt,
        )

    def adjust_system_clock(
        self,
        *,
        target_dt: datetime,
        admin_pin: str,
        auth_store: AuthStore,
        operator_id: str,
        operator_name: str,
        operator_role: str,
        reason: str = "",
        now: datetime | None = None,
        usb_mounts: Sequence[Path] | None = None,
    ) -> TimeAdjustResult:
        """管理者 PIN 再認証のうえ最小権限ヘルパーで OS 時刻を校正し、TIME_ADJUST を記録する."""
        if not has_permission(operator_role, "manage_clock"):
            raise PermissionError("時刻校正は管理者のみ実行できます。")

        before_dt = _now_jst(now)
        after_dt = _now_jst(target_dt)
        delta_seconds = int(round((after_dt - before_dt).total_seconds()))

        # 1. 管理者 PIN 再認証（案A①）＋ DB 上の実ロール再確認（多層防御）
        auth_res = auth_store.verify_pin(operator_id, admin_pin, now=before_dt)
        if not auth_res.ok:
            fail_status = "BLOCKED" if auth_res.locked_remaining_seconds > 0 else "WARN"
            note_parts = [f"target_id={operator_id}", "context=time_adjust_reauth"]
            if auth_res.locked_remaining_seconds > 0:
                note_parts.append(f"locked_sec={auth_res.locked_remaining_seconds}")
            self.logger.log_event(
                action="LOGIN_FAIL",
                status=fail_status,
                note="; ".join(note_parts),
                operator_id=operator_id,
                operator_name=operator_name,
                operator_role=operator_role,
                timestamp=before_dt,
            )
            return TimeAdjustResult(
                ok=False,
                before_ts=before_dt,
                after_ts=after_dt,
                delta_seconds=delta_seconds,
                message=auth_res.error or "管理者 PIN の再認証に失敗しました。",
                auth_failed=True,
            )
        if (
            auth_res.user is None
            or not auth_res.user.is_active
            or not has_permission(auth_res.user.role, "manage_clock")
        ):
            raise PermissionError("時刻校正は有効な管理者アカウントのみ実行できます。")

        # 2. 入力日時の妥当性検証（年レンジ・リリース日時下限・大幅変更時の理由必須）
        if not (_MIN_VALID_YEAR <= after_dt.year <= _MAX_VALID_YEAR):
            return TimeAdjustResult(
                ok=False,
                before_ts=before_dt,
                after_ts=after_dt,
                delta_seconds=delta_seconds,
                message=f"校正先日時は {_MIN_VALID_YEAR}〜{_MAX_VALID_YEAR} 年の範囲で指定してください。",
            )

        floor_info = find_release_floor(
            usb_mounts=usb_mounts,
            local_release_info=self.local_release_info,
        )
        if floor_info is not None and after_dt < floor_info.built_at:
            return TimeAdjustResult(
                ok=False,
                before_ts=before_dt,
                after_ts=after_dt,
                delta_seconds=delta_seconds,
                message=(
                    f"校正先日時（{_format_iso(after_dt)}）は配布パッケージ作成日時"
                    f"（{_format_iso(floor_info.built_at)}）より過去に設定できません。"
                ),
            )

        clean_reason = reason.strip()
        if requires_adjust_reason(delta_seconds) and not clean_reason:
            return TimeAdjustResult(
                ok=False,
                before_ts=before_dt,
                after_ts=after_dt,
                delta_seconds=delta_seconds,
                message="1 分を超える巻き戻し、または 1 日を超える大幅な時刻変更には変更理由の入力が必須です。",
            )

        # 3. 最小権限ヘルパー呼び出し
        target_str = after_dt.strftime(_TARGET_TIME_FORMAT)
        executor = self._helper_executor or (lambda ts: _default_helper_executor(ts, self.helper_path))
        helper_ok, helper_output = executor(target_str)

        before_iso = _format_iso(before_dt)
        after_iso = _format_iso(after_dt)

        if not helper_ok:
            note_parts = [
                f"before={before_iso}",
                f"target={after_iso}",
                f"delta_sec={delta_seconds}",
                f"error={helper_output[:200]}",
            ]
            if clean_reason:
                note_parts.append(f"reason={clean_reason}")
            row_id = self.logger.log_event(
                action="TIME_ADJUST",
                status="ERROR",
                note="; ".join(note_parts),
                operator_id=operator_id,
                operator_name=operator_name,
                operator_role=operator_role,
                timestamp=before_dt,
            )
            return TimeAdjustResult(
                ok=False,
                before_ts=before_dt,
                after_ts=after_dt,
                delta_seconds=delta_seconds,
                message=helper_output,
                audit_row_id=row_id,
                helper_output=helper_output,
            )

        # 4. 成功時：変更後時刻で TIME_ADJUST を強制記録（時刻アンカーを更新し異常ブロックを解除）
        note_parts = [
            f"before={before_iso}",
            f"after={after_iso}",
            f"delta_sec={delta_seconds}",
        ]
        if clean_reason:
            note_parts.append(f"reason={clean_reason}")

        row_id = self.logger.log_event(
            action="TIME_ADJUST",
            status="PASS",
            note="; ".join(note_parts),
            operator_id=operator_id,
            operator_name=operator_name,
            operator_role=operator_role,
            timestamp=after_dt,
        )
        return TimeAdjustResult(
            ok=True,
            before_ts=before_dt,
            after_ts=after_dt,
            delta_seconds=delta_seconds,
            message=(
                f"時刻を {after_iso} へ校正しました（補正差分: {format_delta_human(delta_seconds)}）。"
            ),
            audit_row_id=row_id,
            helper_output=helper_output,
        )


__all__ = [
    "ClockAnomalyError",
    "ClockGuard",
    "ClockStatus",
    "ReleaseFloorInfo",
    "TimeAdjustResult",
    "find_release_floor",
    "format_delta_human",
    "is_clock_helper_available",
    "parse_release_info_built_at",
    "requires_adjust_reason",
]
