"""設定モーダル：ユーザー管理タブ（管理者専用：追加・PIN 再設定・論理無効化）."""

from __future__ import annotations

import html

import pandas as pd
import streamlit as st

from src.audit_log import AuditLogger
from src.auth import ROLE_LABELS, AuthStore, AuthUser, has_permission
from src.ui.helpers import (
    NARROW_FIELD_COLUMNS,
    container_align_kwargs,
    dataframe_stretch_kwargs,
    normalize_id_input,
    normalize_pin_input,
    operator_kwargs,
)
from src.ui.session import render_flash, set_flash
from src.ui_components import render_role_comparison_html


def render_user_management_tab(
    auth_store: AuthStore,
    logger: AuditLogger,
    current_user: AuthUser,
) -> None:
    """管理者専用：ユーザーの追加・PIN リセット・論理無効化."""
    if not has_permission(current_user.role, "manage_users"):
        st.error("この操作は管理者のみ実行できます。")
        return

    render_flash("users_tab")

    all_users = auth_store.list_all_users()
    rows = [
        {
            "ユーザー ID": u.operator_id,
            "氏名": u.display_name,
            "権限": u.role_label,
            "状態": "有効" if u.is_active else "無効（削除済）",
            "失敗回数": u.failed_attempts,
        }
        for u in all_users
    ]
    st.markdown("**登録済みユーザー一覧**")
    st.dataframe(pd.DataFrame(rows), hide_index=True, **dataframe_stretch_kwargs())

    st.divider()
    with st.expander("一般ユーザーと管理者の役割・権限の違いを見る", expanded=False):
        st.markdown(render_role_comparison_html(), unsafe_allow_html=True)

    _, add_col, _ = st.columns(NARROW_FIELD_COLUMNS)
    with add_col:
        add_nonce = int(st.session_state.get("user_add_form_nonce", 0))
        with st.form(f"admin_add_user_form_{add_nonce}", clear_on_submit=False):
            st.markdown("**新規ユーザーの追加**")
            u_c1, u_c2 = st.columns(2)
            with u_c1:
                new_id = st.text_input("ユーザー ID（半角英数字・必須）", placeholder="例：emp001")
            with u_c2:
                new_name = st.text_input("氏名（必須）", placeholder="例：山田 太郎")
            new_role = st.selectbox(
                "権限（必須）",
                options=["operator", "admin"],
                format_func=lambda r: ROLE_LABELS[r],
            )
            p_c1, p_c2 = st.columns(2)
            with p_c1:
                new_pin = st.text_input("初期 PIN（4〜6桁数字・必須）", type="password", max_chars=6, autocomplete="off")
            with p_c2:
                new_pin_confirm = st.text_input("初期 PIN（確認・必須）", type="password", max_chars=6, autocomplete="off")
            if st.form_submit_button("ユーザーを追加", type="primary"):
                norm_id = normalize_id_input(new_id)
                norm_pin = normalize_pin_input(new_pin)
                norm_pin_c = normalize_pin_input(new_pin_confirm)
                if norm_pin != norm_pin_c:
                    st.error("確認用 PIN が一致しません。")
                else:
                    try:
                        created = auth_store.add_user(
                            norm_id,
                            new_name,
                            new_role,
                            norm_pin,
                            actor_id=current_user.operator_id,
                        )
                        logger.log_event(
                            action="USER_ADD",
                            status="INFO",
                            note=f"target_id={created.operator_id}; role={created.role}",
                            **operator_kwargs(current_user),
                        )
                        st.session_state["user_add_form_nonce"] = add_nonce + 1
                        set_flash(
                            "users_tab",
                            "success",
                            f"ユーザーを追加しました：{created.display_name}（{created.operator_id}）",
                        )
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))

    active_users = auth_store.list_active_users()
    if active_users:
        st.divider()
        _, reset_col, _ = st.columns(NARROW_FIELD_COLUMNS)
        with reset_col:
            reset_nonce = int(st.session_state.get("user_reset_form_nonce", 0))
            with st.form(f"admin_reset_pin_form_{reset_nonce}", clear_on_submit=False):
                st.markdown("**PIN の再設定（ロック解除含む）**")
                target_reset = st.selectbox(
                    "対象ユーザー（必須）",
                    options=[u.operator_id for u in active_users],
                    format_func=lambda oid: next(
                        f"{u.display_name}（{u.operator_id} / {u.role_label}）"
                        for u in active_users
                        if u.operator_id == oid
                    ),
                )
                rp_c1, rp_c2 = st.columns(2)
                with rp_c1:
                    reset_pin_val = st.text_input("新しい PIN（4〜6桁数字・必須）", type="password", max_chars=6, autocomplete="off")
                with rp_c2:
                    reset_pin_confirm = st.text_input("新しい PIN（確認・必須）", type="password", max_chars=6, autocomplete="off")
                if st.form_submit_button("PIN を再設定"):
                    norm_rp = normalize_pin_input(reset_pin_val)
                    norm_rpc = normalize_pin_input(reset_pin_confirm)
                    if norm_rp != norm_rpc:
                        st.error("確認用 PIN が一致しません。")
                    else:
                        try:
                            auth_store.reset_pin(
                                target_reset,
                                norm_rp,
                                actor_id=current_user.operator_id,
                            )
                            logger.log_event(
                                action="USER_PIN_RESET",
                                status="INFO",
                                note=f"target_id={target_reset}",
                                **operator_kwargs(current_user),
                            )
                            st.session_state["user_reset_form_nonce"] = reset_nonce + 1
                            set_flash(
                                "users_tab",
                                "success",
                                f"PIN を再設定しました（{target_reset}）。",
                            )
                            st.rerun()
                        except ValueError as exc:
                            st.error(str(exc))

    removable_users = [u for u in active_users if u.operator_id != current_user.operator_id]
    if removable_users:
        st.divider()
        _, del_col, _ = st.columns(NARROW_FIELD_COLUMNS)
        with del_col:
            st.markdown("**ユーザーの削除（ログイン無効化）**")
            st.caption("※過去の操作履歴を保持するため、アカウントは無効化扱いとなりログインできなくなります。")
            target_disable = st.selectbox(
                "削除するユーザー",
                options=[u.operator_id for u in removable_users],
                format_func=lambda oid: next(
                    f"{u.display_name}（{u.operator_id} / {u.role_label}）"
                    for u in removable_users
                    if u.operator_id == oid
                ),
                key="admin_disable_user_select",
            )
            pending_disable_id = st.session_state.get("confirm_disable_user_id")
            if pending_disable_id == target_disable:
                target_user_obj = next((u for u in removable_users if u.operator_id == target_disable), None)
                disp = f"{target_user_obj.display_name}（{target_disable}）" if target_user_obj else target_disable
                st.markdown(
                    '<div class="cg-confirm-box">'
                    f"<strong>⚠️ {html.escape(disp)} を削除（ログイン不可）にしますか？</strong><br>"
                    "無効化したユーザーは元に戻せません。"
                    "</div>",
                    unsafe_allow_html=True,
                )
                with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
                    if st.button("やめる", type="primary", key="cancel_disable_user_btn"):
                        st.session_state.pop("confirm_disable_user_id", None)
                        st.rerun()
                    if st.button("はい、削除（無効化）する", key="exec_disable_user_btn"):
                        try:
                            disabled = auth_store.disable_user(target_disable, actor_id=current_user.operator_id)
                            logger.log_event(
                                action="USER_DISABLE",
                                status="INFO",
                                note=f"target_id={disabled.operator_id}; role={disabled.role}",
                                **operator_kwargs(current_user),
                            )
                            st.session_state.pop("confirm_disable_user_id", None)
                            set_flash(
                                "users_tab",
                                "success",
                                f"ユーザーを無効化しました：{disabled.display_name}（{disabled.operator_id}）",
                            )
                            st.rerun()
                        except ValueError as exc:
                            st.session_state.pop("confirm_disable_user_id", None)
                            st.error(str(exc))
            else:
                if st.button("選択したユーザーを削除（無効化）", key="admin_disable_user_btn"):
                    st.session_state["confirm_disable_user_id"] = target_disable
                    st.rerun()
