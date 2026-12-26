"""AI CleanGate 設定ウィンドウ（モーダル：ロール別にタブ・機能を厳格分離）."""

from __future__ import annotations

import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger
from src.auth import AppSettings, AuthStore, AuthUser
from src.clock_guard import ClockGuard, ClockStatus
from src.network_status import NetworkStatus
from src.ui.session import close_settings_dialog, dialog_kwargs, logout_and_lock
from src.ui.settings_tabs.audit_tab import render_audit_log_tab
from src.ui.settings_tabs.bcp_tab import render_bcp_backup_tab
from src.ui.settings_tabs.clock_tab import render_clock_settings_tab
from src.ui.settings_tabs.dictionary_tab import render_dictionary_settings_tab
from src.ui.settings_tabs.options_tab import render_admin_options_tab
from src.ui.settings_tabs.users_tab import render_user_management_tab
from src.ui_components import render_role_comparison_html


@st.dialog("⚙️ 設定", **dialog_kwargs(close_settings_dialog))
def show_settings_dialog(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    auth_store: AuthStore,
    clock_guard: ClockGuard,
    clock_status: ClockStatus,
    net_status: NetworkStatus,
    current_user: AuthUser,
    app_settings: AppSettings,
) -> None:
    if current_user.is_admin:
        focus_clock = bool(st.session_state.get("settings_focus_clock")) or (not clock_status.ok)
        focus_bcp = bool(st.session_state.get("settings_focus_bcp")) and (not focus_clock)
        if focus_clock:
            tab_clock, tab_dict, tab_users, tab_opt, tab_log, tab_bcp = st.tabs(
                ["時刻点検・校正", "地元辞書", "ユーザー管理", "詳細オプション", "監査ログ", "BCP バックアップ"]
            )
        elif focus_bcp:
            tab_bcp, tab_dict, tab_users, tab_opt, tab_log, tab_clock = st.tabs(
                ["BCP バックアップ", "地元辞書", "ユーザー管理", "詳細オプション", "監査ログ", "時刻点検・校正"]
            )
        else:
            tab_dict, tab_users, tab_opt, tab_log, tab_clock, tab_bcp = st.tabs(
                ["地元辞書", "ユーザー管理", "詳細オプション", "監査ログ", "時刻点検・校正", "BCP バックアップ"]
            )
        with tab_clock:
            render_clock_settings_tab(clock_guard, clock_status, auth_store, current_user)
        with tab_dict:
            render_dictionary_settings_tab(
                anonymizer,
                logger,
                current_user,
                auth_store=auth_store,
                clock_blocked=not clock_status.ok,
            )
        with tab_users:
            render_user_management_tab(auth_store, logger, current_user)
        with tab_opt:
            render_admin_options_tab(
                auth_store,
                logger,
                net_status,
                current_user,
                app_settings,
                clock_blocked=not clock_status.ok,
            )
        with tab_log:
            render_audit_log_tab(logger, current_user)
        with tab_bcp:
            render_bcp_backup_tab(
                logger,
                auth_store,
                current_user,
                clock_blocked=not clock_status.ok,
            )
    else:
        st.caption(
            "一般ユーザー権限では「地元辞書」の語句編集のみ行えます。"
            "ユーザー管理・動作設定・監査ログ・辞書持出・時刻校正・バックアップは管理者アカウントへ切り替えて操作してください。"
        )
        with st.expander("管理者との役割・権限の違いを見る", expanded=False):
            st.markdown(render_role_comparison_html(highlight_role="operator"), unsafe_allow_html=True)
        if st.button(
            "ログアウトして管理者など別ユーザーへ切替",
            key="settings_switch_account_btn",
            use_container_width=True,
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
            clock_blocked=not clock_status.ok,
        )
