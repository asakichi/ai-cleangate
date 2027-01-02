"""複数画面で共通利用する UI フローコンポーネント（確認ボックス・PIN入力・BCP復元フロー）."""

from __future__ import annotations

import html
import sqlite3
from typing import Literal

import streamlit as st

from src.audit_log import ClockAnomalyError
from src.auth import AuthUser
from src.bcp_backup import (
    BcpInspectResult,
    discover_usb_bcp_backups,
    inspect_bcp_backup,
    restore_bcp_backup,
)
from src.config import USB_BACKUP_EXPORT_DIRNAME
from src.ui.helpers import (
    container_align_kwargs,
    normalize_id_input,
    normalize_pin_input,
    render_bcp_inspect_preview,
)
from src.ui.session import rerun_app, reset_runtime_after_bcp_restore


def render_confirm_action_box(
    title_text: str,
    body_text: str,
    *,
    cancel_label: str = "やめる",
    confirm_label: str = "はい、実行する",
    cancel_key: str,
    confirm_key: str,
) -> Literal["cancel", "confirm", ""]:
    """2 段階確認ボックス（安全側やめる primary ボタン＋実行ボタン）を共通描画する."""
    st.markdown(
        '<div class="cg-confirm-box">'
        f"<strong>⚠️ {html.escape(title_text)}</strong><br>"
        f"{html.escape(body_text)}"
        "</div>",
        unsafe_allow_html=True,
    )
    with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
        if st.button(cancel_label, type="primary", key=cancel_key):
            return "cancel"
        if st.button(confirm_label, key=confirm_key):
            return "confirm"
    return ""


def admin_pin_reauth_input(
    label: str = "管理者 PIN 再確認（4〜6桁数字・必須）",
    *,
    key: str | None = None,
) -> str:
    """管理者 PIN 再認証用の共通パスワード入力ウィジェット."""
    if key is not None:
        return st.text_input(
            label,
            type="password",
            max_chars=6,
            autocomplete="off",
            key=key,
        )
    return st.text_input(
        label,
        type="password",
        max_chars=6,
        autocomplete="off",
    )


def render_bcp_restore_flow(
    *,
    is_initial_setup: bool,
    current_user: AuthUser | None = None,
    clock_blocked: bool = False,
) -> None:
    """初期セットアップ画面・管理設定タブ共通の暗号化 BCP バックアップ事前検証＆復元フロー."""
    usb_backups = discover_usb_bcp_backups()
    if not usb_backups:
        if is_initial_setup:
            st.info(f"USB メモリ（{USB_BACKUP_EXPORT_DIRNAME} フォルダ等）を接続してください。")
            if st.button("USB を再検出", key="init_bcp_rescan_btn"):
                st.rerun()
        else:
            st.caption(f"USB（{USB_BACKUP_EXPORT_DIRNAME} 等）にバックアップファイル（.cgbackup）が見つかりません。")
        return

    if is_initial_setup:
        select_key = "init_bcp_select"
        inspect_state_key = "init_bcp_inspect"
        verified_pw_key = "_init_verified_bcp_passphrase"
        verified_path_key = "_init_verified_bcp_path"
        inspect_form_key = "init_bcp_inspect_form"
        restore_form_key = "init_bcp_restore_form"
        clear_on_submit = False
        inspect_pw_label = "バックアップ用パスワード（事前確認・必須）"
        inspect_btn_label = "① バックアップの中身を確認する"
        restore_pw_label = "バックアップ用パスワード（必須）"
        restore_btn_label = "② バックアップから復元して開始する"
        restore_btn_type: Literal["primary", "secondary"] = "primary"
        compact_policy = True
    else:
        select_key = "bcp_restore_file_select"
        inspect_state_key = "bcp_inspect_result"
        verified_pw_key = "_verified_bcp_passphrase"
        verified_path_key = "_verified_bcp_path"
        inspect_form_key = "admin_bcp_inspect_form"
        restore_form_key = "admin_bcp_restore_form"
        clear_on_submit = True
        inspect_pw_label = "復号パスワード（事前確認用・必須）"
        inspect_btn_label = "① バックアップの中身を事前確認する"
        restore_pw_label = "復号パスワード（必須）"
        restore_btn_label = "② バックアップから復元を実行する"
        restore_btn_type = "secondary"
        compact_policy = False

    picked_bcp = st.selectbox(
        "復元するバックアップ（.cgbackup）",
        options=usb_backups,
        format_func=lambda p: f"{p.parent.name}/{p.name}",
        key=select_key,
    )
    if st.session_state.get(verified_path_key) != str(picked_bcp):
        st.session_state.pop(verified_pw_key, None)
        st.session_state.pop(verified_path_key, None)

    with st.form(inspect_form_key, clear_on_submit=clear_on_submit):
        insp_pass = st.text_input(inspect_pw_label, type="password", autocomplete="off")
        if st.form_submit_button(inspect_btn_label):
            insp_res = inspect_bcp_backup(picked_bcp, insp_pass)
            st.session_state[inspect_state_key] = insp_res
            if insp_res.ok:
                st.session_state[verified_pw_key] = insp_pass
                st.session_state[verified_path_key] = str(picked_bcp)
            else:
                st.session_state.pop(verified_pw_key, None)
                st.session_state.pop(verified_path_key, None)

    cached_insp: BcpInspectResult | None = st.session_state.get(inspect_state_key)
    admin_options = render_bcp_inspect_preview(
        cached_insp,
        picked_bcp,
        compact_policy_notice=compact_policy,
    )

    verified_pw = (
        st.session_state.get(verified_pw_key, "")
        if st.session_state.get(verified_path_key) == str(picked_bcp)
        else ""
    )

    with st.form(restore_form_key, clear_on_submit=clear_on_submit):
        if verified_pw:
            st.caption("✓ ①で確認済みのパスワードを使用します。")
            rst_pass_input = ""
        else:
            rst_pass_input = st.text_input(restore_pw_label, type="password", autocomplete="off")

        rst_admin_id = ""
        rst_confirm = True
        if is_initial_setup:
            if admin_options:
                admin_label_map = {aid: f"{aname}（{aid}）" for aid, aname in admin_options}
                rst_admin_id = st.selectbox(
                    "バックアップ内 管理者アカウント",
                    options=[aid for aid, _ in admin_options],
                    format_func=lambda aid: admin_label_map.get(aid, aid),
                )
            else:
                rst_admin_id = st.text_input("バックアップ内 管理者 ID（必須）", placeholder="例：admin01")
            rst_pin = admin_pin_reauth_input("バックアップ内 管理者 PIN（4〜6桁数字・必須）")
            rst_sub = st.form_submit_button(restore_btn_label, type=restore_btn_type)
        else:
            rst_pin = admin_pin_reauth_input("管理者 PIN 再確認（4〜6桁数字・必須）")
            rst_confirm = st.checkbox(
                "現在のデータを自動退避したうえで、このバックアップから復元することに同意します",
                value=False,
            )
            rst_sub = st.form_submit_button(
                restore_btn_label,
                disabled=clock_blocked,
            )

    if not rst_sub:
        return
    if not is_initial_setup and not rst_confirm:
        st.error("復元実行の同意チェックを入れてください。")
        return

    effective_pw = rst_pass_input if rst_pass_input else verified_pw
    try:
        if is_initial_setup:
            res = restore_bcp_backup(
                picked_bcp,
                effective_pw,
                admin_operator_id=normalize_id_input(rst_admin_id),
                admin_pin=normalize_pin_input(rst_pin),
                is_initial_setup=True,
            )
            notice_suffix = "復元された管理者アカウントでログインしてください。"
        else:
            if current_user is None:
                st.error("管理者セッションが確認できません。")
                return
            res = restore_bcp_backup(
                picked_bcp,
                effective_pw,
                admin_operator_id=current_user.operator_id,
                admin_pin=normalize_pin_input(rst_pin),
                is_initial_setup=False,
                operator_role=current_user.role,
            )
            notice_suffix = "復元後のデータで再度ログインしてください。"

        if res.ok:
            reset_runtime_after_bcp_restore(notice=f"{res.message} {notice_suffix}")
            rerun_app()
        else:
            st.error(res.message)
    except (PermissionError, ClockAnomalyError, OSError, sqlite3.Error, ValueError) as exc:
        st.error(str(exc))
