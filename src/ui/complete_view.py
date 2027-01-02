"""保存完了画面・隔離ファイル USB 書き出しビュー."""

from __future__ import annotations

from typing import Any

import streamlit as st

from src.audit_log import AuditLogger
from src.auth import AuthUser
from src.config import USB_ERROR_DIRNAME, find_usb_mounts
from src.pipeline import export_quarantined_to_usb_root, list_error_files
from src.priv_helper import is_privd_available
from src.ui.helpers import container_align_kwargs, select_target_usb
from src.ui.session import logout_and_lock
from src.ui.usb_picker_view import render_usb_eject_buttons, render_usb_eject_flash
from src.ui_components import render_complete_card


def render_complete_screen(
    info: dict[str, Any],
    logger: AuditLogger,
    current_user: AuthUser | None = None,
) -> None:
    """USB 保存完了カード・安全取り外し・ログアウト／継続・隔離ファイル出力を描画する."""
    render_usb_eject_flash()

    usb_mounts = find_usb_mounts(require_writable=False)
    with st.container(border=True):
        st.markdown(
            render_complete_card(
                exported_count=int(info["count"]),
                dest_label=str(info["dest_label"]),
                deleted_src=int(info.get("deleted_src", 0)),
                show_usb_eject_hint=True,
                use_app_eject_button=is_privd_available(),
            ),
            unsafe_allow_html=True,
        )
        with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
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
            render_usb_eject_buttons(usb_mounts, logger, current_user, key_prefix="complete")
            if st.button("続けて別のファイルを処理する", key="next_work_btn"):
                st.session_state.pop("completed_info", None)
                st.rerun()

    err_files = list_error_files()
    writable_usb_mounts = find_usb_mounts(require_writable=True)
    if err_files and writable_usb_mounts:
        st.write("")
        target_usb = select_target_usb(
            USB_ERROR_DIRNAME,
            key="done_err_usb_select",
            select_label="隔離ファイルの書き出し先 USB",
            show_single_caption=False,
            usb_mounts=writable_usb_mounts,
        )
        if target_usb is not None:
            with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
                if st.button(
                    f"隔離ファイル（{len(err_files)}件）を USB へ書き出す",
                    key="done_export_err",
                ):
                    try:
                        cnt, dest = export_quarantined_to_usb_root(target_usb)
                        st.success(f"{cnt} 件を {dest.name} へ書き出しました。")
                    except OSError as exc:
                        st.error(f"書き出しに失敗しました: {exc}")
