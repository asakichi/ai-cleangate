"""AI CleanGate 地元辞書モーダル（全員共通）および管理・保守モーダル（管理者専用 6 タブ）."""

from __future__ import annotations

import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger
from src.auth import AppSettings, AuthStore, AuthUser
from src.clock_guard import ClockGuard, ClockStatus
from src.network_status import NetworkStatus
from src.ui.helpers import container_align_kwargs
from src.ui.session import close_admin_dialog, close_dict_dialog, dialog_kwargs, logout_and_lock
from src.ui.settings_tabs.audit_tab import render_audit_log_tab
from src.ui.settings_tabs.bcp_tab import render_bcp_backup_tab
from src.ui.settings_tabs.clock_tab import render_clock_settings_tab
from src.ui.settings_tabs.dictionary_tab import render_dictionary_settings_tab
from src.ui.settings_tabs.maintenance_tab import render_maintenance_tab
from src.ui.settings_tabs.options_tab import render_admin_options_tab
from src.ui.settings_tabs.users_tab import render_user_management_tab


@st.dialog("📖 地元辞書", **dialog_kwargs(close_dict_dialog))
def show_dictionary_dialog(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    auth_store: AuthStore,
    clock_status: ClockStatus,
    current_user: AuthUser,
) -> None:
    """全員共通：地元辞書の日常育成（管理者は下部に誤検出除外・辞書 USB 入出力も表示）."""
    if not current_user.is_admin:
        op_note_col, op_btn_col = st.columns([6.4, 3.6], vertical_alignment="center")
        with op_note_col:
            st.caption(
                "一般ユーザーでは地元辞書の語句編集ができます。"
                "ユーザー管理や端末保守は管理者アカウントへ切り替えてください。"
            )
        with op_btn_col:
            with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="right")):
                if st.button(
                    "管理者へ切替（ログアウト）",
                    key="settings_switch_account_btn",
                ):
                    logout_and_lock(
                        logger,
                        action="LOGOUT",
                        note="settings_switch_account",
                        notice="ログアウトしました。管理者など別のユーザーを選択してログインしてください。",
                        full_app_rerun=True,
                    )
        st.divider()

    render_dictionary_settings_tab(
        anonymizer,
        logger,
        current_user,
        auth_store=auth_store if current_user.is_admin else None,
        clock_blocked=not clock_status.ok,
    )


@st.dialog("⚙️ 管理・保守", **dialog_kwargs(close_admin_dialog))
def show_admin_dialog(
    logger: AuditLogger,
    auth_store: AuthStore,
    clock_guard: ClockGuard,
    clock_status: ClockStatus,
    net_status: NetworkStatus,
    current_user: AuthUser,
    app_settings: AppSettings,
) -> None:
    """管理者専用：ユーザー管理・動作設定・監査ログ・時計・バックアップ・端末保守（固定 6 タブ）."""
    if not current_user.is_admin:
        st.error("管理・保守メニューは管理者のみ利用できます。")
        return

    focus_clock = bool(st.session_state.get("settings_focus_clock")) or (not clock_status.ok)
    focus_bcp = bool(st.session_state.get("settings_focus_bcp")) and (not focus_clock)
    if focus_clock:
        st.info("👉 下の「時計の点検・合わせ」タブを開いて操作してください。")
    elif focus_bcp:
        st.info("👉 下の「バックアップと復元」タブを開いて確認してください。")

    # 空間記憶を守るため、タブの並び順は常に固定する
    tab_users, tab_opt, tab_log, tab_clock, tab_bcp, tab_maint = st.tabs(
        [
            "ユーザー管理",
            "動作設定・隔離",
            "操作の記録（監査ログ）",
            "時計の点検・合わせ",
            "バックアップと復元",
            "端末保守",
        ]
    )
    with tab_users:
        render_user_management_tab(auth_store, logger, current_user)
    with tab_opt:
        render_admin_options_tab(
            auth_store,
            logger,
            current_user,
            app_settings,
            clock_blocked=not clock_status.ok,
        )
    with tab_log:
        render_audit_log_tab(logger, current_user)
    with tab_clock:
        render_clock_settings_tab(clock_guard, clock_status, auth_store, current_user)
    with tab_bcp:
        render_bcp_backup_tab(
            logger,
            auth_store,
            current_user,
            clock_blocked=not clock_status.ok,
        )
    with tab_maint:
        render_maintenance_tab(auth_store, logger, net_status, current_user)
