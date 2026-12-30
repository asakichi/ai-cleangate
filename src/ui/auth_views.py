"""AI CleanGate 認証・初回セットアップ・前担当者未保存作業ガード画面."""

from __future__ import annotations

import html
import sqlite3
import time
from typing import Any

import streamlit as st

from src.audit_log import AuditLogger, ClockAnomalyError
from src.auth import AuthStore, AuthUser
from src.bcp_backup import (
    BcpInspectResult,
    discover_usb_bcp_backups,
    inspect_bcp_backup,
    restore_bcp_backup,
)
from src.config import USB_BACKUP_EXPORT_DIRNAME
from src.pipeline import discard_pending_items
from src.ui.helpers import (
    container_align_kwargs,
    normalize_id_input,
    normalize_pin_input,
    operator_kwargs,
    render_bcp_inspect_preview,
)
from src.ui.session import logout_and_lock, rerun_app, reset_runtime_after_bcp_restore
from src.ui_components import render_auth_hero, render_pending_owner_guard_card


def render_initial_setup_screen(auth_store: AuthStore, logger: AuditLogger) -> None:
    with st.container(border=True):
        st.markdown(
            render_auth_hero(
                "初回セットアップ（管理者登録 / バックアップ復元）",
                "新規に管理者を登録するか、故障代替機・端末移行時は USB の暗号化バックアップから復元できます。",
            ),
            unsafe_allow_html=True,
        )
        tab_new, tab_restore = st.tabs(["新規に管理者を登録", "📦 バックアップから復元（代替機・移行）"])

        with tab_new:
            with st.form("initial_admin_setup_form"):
                admin_id = st.text_input("管理者 ID（半角英数字）", placeholder="例：admin01")
                admin_name = st.text_input("管理者氏名", placeholder="例：管理 太郎")
                c1, c2 = st.columns(2)
                with c1:
                    pin1 = st.text_input("初期 PIN（4〜6桁数字）", type="password", max_chars=6, autocomplete="off")
                with c2:
                    pin2 = st.text_input("初期 PIN（確認）", type="password", max_chars=6, autocomplete="off")
                submitted = st.form_submit_button(
                    "管理者を登録して開始する",
                    type="primary",
                )

            if submitted:
                norm_id = normalize_id_input(admin_id)
                norm_pin1 = normalize_pin_input(pin1)
                norm_pin2 = normalize_pin_input(pin2)
                if norm_pin1 != norm_pin2:
                    st.error("確認用 PIN が一致しません。")
                else:
                    try:
                        admin = auth_store.create_initial_admin(norm_id, admin_name, norm_pin1)
                        logger.log_event(
                            action="USER_ADD",
                            status="INFO",
                            note=f"target_id={admin.operator_id}; role=admin; initial_setup=1",
                            operator_id=admin.operator_id,
                            operator_name=admin.display_name,
                            operator_role=admin.role,
                        )
                        logger.log_event(
                            action="LOGIN_OK",
                            status="PASS",
                            note="initial_setup",
                            operator_id=admin.operator_id,
                            operator_name=admin.display_name,
                            operator_role=admin.role,
                        )
                        st.session_state["auth_user"] = admin
                        st.session_state["last_activity_ts"] = time.time()
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))

        with tab_restore:
            st.caption(
                "バックアップ用パスフレーズに加え、復元元バックアップ内に登録されている有効管理者の ID・PIN で本人確認を行います。"
            )
            usb_backups = discover_usb_bcp_backups()
            if not usb_backups:
                st.info(f"USB メモリ（{USB_BACKUP_EXPORT_DIRNAME} フォルダ等）を接続してください。")
                if st.button("USB を再検出", key="init_bcp_rescan_btn"):
                    st.rerun()
                return

            picked_init_bcp = st.selectbox(
                "復元するバックアップ（.cgbackup）",
                options=usb_backups,
                format_func=lambda p: f"{p.parent.name}/{p.name}",
                key="init_bcp_select",
            )
            if st.session_state.get("_init_verified_bcp_path") != str(picked_init_bcp):
                st.session_state.pop("_init_verified_bcp_passphrase", None)
                st.session_state.pop("_init_verified_bcp_path", None)

            with st.form("init_bcp_inspect_form", clear_on_submit=False):
                insp_pass = st.text_input("バックアップ用パスフレーズ（事前確認）", type="password", autocomplete="off")
                if st.form_submit_button("① バックアップの中身を確認する"):
                    insp_res = inspect_bcp_backup(picked_init_bcp, insp_pass)
                    st.session_state["init_bcp_inspect"] = insp_res
                    if insp_res.ok:
                        st.session_state["_init_verified_bcp_passphrase"] = insp_pass
                        st.session_state["_init_verified_bcp_path"] = str(picked_init_bcp)
                    else:
                        st.session_state.pop("_init_verified_bcp_passphrase", None)
                        st.session_state.pop("_init_verified_bcp_path", None)

            init_insp: BcpInspectResult | None = st.session_state.get("init_bcp_inspect")
            admin_options = render_bcp_inspect_preview(
                init_insp,
                picked_init_bcp,
                compact_policy_notice=True,
            )

            verified_init_pw = (
                st.session_state.get("_init_verified_bcp_passphrase", "")
                if st.session_state.get("_init_verified_bcp_path") == str(picked_init_bcp)
                else ""
            )

            with st.form("init_bcp_restore_form", clear_on_submit=False):
                if verified_init_pw:
                    st.caption("✓ ①で確認済みのパスフレーズをそのまま使用できます（再入力は不要です）。")
                    rst_pass_input = st.text_input(
                        "バックアップ用パスフレーズ（確認済みのため空欄で可）",
                        type="password",
                        autocomplete="off",
                    )
                else:
                    rst_pass_input = st.text_input("バックアップ用パスフレーズ（必須）", type="password", autocomplete="off")
                if admin_options:
                    rst_admin_id = st.selectbox(
                        "バックアップ内 管理者アカウント",
                        options=[aid for aid, _ in admin_options],
                        format_func=lambda aid: next(
                            f"{aname}（{aid}）" for a, aname in admin_options if a == aid
                        ),
                    )
                else:
                    rst_admin_id = st.text_input("バックアップ内 管理者 ID", placeholder="例：admin01")
                rst_admin_pin = st.text_input(
                    "バックアップ内 管理者 PIN（4〜6桁数字・必須）",
                    type="password",
                    max_chars=6,
                    autocomplete="off",
                )
                init_rst_sub = st.form_submit_button(
                    "② バックアップから復元して開始する",
                    type="primary",
                )

            if init_rst_sub:
                effective_pw = rst_pass_input if rst_pass_input else verified_init_pw
                try:
                    res = restore_bcp_backup(
                        picked_init_bcp,
                        effective_pw,
                        admin_operator_id=normalize_id_input(rst_admin_id),
                        admin_pin=normalize_pin_input(rst_admin_pin),
                        is_initial_setup=True,
                    )
                    if res.ok:
                        reset_runtime_after_bcp_restore(
                            notice=f"{res.message} 復元された管理者アカウントでログインしてください。"
                        )
                        rerun_app()
                    else:
                        st.error(res.message)
                except (PermissionError, ClockAnomalyError, OSError, sqlite3.Error, ValueError) as exc:
                    st.error(str(exc))


def render_login_screen(auth_store: AuthStore, logger: AuditLogger) -> None:
    notice = st.session_state.pop("auth_notice", None)
    active_users = auth_store.list_active_users()
    lock_rem = auth_store.get_terminal_lock_remaining()

    _, col_login, _ = st.columns([1.3, 2.4, 1.3])
    with col_login:
        if notice:
            st.info(notice)

        with st.container(border=True):
            st.markdown(
                render_auth_hero(
                    "ユーザーログイン",
                    "ユーザーを選択し、PIN（4〜6桁の数字）を入力してください。",
                ),
                unsafe_allow_html=True,
            )
            if lock_rem > 0:
                st.error(f"認証に連続して失敗したため、一時的にロックされています（残り約 {lock_rem} 秒）。")

            user_map = {u.operator_id: u for u in active_users}
            options = [u.operator_id for u in active_users]
            preselected_id = st.session_state.get("preselected_login_user_id")
            default_idx = options.index(preselected_id) if preselected_id in options else 0

            with st.form("operator_login_form", clear_on_submit=True):
                selected_id = st.selectbox(
                    "ユーザー",
                    options=options,
                    index=default_idx,
                    format_func=lambda oid: f"{user_map[oid].display_name}（{oid} / {user_map[oid].role_label}）",
                )
                pin_input = st.text_input("PIN（4〜6桁数字）", type="password", max_chars=6, autocomplete="off")
                with st.container(**container_align_kwargs(horizontal_alignment="center")):
                    submitted = st.form_submit_button("ログイン", type="primary")

            if submitted:
                res = auth_store.authenticate(selected_id, normalize_pin_input(pin_input))
                if res.ok and res.user is not None:
                    logger.log_event(
                        action="LOGIN_OK",
                        status="PASS",
                        note="",
                        **operator_kwargs(res.user),
                    )
                    st.session_state["auth_user"] = res.user
                    st.session_state["last_activity_ts"] = time.time()
                    st.session_state["preselected_login_user_id"] = None
                    st.rerun()
                else:
                    target_user = auth_store.get_user(selected_id)
                    fail_status = "BLOCKED" if res.locked_remaining_seconds > 0 else "WARN"
                    note_parts = [f"target_id={selected_id}"]
                    if res.locked_remaining_seconds > 0:
                        note_parts.append(f"locked_sec={res.locked_remaining_seconds}")
                    logger.log_event(
                        action="LOGIN_FAIL",
                        status=fail_status,
                        note="; ".join(note_parts),
                        operator_id=selected_id,
                        operator_name=target_user.display_name if target_user else selected_id,
                        operator_role=target_user.role if target_user else "unknown",
                    )
                    st.session_state["preselected_login_user_id"] = selected_id
                    st.error(res.error)


def render_other_pending_guard_screen(
    prev_owner_id: str,
    prev_owner_name: str,
    pending_items: list[dict[str, Any]],
    logger: AuditLogger,
    current_user: AuthUser,
) -> None:
    with st.container(border=True):
        st.markdown(
            render_pending_owner_guard_card(
                prev_owner_name=prev_owner_name,
                prev_owner_id=prev_owner_id,
                pending_count=len(pending_items),
                filenames=[str(it.get("filename", "")) for it in pending_items],
            ),
            unsafe_allow_html=True,
        )
        if st.session_state.get("confirm_other_discard", False):
            st.markdown(
                '<div class="cg-confirm-box">'
                f"<strong>⚠️ 本当に前ユーザー（{html.escape(prev_owner_name)}）の未保存作業 {len(pending_items)} 件を破棄しますか？</strong><br>"
                "破棄すると元に戻せません。前ユーザーに引き継ぐ場合は「キャンセルしてログイン画面へ戻る」を選んでください。"
                "</div>",
                unsafe_allow_html=True,
            )
            with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
                if st.button(
                    "やめる（前の画面に戻る）",
                    type="primary",
                    key="guard_back_btn",
                ):
                    st.session_state["confirm_other_discard"] = False
                    st.rerun()
                if st.button(
                    "はい、破棄して新しく始める",
                    key="guard_discard_exec_btn",
                ):
                    try:
                        discard_pending_items(
                            logger=logger,
                            reason=f"other_operator_discard:{prev_owner_id}",
                            **operator_kwargs(current_user),
                        )
                    except ClockAnomalyError as exc:
                        st.error(str(exc))
                        st.rerun()
                        return
                    st.session_state["confirm_other_discard"] = False
                    st.session_state["show_add_uploader"] = False
                    st.rerun()
        else:
            with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
                if st.button(
                    "キャンセルしてログイン画面へ戻る",
                    type="primary",
                    key="guard_cancel_lock_btn",
                ):
                    logout_and_lock(
                        logger,
                        action="LOGOUT",
                        note=f"cancel_other_pending_guard; prev_owner={prev_owner_id}",
                        notice="前ユーザーの未保存作業を保持したままログイン画面へ戻りました。",
                    )
                if st.button(
                    "前ユーザーの未保存作業を破棄して新規開始",
                    key="guard_discard_start_btn",
                ):
                    st.session_state["confirm_other_discard"] = True
                    st.rerun()
