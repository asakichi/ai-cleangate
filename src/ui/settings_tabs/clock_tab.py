"""設定モーダル：時刻点検・校正タブ（管理者専用：TIME_CHECK / TIME_ADJUST）."""

from __future__ import annotations

from datetime import date, datetime
import time

import streamlit as st

from src.auth import AuthStore, AuthUser, has_permission
from src.clock_guard import (
    ClockGuard,
    ClockStatus,
    format_delta_human,
    is_clock_helper_available,
    requires_adjust_reason,
)
from src.common import JST
from src.ui.helpers import (
    NARROW_FIELD_COLUMNS,
    container_align_kwargs,
    operator_kwargs,
    resolve_safe_clock_input_date,
    step_wrapped_int,
)
from src.ui_components import render_clock_status_card


def _step_clock_unit(
    state_key: str,
    delta: int,
    min_value: int,
    max_value: int,
    fallback: int,
) -> None:
    """時刻調整の時・分・秒入力値を上向き↑／下向き↓ボタンで循環増減する."""
    cur = st.session_state.get(state_key)
    base = fallback if cur is None else int(cur)
    st.session_state[state_key] = step_wrapped_int(
        base,
        delta,
        min_value=min_value,
        max_value=max_value,
    )


def _render_clock_unit_stepper(
    label: str,
    *,
    state_key: str,
    default_value: int,
    min_value: int,
    max_value: int,
) -> int:
    """直接入力と上向き↑／下向き↓ボタンの両方で増減できる時刻単位入力を描画する."""
    st.session_state.setdefault(state_key, int(default_value))
    st.markdown(f'<div class="cg-clock-unit-label">{label}</div>', unsafe_allow_html=True)
    with st.container(**container_align_kwargs(horizontal_alignment="center")):
        st.button(
            "↑",
            key=f"{state_key}_up",
            help=f"{label}を 1 増やす",
            on_click=_step_clock_unit,
            args=(state_key, 1, min_value, max_value, int(default_value)),
        )
    value = st.number_input(
        label,
        min_value=min_value,
        max_value=max_value,
        step=1,
        key=state_key,
        label_visibility="collapsed",
    )
    with st.container(**container_align_kwargs(horizontal_alignment="center")):
        st.button(
            "↓",
            key=f"{state_key}_down",
            help=f"{label}を 1 減らす",
            on_click=_step_clock_unit,
            args=(state_key, -1, min_value, max_value, int(default_value)),
        )
    return int(default_value) if value is None else int(value)


def render_clock_settings_tab(
    clock_guard: ClockGuard,
    clock_status: ClockStatus,
    auth_store: AuthStore,
    current_user: AuthUser,
) -> None:
    """管理者専用：オフライン時刻点検（TIME_CHECK）・時刻校正（TIME_ADJUST）."""
    if not has_permission(current_user.role, "manage_clock"):
        st.error("時刻点検・校正は管理者のみ実行できます。")
        return

    flash_msg = st.session_state.pop("clock_flash_success", None)
    if flash_msg:
        st.success(str(flash_msg))

    helper_ok, helper_msg = is_clock_helper_available(clock_guard.helper_path)
    floor_text = (
        f"{clock_status.release_floor.built_at.isoformat(timespec='seconds')}（{clock_status.release_floor.label}）"
        if clock_status.release_floor is not None
        else "参照対象なし"
    )
    st.markdown(
        render_clock_status_card(
            status_ok=clock_status.ok,
            now_iso=clock_status.now_iso,
            trusted_latest_iso=clock_status.trusted_latest_iso,
            last_check_iso=clock_status.last_check_or_adjust_iso,
            last_check_action=clock_status.last_check_or_adjust_action,
            release_floor_text=floor_text,
            helper_available=helper_ok,
            helper_message=helper_msg,
        ),
        unsafe_allow_html=True,
    )

    # 1. 定期点検（ズレなし確認 / 長期休業明け未来飛び解除）
    st.markdown("**① 定期時刻点検（ズレなし確認）**")
    if clock_status.ok or clock_status.can_resolve_by_time_check:
        if clock_status.can_resolve_by_time_check:
            st.warning(
                "前回の利用から 30 日以上経過しています。スマートフォン等の正確な時計と照合し、"
                "現在の端末時刻が正しければ下のボタンで承認解除できます。"
            )
        else:
            st.caption("スマートフォン等の正確な時計と照合し、ズレがなければ「ズレなし確認」を記録してください（30日ごとにリマインド表示）。")

        _, chk_col, _ = st.columns(NARROW_FIELD_COLUMNS)
        with chk_col:
            with st.form("admin_time_check_form", clear_on_submit=True):
                chk_memo = st.text_area(
                    "確認メモ（任意）",
                    placeholder="例：月次点検・スマホ時計と照合OK\n長期休業明け確認",
                    height=96,
                )
                btn_label = (
                    "✓ 現在時刻が正確であることを確認し、ブロックを解除（TIME_CHECK）"
                    if clock_status.can_resolve_by_time_check
                    else "✓ ズレなし確認を記録する（TIME_CHECK）"
                )
                if st.form_submit_button(btn_label, type="primary"):
                    try:
                        clock_guard.record_time_check(
                            note=chk_memo,
                            **operator_kwargs(current_user),
                        )
                        st.session_state["last_activity_ts"] = time.time()
                        st.session_state["settings_focus_clock"] = True
                        st.session_state["clock_flash_success"] = "時刻点検（TIME_CHECK）を監査ログへ記録しました。"
                        st.rerun()
                    except (PermissionError, ValueError) as exc:
                        st.error(str(exc))
    else:
        st.error(
            "時刻の巻き戻し、または配布パッケージ作成日時より過去の状態は「ズレなし確認」では解除できません。"
            "下の「② オフライン時刻校正」から正しい現在時刻を設定してください。"
        )

    # 2. オフライン時刻校正（TIME_ADJUST：管理者 PIN 再認証必須・大幅変更時は理由必須）
    st.divider()
    st.markdown("**② オフライン時刻校正（TIME_ADJUST）**")
    st.caption(
        "スマートフォン等の正確な時計に合わせて日時を入力してください。"
        "実行には管理者 PIN の再認証が必要であり、変更前後時刻・差分秒数・実施者が監査ログへ記録されます。"
    )

    now_jst = datetime.now(JST)
    default_adj_date = resolve_safe_clock_input_date(now_jst.date(), clock_status)
    _, d_col, h_col, m_col, s_col, _ = st.columns(
        [2.15, 2.1, 1.2, 1.2, 1.2, 2.15],
        vertical_alignment="center",
    )
    with d_col:
        target_date = st.date_input(
            "日付",
            value=default_adj_date,
            min_value=date(2020, 1, 1),
            max_value=date(2099, 12, 31),
            key="clock_adj_date",
        )
    with h_col:
        target_hour = _render_clock_unit_stepper(
            "時",
            state_key="clock_adj_hour",
            default_value=now_jst.hour,
            min_value=0,
            max_value=23,
        )
    with m_col:
        target_minute = _render_clock_unit_stepper(
            "分",
            state_key="clock_adj_min",
            default_value=now_jst.minute,
            min_value=0,
            max_value=59,
        )
    with s_col:
        target_second = _render_clock_unit_stepper(
            "秒",
            state_key="clock_adj_sec",
            default_value=now_jst.second,
            min_value=0,
            max_value=59,
        )

    target_dt = datetime(
        target_date.year,
        target_date.month,
        target_date.day,
        int(target_hour),
        int(target_minute),
        int(target_second),
        tzinfo=JST,
    )
    preview_delta = int(round((target_dt - now_jst).total_seconds()))
    need_reason = requires_adjust_reason(preview_delta)

    st.caption(
        f"校正プレビュー: {now_jst.isoformat(timespec='seconds')} → "
        f"{target_dt.isoformat(timespec='seconds')}（差分目安: {format_delta_human(preview_delta)}）"
    )
    if need_reason:
        st.warning(
            "⚠️ 1 分を超える巻き戻し、または 1 日を超える大幅な時刻変更です。"
            "監査証跡のため、変更理由の入力が必須となります。"
        )

    _, adj_col, _ = st.columns(NARROW_FIELD_COLUMNS)
    with adj_col:
        with st.form("admin_time_adjust_form", clear_on_submit=True):
            reason_label = "変更理由（必須）" if need_reason else "変更理由（任意）"
            adj_reason = st.text_input(
                reason_label,
                placeholder="例：月次点検で2分進みを補正 / CMOS電池交換後の時刻復旧",
            )
            admin_pin = st.text_input(
                "管理者 PIN 再認証（4〜6桁数字・必須）",
                type="password",
                max_chars=6,
                autocomplete="off",
            )
            submitted = st.form_submit_button(
                "🕒 時刻を校正して監査ログに記録する",
                type="primary" if not clock_status.ok else "secondary",
                disabled=not helper_ok,
            )
            if not helper_ok:
                st.caption(f"※ {helper_msg}")

        if submitted:
            res = clock_guard.adjust_system_clock(
                target_dt=target_dt,
                admin_pin=admin_pin,
                auth_store=auth_store,
                reason=adj_reason,
                **operator_kwargs(current_user),
            )
            if res.ok:
                # OS 時刻変更直後のタイムスタンプ急変による意図しない自動ロックを防止
                st.session_state["last_activity_ts"] = time.time()
                for clock_key in ("clock_adj_date", "clock_adj_hour", "clock_adj_min", "clock_adj_sec"):
                    st.session_state.pop(clock_key, None)
                st.session_state["settings_focus_clock"] = True
                st.session_state["clock_flash_success"] = res.message
                st.rerun()
            else:
                st.error(res.message)
