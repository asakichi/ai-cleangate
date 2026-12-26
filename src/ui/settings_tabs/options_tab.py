"""設定モーダル：詳細オプションタブ（管理者専用：通信状態・動作設定・隔離ファイル管理）."""

from __future__ import annotations

import html

import streamlit as st

from src.audit_log import AuditLogger, ClockAnomalyError
from src.auth import AppSettings, AuthStore, AuthUser, has_permission
from src.config import (
    APP_VERSION,
    IDLE_TIMEOUT_MAX_MINUTES,
    IDLE_TIMEOUT_MIN_MINUTES,
    find_usb_mounts,
    get_build_timestamp,
)
from src.network_status import NetworkStatus
from src.pipeline import clear_error_files, export_quarantined_to_usb_root, list_error_files
from src.ui.helpers import NARROW_FIELD_COLUMNS, operator_kwargs, render_chips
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

    st.markdown("**現在の通信状態**")
    st.markdown(render_network_badge(net_status.is_isolated), unsafe_allow_html=True)
    if net_status.is_isolated:
        st.caption("インターネットおよび社内ネットワークから遮断された安全な状態です。")
    else:
        detail_msg = " ／ ".join(net_status.reasons) if net_status.reasons else "通信可能なネットワークを検出しました"
        st.markdown(
            f'<div style="color:#DC2626;font-size:0.88rem;font-weight:700;margin-top:6px;">'
            f"外部と通信できる状態です（{html.escape(detail_msg)}）</div>",
            unsafe_allow_html=True,
        )
    st.divider()

    _, opt_col, _ = st.columns(NARROW_FIELD_COLUMNS)
    with opt_col:
        with st.form("admin_settings_form"):
            idle_min = st.slider(
                "無操作自動ロック時間（分）",
                min_value=IDLE_TIMEOUT_MIN_MINUTES,
                max_value=IDLE_TIMEOUT_MAX_MINUTES,
                value=int(app_settings.idle_timeout_minutes),
                step=1,
                help="画面操作がない状態が続いたときに自動でロックするまでの時間です（既定：3分）。",
            )
            threshold = st.slider(
                "AI 検出感度（低いほど厳格）",
                min_value=0.10,
                max_value=0.95,
                value=float(app_settings.score_threshold),
                step=0.05,
            )
            del_src = st.toggle(
                "保存後、USB 内の元ファイルを自動削除する（既定：OFF）",
                value=bool(app_settings.delete_usb_source),
                help="ON にすると、接続中の USB 内からファイル名と内容（SHA-256）が完全一致する元ファイルを自動で消去します。",
            )
            if st.form_submit_button(
                "設定を保存",
                type="primary",
                disabled=clock_blocked,
                use_container_width=True,
            ):
                try:
                    logger.assert_clock_safe(**operator_kwargs(current_user))
                    saved = auth_store.update_settings(
                        idle_timeout_minutes=int(idle_min),
                        score_threshold=float(threshold),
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
        _, ec1, ec2, _ = st.columns([2.6, 2.4, 2.4, 2.6])
        with ec1:
            if st.button(
                "USB へ書き出す",
                disabled=not bool(usb_mounts),
                use_container_width=True,
                key="settings_export_err",
            ):
                try:
                    cnt, dest = export_quarantined_to_usb_root(usb_mounts[0])
                    st.success(f"{cnt} 件を {dest.name} へ書き出しました。")
                except OSError as exc:
                    st.error(f"書き出しに失敗しました: {exc}")
        with ec2:
            if st.button("端末内を消去", use_container_width=True, key="settings_clear_err"):
                clear_error_files()
                st.rerun()
    else:
        st.caption("隔離されたファイルはありません。")

    st.divider()
    st.caption(f"Version: {APP_VERSION} ｜ Build: {get_build_timestamp()} ｜ Output: UTF-8 (LF)")
