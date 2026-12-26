"""設定モーダル：BCP バックアップタブ（管理者専用：暗号化バックアップ作成・事前検証・復元）."""

from __future__ import annotations

import sqlite3

import streamlit as st

from src.audit_log import AuditLogger, ClockAnomalyError
from src.auth import AuthStore, AuthUser, has_permission
from src.bcp_backup import (
    BcpInspectResult,
    create_bcp_backup,
    discover_usb_bcp_backups,
    inspect_bcp_backup,
    restore_bcp_backup,
)
from src.config import MIN_PASSPHRASE_LENGTH, USB_BACKUP_EXPORT_DIRNAME
from src.ui.helpers import (
    NARROW_FIELD_COLUMNS,
    operator_kwargs,
    render_bcp_inspect_preview,
    select_target_usb,
)
from src.ui.session import rerun_app, reset_runtime_after_bcp_restore
from src.ui_components import render_sensitive_export_warning


def render_bcp_backup_tab(
    logger: AuditLogger,
    auth_store: AuthStore,
    current_user: AuthUser,
    *,
    clock_blocked: bool = False,
) -> None:
    """管理者専用：故障 BCP・5 年後リプレイス用 暗号化バックアップ作成／復元（audit_and_auth_spec.md §8.5）."""
    if not has_permission(current_user.role, "manage_backup"):
        st.error("BCP バックアップおよび復元は管理者のみ実行できます。")
        return

    bcp_flash = st.session_state.pop("bcp_flash_success", None)
    if bcp_flash:
        st.success(str(bcp_flash))

    st.markdown(
        render_sensitive_export_warning(
            "バックアップ用パスフレーズ厳重保管のお願い",
            f"バックアップはパスフレーズ（{MIN_PASSPHRASE_LENGTH}文字以上）で暗号化されます。"
            "パスフレーズを紛失すると一切復元できないため、USB 媒体とは別に金庫等でオフライン保管してください。",
        ),
        unsafe_allow_html=True,
    )

    # 1. バックアップ作成
    st.markdown(f"**① まるごと暗号化バックアップを作成（USB / {USB_BACKUP_EXPORT_DIRNAME}）**")
    if clock_blocked:
        st.error("時刻異常を検知中のため、バックアップ作成は一時停止しています。")

    _, exp_col, _ = st.columns(NARROW_FIELD_COLUMNS)
    with exp_col:
        target_usb = select_target_usb(
            USB_BACKUP_EXPORT_DIRNAME,
            key="bcp_export_usb_select",
            empty_caption="書き込み可能な USB メモリを接続すると暗号化バックアップを書き出せます。",
        )

        with st.form("admin_bcp_export_form", clear_on_submit=True):
            bcp_pass1 = st.text_input(
                f"バックアップ用パスフレーズ（{MIN_PASSPHRASE_LENGTH}文字以上）",
                type="password",
                autocomplete="off",
            )
            bcp_pass2 = st.text_input("パスフレーズ（確認）", type="password", autocomplete="off")
            bcp_pin = st.text_input(
                "管理者 PIN 再認証（4〜6桁数字・必須）",
                type="password",
                max_chars=6,
                autocomplete="off",
            )
            bcp_exp_sub = st.form_submit_button(
                f"暗号化バックアップを USB（{USB_BACKUP_EXPORT_DIRNAME}）へ作成",
                type="primary",
                disabled=clock_blocked or (target_usb is None),
                use_container_width=True,
            )

        if bcp_exp_sub and target_usb is not None:
            if bcp_pass1 != bcp_pass2:
                st.error("確認用パスフレーズが一致しません。")
            else:
                try:
                    res = create_bcp_backup(
                        target_usb,
                        logger,
                        auth_store,
                        passphrase=bcp_pass1,
                        admin_pin=bcp_pin,
                        **operator_kwargs(current_user),
                    )
                    if res.ok:
                        st.session_state["settings_focus_bcp"] = True
                        st.session_state["bcp_flash_success"] = (
                            f"{res.message}（監査ログ {res.audit_rows_count} 件・辞書 {res.dictionary_terms_count} 語・"
                            f"SHA-256: {res.archive_sha256[:16]}…）"
                        )
                        st.rerun()
                    else:
                        st.error(res.message)
                except (PermissionError, ClockAnomalyError, OSError, sqlite3.Error, ValueError) as exc:
                    st.error(str(exc))

    # 2. バックアップ検証・復元
    st.divider()
    st.markdown("**② 暗号化バックアップの検証・復元（既存 DB を自動退避して適用）**")
    if clock_blocked:
        st.error("時刻異常を検知中のため、バックアップ復元は一時停止しています（先に時刻点検・校正を完了してください）。")
    st.caption(
        "※復元先端末に既存の保持ポリシー設定（config/plan_policy.json）がある場合は上書きせず保護します。"
        "復元完了後は安全のため再ログイン画面へ戻ります。"
    )

    usb_backups = discover_usb_bcp_backups()
    if not usb_backups:
        st.caption(f"USB（{USB_BACKUP_EXPORT_DIRNAME} 等）に .cgbackup ファイルが見つかりません。")
        return

    _, rst_col, _ = st.columns(NARROW_FIELD_COLUMNS)
    with rst_col:
        picked_bcp = st.selectbox(
            "復元対象バックアップ（.cgbackup）",
            options=usb_backups,
            format_func=lambda p: f"{p.parent.name}/{p.name}",
            key="bcp_restore_file_select",
        )

        with st.form("admin_bcp_inspect_form", clear_on_submit=True):
            chk_pass = st.text_input("復号パスフレーズ（事前検証用）", type="password", autocomplete="off")
            if st.form_submit_button("① バックアップの整合性を事前検証（プレビュー）", use_container_width=True):
                insp = inspect_bcp_backup(picked_bcp, chk_pass)
                st.session_state["bcp_inspect_result"] = insp

        insp_cached: BcpInspectResult | None = st.session_state.get("bcp_inspect_result")
        render_bcp_inspect_preview(insp_cached, picked_bcp, compact_policy_notice=False)

        with st.form("admin_bcp_restore_form", clear_on_submit=True):
            rst_pass = st.text_input("復号パスフレーズ（復元実行用）", type="password", autocomplete="off")
            rst_pin = st.text_input(
                "管理者 PIN 再認証（4〜6桁数字・必須）",
                type="password",
                max_chars=6,
                autocomplete="off",
            )
            rst_confirm = st.checkbox(
                "現在のローカル DB を自動退避したうえで、このバックアップから復元することに同意します",
                value=False,
            )
            rst_sub = st.form_submit_button(
                "② バックアップから復元を実行する",
                disabled=clock_blocked,
                use_container_width=True,
            )

        if rst_sub:
            if not rst_confirm:
                st.error("復元実行の同意チェックを入れてください。")
            else:
                try:
                    rst_res = restore_bcp_backup(
                        picked_bcp,
                        rst_pass,
                        admin_operator_id=current_user.operator_id,
                        admin_pin=rst_pin,
                        is_initial_setup=False,
                        operator_role=current_user.role,
                    )
                    if rst_res.ok:
                        reset_runtime_after_bcp_restore(
                            notice=f"{rst_res.message} 復元後のデータで再度ログインしてください。"
                        )
                        rerun_app()
                    else:
                        st.error(rst_res.message)
                except (PermissionError, ClockAnomalyError, OSError, sqlite3.Error, ValueError) as exc:
                    st.error(str(exc))
