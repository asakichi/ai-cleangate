"""AI CleanGate メイン業務画面（ドロップ初期画面・一覧・完了・ダウンロード準備）."""

from __future__ import annotations

import html
from typing import Any

import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger, ClockAnomalyError
from src.auth import AppSettings, AuthStore, AuthUser
from src.clock_guard import ClockStatus
from src.config import USB_OUTPUT_DIRNAME, find_usb_mounts
from src.network_status import NetworkStatus
from src.pipeline import (
    discard_pending_items,
    export_quarantined_to_usb_root,
    finalize_and_collect_downloads,
    finalize_and_export_to_usb,
    item_needs_attention,
    list_error_files,
)
from src.ui.helpers import (
    UPLOAD_TYPES,
    build_download_payload,
    container_align_kwargs,
    item_status,
    operator_kwargs,
    process_uploaded_files,
    select_target_usb,
    sort_items,
)
from src.ui.session import logout_and_lock
from src.ui_components import (
    render_clock_reminder_banner,
    render_complete_card,
    render_drop_hero,
    render_file_row_label,
    render_minimal_brand,
    render_network_warning_banner,
    render_operator_pill,
)


def render_top_bar(
    net_status: NetworkStatus,
    current_user: AuthUser | None,
    logger: AuditLogger,
    auth_store: AuthStore | None = None,
) -> None:
    """極薄トップバー（1段目: ブランド＋通信状態 / 2段目: ログインユーザー＋アカウント切替・設定）を描画する."""
    st.markdown(render_minimal_brand(is_isolated=net_status.is_isolated), unsafe_allow_html=True)

    if current_user is not None:
        u_info, u_actions = st.columns([5.4, 4.6], vertical_alignment="center")
        with u_info:
            st.markdown(
                f'<div class="cg-userbar-wrap">{render_operator_pill(current_user.display_name, current_user.role)}</div>',
                unsafe_allow_html=True,
            )
        with u_actions:
            with st.container(
                **container_align_kwargs(
                    horizontal=True,
                    horizontal_alignment="right",
                    vertical_alignment="center",
                )
            ):
                with st.popover(
                    "アカウント切替",
                    help="ログアウトまたは別ユーザーへの切替メニューを開きます",
                ):
                    other_users = (
                        [u for u in auth_store.list_active_users() if u.operator_id != current_user.operator_id]
                        if auth_store is not None
                        else []
                    )
                    if other_users:
                        st.caption("別ユーザーへ切替")
                        for other in other_users:
                            if st.button(
                                f"{other.display_name}（{other.operator_id} / {other.role_label}）",
                                key=f"switch_user_btn_{other.operator_id}",
                            ):
                                logout_and_lock(
                                    logger,
                                    action="LOGOUT",
                                    note=f"switch_account_to:{other.operator_id}",
                                    notice=f"{other.display_name}（{other.operator_id}）の PIN を入力してログインしてください。",
                                    preselect_user_id=other.operator_id,
                                )
                    else:
                        st.caption("他のユーザーは登録されていません。")
                    if st.button(
                        "ログアウト",
                        key="header_logout_btn",
                    ):
                        logout_and_lock(
                            logger,
                            action="LOGOUT",
                            note="header_logout_button",
                            notice="ログアウトしました。ユーザーを選択してログインしてください。",
                            preselect_user_id=None,
                        )
                if st.button(
                    "⚙️ 設定",
                    key="open_settings_btn",
                    help="設定を開く",
                ):
                    st.session_state["active_detail_id"] = None
                    st.session_state["settings_focus_clock"] = False
                    st.session_state["settings_focus_bcp"] = False
                    st.session_state["show_settings"] = True
                    st.rerun()

    st.markdown('<hr class="cg-min-divider">', unsafe_allow_html=True)

    if not net_status.is_isolated:
        st.markdown(render_network_warning_banner(net_status.reasons), unsafe_allow_html=True)


def render_clock_blocked_screen(current_user: AuthUser) -> None:
    """時刻異常検知中の業務処理一時停止カードを描画する."""
    with st.container(border=True):
        st.markdown("### 🕒 時刻確認が完了するまで業務処理を一時停止しています")
        st.write(
            "誤った日付で監査ログが記録されるのを防ぐため、ファイル投入・匿名化・保存処理を一時ブロックしています。"
        )
        if current_user.is_admin:
            if st.button(
                "🕒 時刻点検・校正を開く",
                type="primary",
                key="clock_block_open_settings_btn",
            ):
                st.session_state["active_detail_id"] = None
                st.session_state["settings_focus_clock"] = True
                st.session_state["show_settings"] = True
                st.rerun()
        else:
            st.info("管理者に連絡し、管理者アカウントでログインのうえ時刻を確認・校正してもらってください。")


def render_clock_reminder_bar(clock_status: ClockStatus) -> None:
    """30 日定期点検リマインド（管理者ログイン時）を描画する."""
    rem_l, rem_r = st.columns([6.0, 2.2], vertical_alignment="center")
    with rem_l:
        st.markdown(
            render_clock_reminder_banner(
                days_since=clock_status.days_since_last_check,
                last_check_iso=clock_status.last_check_or_adjust_iso,
            ),
            unsafe_allow_html=True,
        )
    with rem_r:
        with st.container(**container_align_kwargs(horizontal_alignment="right")):
            if st.button("🕒 時刻点検を開く", key="clock_reminder_open_btn"):
                st.session_state["active_detail_id"] = None
                st.session_state["settings_focus_clock"] = True
                st.session_state["show_settings"] = True
                st.rerun()


def render_initial_screen(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
) -> None:
    with st.container(border=True):
        st.markdown(render_drop_hero(), unsafe_allow_html=True)
        uploaded = st.file_uploader(
            "ファイルを選択",
            type=UPLOAD_TYPES,
            accept_multiple_files=True,
            key=f"dropzone_{st.session_state['uploader_nonce']}",
            label_visibility="collapsed",
        )
        st.markdown(
            '<div class="cg-ext-hint">txt / csv / docx / xlsx / pdf</div>',
            unsafe_allow_html=True,
        )
        if uploaded:
            process_uploaded_files(uploaded, anonymizer, logger, current_user, app_settings)


def render_list_screen(
    pending_items: list[dict[str, Any]],
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
) -> None:
    ordered = sort_items(pending_items)
    warn_count = sum(1 for it in ordered if item_needs_attention(it))

    with st.container(border=True):
        for idx, item in enumerate(ordered):
            item_id = item["item_id"]
            status = item_status(item)
            col_l, col_r = st.columns([6.8, 1.2], vertical_alignment="center")
            with col_l:
                conv_summary = str(item.get("conversion_summary") or "入力: UTF-8 / LF（変換なし）")
                converted = bool(item.get("encoding_converted") or item.get("newline_converted"))
                st.markdown(
                    render_file_row_label(
                        item["filename"],
                        status,
                        conv_summary,
                        converted=converted,
                    ),
                    unsafe_allow_html=True,
                )
            with col_r:
                with st.container(**container_align_kwargs(horizontal_alignment="right")):
                    if st.button("詳細", key=f"detail_btn_{item_id}"):
                        st.session_state[f"edit_{item_id}"] = item["anonymized_text"]
                        st.session_state[f"toggle_edit_{item_id}"] = False
                        st.session_state[f"qmemo_{item_id}"] = ""
                        st.session_state["show_settings"] = False
                        st.session_state["active_detail_id"] = item_id
                        st.rerun()
            if idx < len(ordered) - 1:
                st.markdown('<hr style="margin:6px 0;border:none;border-top:1px solid #F1F5F9;">', unsafe_allow_html=True)

        st.markdown('<hr style="margin:14px 0 16px 0;border:none;border-top:1px solid #E2E8F0;">', unsafe_allow_html=True)

        usb_mounts = find_usb_mounts()

        if warn_count > 0:
            st.markdown(
                f'<div class="cg-guide-warn">⚠️ 要確認（{warn_count}件）の「詳細」を確認してください</div>',
                unsafe_allow_html=True,
            )
            with st.container(**container_align_kwargs(horizontal_alignment="center")):
                st.button(
                    f"USB に保存（{len(ordered)}件）",
                    type="primary",
                    disabled=True,
                )
        elif usb_mounts:
            target_usb = select_target_usb(
                USB_OUTPUT_DIRNAME,
                key="target_usb_select",
                select_label="保存先 USB",
                show_single_caption=False,
                usb_mounts=usb_mounts,
            )
            assert target_usb is not None

            with st.container(**container_align_kwargs(horizontal_alignment="center")):
                if st.button(
                    f"USB に保存（{len(ordered)}件）",
                    type="primary",
                    key="save_to_usb_btn",
                ):
                    try:
                        summary = finalize_and_export_to_usb(
                            target_usb,
                            logger,
                            local_dict_source=anonymizer.dictionary,
                            delete_usb_source=bool(app_settings.delete_usb_source),
                            **operator_kwargs(current_user),
                        )
                        usb_label = target_usb.name or "USB"
                        st.session_state["completed_info"] = {
                            "count": summary.exported_count,
                            "dest_label": f"USB（{usb_label}）/ {USB_OUTPUT_DIRNAME}",
                            "deleted_src": summary.deleted_source_count,
                        }
                        st.rerun()
                    except (OSError, ClockAnomalyError) as exc:
                        st.error(f"USB への保存に失敗しました: {exc}")

            usb_label = target_usb.name or "USB"
            st.markdown(
                f'<div class="cg-dest-note">保存先：{html.escape(usb_label)} / {USB_OUTPUT_DIRNAME}</div>',
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                '<div class="cg-dest-note" style="margin-bottom:10px;">USB を接続してください</div>',
                unsafe_allow_html=True,
            )
            with st.container(**container_align_kwargs(horizontal_alignment="center")):
                if st.button("USB を再検出", type="primary", key="rescan_usb_btn"):
                    st.rerun()
                if st.button(
                    f"このPCにダウンロード（{len(ordered)}件）",
                    key="fallback_download_btn",
                ):
                    try:
                        files = finalize_and_collect_downloads(
                            logger,
                            local_dict_source=anonymizer.dictionary,
                            **operator_kwargs(current_user),
                        )
                    except ClockAnomalyError as exc:
                        st.error(str(exc))
                        st.rerun()
                        return
                    dl_name, dl_bytes, mime = build_download_payload(files)
                    st.session_state["pending_download"] = {
                        "name": dl_name,
                        "bytes": dl_bytes,
                        "mime": mime,
                        "count": len(files),
                    }
                    st.rerun()

        st.write("")
        with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
            if st.button("＋ ファイルを追加", key="toggle_add_more"):
                st.session_state["show_add_uploader"] = not st.session_state.get("show_add_uploader", False)
                st.rerun()
            if st.button("やり直す", key="discard_all_btn"):
                try:
                    discard_pending_items(
                        logger=logger,
                        reason="operator_discard_all",
                        **operator_kwargs(current_user),
                    )
                except ClockAnomalyError as exc:
                    st.error(str(exc))
                    st.rerun()
                    return
                st.session_state["show_add_uploader"] = False
                st.rerun()

        if st.session_state.get("show_add_uploader", False):
            more_files = st.file_uploader(
                "追加するファイルを選択",
                type=UPLOAD_TYPES,
                accept_multiple_files=True,
                key=f"add_more_{st.session_state['uploader_nonce']}",
                label_visibility="collapsed",
            )
            if more_files:
                process_uploaded_files(more_files, anonymizer, logger, current_user, app_settings)


def render_complete_screen(info: dict[str, Any], logger: AuditLogger) -> None:
    with st.container(border=True):
        st.markdown(
            render_complete_card(
                exported_count=int(info["count"]),
                dest_label=str(info["dest_label"]),
                deleted_src=int(info.get("deleted_src", 0)),
            ),
            unsafe_allow_html=True,
        )
        with st.container(**container_align_kwargs(horizontal_alignment="center")):
            if st.button(
                "終了してログアウト（次のユーザーへ）",
                type="primary",
                key="complete_logout_btn",
            ):
                logout_and_lock(
                    logger,
                    action="LOGOUT",
                    note="complete_screen_lock",
                    notice="作業を終了してログアウトしました。次のユーザーはログインしてください。",
                )
            if st.button("続けて別のファイルを処理する", key="next_work_btn"):
                st.session_state.pop("completed_info", None)
                st.rerun()

    err_files = list_error_files()
    usb_mounts = find_usb_mounts()
    if err_files and usb_mounts:
        st.write("")
        with st.container(**container_align_kwargs(horizontal_alignment="center")):
            if st.button(
                f"隔離ファイル（{len(err_files)}件）を USB へ書き出す",
                key="done_export_err",
            ):
                try:
                    cnt, dest = export_quarantined_to_usb_root(usb_mounts[0])
                    st.success(f"{cnt} 件を {dest.name} へ書き出しました。")
                except OSError as exc:
                    st.error(f"書き出しに失敗しました: {exc}")


def render_download_ready_screen(dl_info: dict[str, Any], logger: AuditLogger) -> None:
    with st.container(border=True):
        st.markdown(
            render_complete_card(
                exported_count=int(dl_info["count"]),
                dest_label="ダウンロード準備完了",
                title="準備できました",
            ),
            unsafe_allow_html=True,
        )
        with st.container(**container_align_kwargs(horizontal_alignment="center")):
            st.download_button(
                label=f"ファイルを保存する（{dl_info['name']}）",
                data=dl_info["bytes"],
                file_name=dl_info["name"],
                mime=dl_info["mime"],
                type="primary",
                key="actual_download_btn",
            )
        st.write("")
        with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
            if st.button(
                "終了してログアウト（次のユーザーへ）",
                type="primary",
                key="dl_logout_btn",
            ):
                logout_and_lock(
                    logger,
                    action="LOGOUT",
                    note="download_screen_lock",
                    notice="作業を終了してログアウトしました。次のユーザーはログインしてください。",
                )
            if st.button("続けて別のファイルを処理する", key="next_after_dl_btn"):
                st.session_state.pop("pending_download", None)
                st.rerun()
