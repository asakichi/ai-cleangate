"""設定モーダル：詳細オプションタブ（管理者専用：通信状態・動作設定・隔離ファイル管理）."""

from __future__ import annotations

import html

import streamlit as st

from src.audit_log import AuditLogger, ClockAnomalyError
from src.auth import AppSettings, AuthStore, AuthUser, has_permission
from src.config import (
    IDLE_TIMEOUT_DEFAULT_MINUTES,
    IDLE_TIMEOUT_MAX_MINUTES,
    IDLE_TIMEOUT_MIN_MINUTES,
    find_usb_mounts,
    format_app_version,
)
from src.network_status import NetworkStatus
from src.pipeline import clear_error_files, export_quarantined_to_usb_root, list_error_files
from src.priv_helper import execute_enter_maintenance, is_privd_available
from src.ui.helpers import (
    DETECTION_PRESETS,
    NARROW_FIELD_COLUMNS,
    container_align_kwargs,
    normalize_pin_input,
    operator_kwargs,
    preset_key_to_threshold,
    render_chips,
    threshold_to_preset_key,
)
from src.ui_components import render_network_badge


def render_admin_options_tab(
    auth_store: AuthStore,
    logger: AuditLogger,
    net_status: NetworkStatus,
    current_user: AuthUser,
    app_settings: AppSettings,
    *,
    clock_blocked: bool = False,
) -> None:
    """管理者専用：通信状態・詳細オプション（永続化）・隔離ファイル管理."""
    if not has_permission(current_user.role, "manage_settings"):
        st.error("この操作は管理者のみ実行できます。")
        return

    if clock_blocked:
        st.error("時刻異常を検知中のため、詳細オプションの変更は一時停止しています。")

    if not net_status.is_isolated:
        st.markdown("**現在の通信状態**")
        st.markdown(render_network_badge(False), unsafe_allow_html=True)
        detail_msg = " ／ ".join(net_status.reasons) if net_status.reasons else "通信可能なネットワークを検出しました"
        st.markdown(
            f'<div class="cg-net-inline-danger">'
            f"外部と通信できる状態です（{html.escape(detail_msg)}）</div>",
            unsafe_allow_html=True,
        )
        st.divider()

    _, opt_col, _ = st.columns(NARROW_FIELD_COLUMNS)
    with opt_col:
        preset_keys = [k for k, _, _ in DETECTION_PRESETS]
        preset_labels = {k: label for k, label, _ in DETECTION_PRESETS}
        current_preset = threshold_to_preset_key(float(app_settings.score_threshold))

        idle_options = list(range(IDLE_TIMEOUT_MIN_MINUTES, IDLE_TIMEOUT_MAX_MINUTES + 1))
        current_idle = max(
            IDLE_TIMEOUT_MIN_MINUTES,
            min(IDLE_TIMEOUT_MAX_MINUTES, int(app_settings.idle_timeout_minutes)),
        )

        with st.form("admin_settings_form"):
            idle_min = st.selectbox(
                "無操作で自動ロックするまでの時間（分）",
                options=idle_options,
                index=idle_options.index(current_idle),
                format_func=lambda m: f"{m}分（既定）" if m == IDLE_TIMEOUT_DEFAULT_MINUTES else f"{m}分",
                help=f"画面操作がない状態が続いたときに自動でロックするまでの時間です（既定：{IDLE_TIMEOUT_DEFAULT_MINUTES}分）。作業中の内容は保護されます。",
            )
            picked_preset = st.selectbox(
                "個人情報の見つけ方（検出の厳しさ）",
                options=preset_keys,
                index=preset_keys.index(current_preset),
                format_func=lambda k: preset_labels[k],
                help="通常は「標準（おすすめ）」のままで問題ありません。",
            )
            del_src = st.toggle(
                "保存後、USB 内の元ファイルを自動削除する（既定：OFF）",
                value=bool(app_settings.delete_usb_source),
                help="ON にすると、安全化済みファイルを保存したあと、USB 内の同じ元ファイルを自動で消去します。",
            )
            if st.form_submit_button(
                "設定を保存",
                type="primary",
                disabled=clock_blocked,
            ):
                final_threshold = preset_key_to_threshold(picked_preset)
                try:
                    logger.assert_clock_safe(**operator_kwargs(current_user))
                    saved = auth_store.update_settings(
                        idle_timeout_minutes=int(idle_min),
                        score_threshold=final_threshold,
                        delete_usb_source=bool(del_src),
                        actor_id=current_user.operator_id,
                    )
                    logger.log_event(
                        action="SETTINGS_UPDATE",
                        status="INFO",
                        note=(
                            f"idle_timeout_minutes={saved.idle_timeout_minutes}; "
                            f"score_threshold={saved.score_threshold:.2f}; "
                            f"delete_usb_source={int(saved.delete_usb_source)}"
                        ),
                        **operator_kwargs(current_user),
                    )
                    st.success("設定を保存しました。")
                    st.rerun()
                except (ValueError, ClockAnomalyError) as exc:
                    st.error(str(exc))

    st.divider()
    err_files = list_error_files()
    st.markdown(f"**隔離ファイル（現在 {len(err_files)} 件）**")
    if err_files:
        render_chips([ef.name for ef in err_files], icon="📄", css_class="cg-warn-chip")
        usb_mounts = find_usb_mounts()
        if st.session_state.get("confirm_clear_errors", False):
            st.markdown(
                '<div class="cg-confirm-box">'
                f"<strong>⚠️ 隔離ファイル {len(err_files)} 件をこのパソコンから完全に消去しますか？</strong><br>"
                "消去すると元に戻せません。必要な場合は先に「USB へ書き出す」を実行してください。"
                "</div>",
                unsafe_allow_html=True,
            )
            with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
                if st.button("やめる", type="primary", key="cancel_clear_err_btn"):
                    st.session_state["confirm_clear_errors"] = False
                    st.rerun()
                if st.button("はい、完全に消去する", key="exec_clear_err_btn"):
                    clear_error_files()
                    st.session_state["confirm_clear_errors"] = False
                    st.rerun()
        else:
            with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
                if st.button(
                    "USB へ書き出す",
                    disabled=not bool(usb_mounts),
                    key="settings_export_err",
                ):
                    try:
                        cnt, dest = export_quarantined_to_usb_root(usb_mounts[0])
                        st.success(f"{cnt} 件を {dest.name} へ書き出しました。")
                    except OSError as exc:
                        st.error(f"書き出しに失敗しました: {exc}")
                if st.button("端末内を消去", key="settings_clear_err"):
                    st.session_state["confirm_clear_errors"] = True
                    st.rerun()
    else:
        st.caption("隔離されたファイルはありません。")

    st.divider()
    with st.expander("🔧 保守モードへ切替（端末メンテナンス用）", expanded=False):
        st.caption(
            "専用端末画面を終了し、保守管理者（cg-admin）のログイン画面へ切り替えます。"
            "オフライン更新や承認 USB の追加登録を行うときに使用してください。"
        )
        priv_ok = is_privd_available()
        if not priv_ok:
            st.caption("※専用端末モード（Ubuntu 本番・評価機）の稼働中のみ利用できます。")
        _, m_col, _ = st.columns(NARROW_FIELD_COLUMNS)
        with m_col:
            with st.form("admin_maintenance_mode_form", clear_on_submit=False):
                maint_confirmed = st.checkbox(
                    "未保存の作業がないことを確認し、保守モードへ切り替えます",
                    key="maint_confirm_chk",
                )
                maint_pin = st.text_input(
                    "管理者 PIN 再確認（4〜6桁数字・必須）",
                    type="password",
                    max_chars=6,
                    autocomplete="off",
                    key="maint_admin_pin",
                )
                maint_submitted = st.form_submit_button(
                    "🔧 保守モードへ切り替える",
                    type="secondary",
                    disabled=not priv_ok,
                )
            if maint_submitted:
                if not maint_confirmed:
                    st.error("確認チェックを入れてから実行してください。")
                else:
                    res = execute_enter_maintenance(
                        admin_pin=normalize_pin_input(maint_pin),
                        auth_store=auth_store,
                        logger=logger,
                        current_user=current_user,
                    )
                    if res.ok:
                        st.success(res.message)
                    else:
                        st.error(res.message)

    st.divider()
    st.caption(format_app_version())
