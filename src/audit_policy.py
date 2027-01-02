"""監査ログ保持ポリシー読込・出力期間プリセット解決モジュール."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
import json
from pathlib import Path

from src.common import now_jst
from src.config import PLAN_POLICY_PATH

DEFAULT_PLAN = "standard"
DEFAULT_RETENTION_DAYS = 1825
DIRECT_RETENTION_DAYS = 7
MAX_RETENTION_DAYS = 36500  # 約 100 年（timedelta OverflowError を防止）

_PLAN_DESCRIPTIONS: dict[str, str] = {
    "standard": "標準プラン（5年間保持）",
    "direct": "直販プラン（7日間ローテーション）",
}
VALID_PLANS: frozenset[str] = frozenset(_PLAN_DESCRIPTIONS.keys())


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
        plan = str(raw.get("plan", "")).strip()
        if not plan:
            plan = DEFAULT_PLAN
        elif plan not in VALID_PLANS:
            raise ValueError(f"未対応のプラン指定です: {plan}")
        days_val = raw.get("audit_retention_days")
        if (
            isinstance(days_val, bool)
            or not isinstance(days_val, int)
            or not (1 <= days_val <= MAX_RETENTION_DAYS)
        ):
            raise ValueError(
                f"audit_retention_days は 1〜{MAX_RETENTION_DAYS} の整数である必要があります。"
            )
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
    ref = today or now_jst().date()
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
