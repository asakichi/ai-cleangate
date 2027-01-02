"""管理・保守モーダル：端末保守タブ（管理者専用：通信状態・保守モード切替・バージョン確認）."""

from __future__ import annotations

import html

import streamlit as st

from src.audit_log import AuditLogger
from src.auth import AuthStore, AuthUser, has_permission
from src.config import format_app_version
from src.network_status import NetworkStatus
from src.priv_helper import execute_enter_maintenance, is_privd_available
from src.ui.helpers import NARROW_FIELD_COLUMNS, normalize_pin_input
from src.ui_components import render_network_badge


def render_maintenance_tab(
    auth_store: AuthStore,
    logger: AuditLogger,
    net_status: NetworkStatus,
    current_user: AuthUser,
) -> None:
    """管理者専用：端末の通信状態・キオスク保守モード切替・バージョン確認."""
    if not has_permission(current_user.role, "manage_maintenance"):
        st.error("端末保守は管理者のみ実行できます。")
        return

    # 1. 端末の通信状態・稼働情報
    st.markdown("**① 端末の状態・バージョン情報**")
    st.markdown(render_network_badge(net_status.is_isolated), unsafe_allow_html=True)
    if not net_status.is_isolated:
        detail_msg = " ／ ".join(net_status.reasons) if net_status.reasons else "通信可能なネットワークを検出しました"
        st.markdown(
            f'<div class="cg-net-inline-danger">'
            f"外部と通信できる状態です（{html.escape(detail_msg)}）</div>",
            unsafe_allow_html=True,
        )
    else:
        st.caption("外部ネットワークとの通信は遮断された状態です。")

    priv_ok = is_privd_available()
    mode_label = "専用端末モード（特権ヘルパー稼働中）" if priv_ok else "通常デスクトップ／開発モード"
    st.caption(f"稼働モード：{mode_label} ／ {format_app_version()}")

    # 2. 保守モードへ切替（cg-admin メンテナンス）
    st.divider()
    st.markdown("**② 保守モードへ切替（端末メンテナンス用）**")
    st.caption(
        "専用端末画面を終了し、保守管理者（cg-admin）のログイン画面へ切り替えます。"
        "オフライン更新や承認 USB の追加登録を行うときに使用してください。"
    )
    _, m_col, _ = st.columns(NARROW_FIELD_COLUMNS)
    with m_col:
        if not priv_ok:
            st.info("専用端末モード（Ubuntu 本番・評価機）の稼働中のみ利用できます。現在のモードでは入力・実行が無効です。")
        with st.form("admin_maintenance_mode_form", clear_on_submit=False):
            maint_confirmed = st.checkbox(
                "未保存の作業がないことを確認し、保守モードへ切り替えます",
                key="maint_confirm_chk",
                disabled=not priv_ok,
            )
            maint_pin = st.text_input(
                "管理者 PIN 再確認（4〜6桁数字・必須）",
                type="password",
                max_chars=6,
                autocomplete="off",
                key="maint_admin_pin",
                disabled=not priv_ok,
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
