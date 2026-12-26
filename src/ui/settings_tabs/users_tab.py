"""設定モーダル：ユーザー管理タブ（管理者専用：追加・PIN 再設定・論理無効化）."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from src.audit_log import AuditLogger
from src.auth import ROLE_LABELS, AuthStore, AuthUser, has_permission
from src.ui.helpers import NARROW_FIELD_COLUMNS, operator_kwargs
from src.ui_components import ROLE_SUMMARY_CAPTION, render_role_comparison_html


def render_user_management_tab(
    auth_store: AuthStore,
    logger: AuditLogger,
    current_user: AuthUser,
) -> None:
    """管理者専用：ユーザーの追加・PIN リセット・論理無効化."""
    if not has_permission(current_user.role, "manage_users"):
        st.error("この操作は管理者のみ実行できます。")
        return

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
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    st.divider()
    with st.expander("一般ユーザーと管理者の役割・権限の違いを見る", expanded=False):
        st.markdown(render_role_comparison_html(), unsafe_allow_html=True)

    _, add_col, _ = st.columns(NARROW_FIELD_COLUMNS)
    with add_col:
        with st.form("admin_add_user_form", clear_on_submit=True):
            st.markdown("**新規ユーザーの追加**")
            st.caption(ROLE_SUMMARY_CAPTION)
            new_id = st.text_input("ユーザー ID（半角英数字）", placeholder="例：emp001")
            new_name = st.text_input("氏名", placeholder="例：山田 太郎")
            new_role = st.selectbox(
                "権限",
                options=["operator", "admin"],
                format_func=lambda r: ROLE_LABELS[r],
            )
            new_pin = st.text_input("初期 PIN（4〜6桁数字）", type="password", max_chars=6, autocomplete="off")
            new_pin_confirm = st.text_input("初期 PIN（確認）", type="password", max_chars=6, autocomplete="off")
            if st.form_submit_button("ユーザーを追加", type="primary", use_container_width=True):
                if new_pin != new_pin_confirm:
                    st.error("確認用 PIN が一致しません。")
                else:
                    try:
                        created = auth_store.add_user(
                            new_id,
                            new_name,
                            new_role,
                            new_pin,
                            actor_id=current_user.operator_id,
                        )
                        logger.log_event(
                            action="USER_ADD",
                            status="INFO",
                            note=f"target_id={created.operator_id}; role={created.role}",
                            **operator_kwargs(current_user),
                        )
                        st.success(f"ユーザーを追加しました：{created.display_name}（{created.operator_id}）")
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))

    active_users = auth_store.list_active_users()
    if active_users:
        st.divider()
        _, reset_col, _ = st.columns(NARROW_FIELD_COLUMNS)
        with reset_col:
            with st.form("admin_reset_pin_form", clear_on_submit=True):
                st.markdown("**PIN の再設定（ロック解除含む）**")
                target_reset = st.selectbox(
                    "対象ユーザー",
                    options=[u.operator_id for u in active_users],
                    format_func=lambda oid: next(
                        f"{u.display_name}（{u.operator_id} / {u.role_label}）"
                        for u in active_users
                        if u.operator_id == oid
                    ),
                )
                reset_pin_val = st.text_input("新しい PIN（4〜6桁数字）", type="password", max_chars=6, autocomplete="off")
                reset_pin_confirm = st.text_input("新しい PIN（確認）", type="password", max_chars=6, autocomplete="off")
                if st.form_submit_button("PIN を再設定", use_container_width=True):
                    if reset_pin_val != reset_pin_confirm:
                        st.error("確認用 PIN が一致しません。")
                    else:
                        try:
                            auth_store.reset_pin(
                                target_reset,
                                reset_pin_val,
                                actor_id=current_user.operator_id,
                            )
                            logger.log_event(
                                action="USER_PIN_RESET",
                                status="INFO",
                                note=f"target_id={target_reset}",
                                **operator_kwargs(current_user),
                            )
                            st.success(f"PIN を再設定しました（{target_reset}）。")
                            st.rerun()
                        except ValueError as exc:
                            st.error(str(exc))

    removable_users = [u for u in active_users if u.operator_id != current_user.operator_id]
    if removable_users:
        st.divider()
        _, del_col, _ = st.columns(NARROW_FIELD_COLUMNS)
        with del_col:
            st.markdown("**ユーザーの削除（ログイン無効化）**")
            st.caption("※過去の操作履歴を保持するため、アカウントは無効化扱いとなりログイン不可になります。")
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
            if st.button("選択したユーザーを削除（無効化）", key="admin_disable_user_btn", use_container_width=True):
                try:
                    disabled = auth_store.disable_user(target_disable, actor_id=current_user.operator_id)
                    logger.log_event(
                        action="USER_DISABLE",
                        status="INFO",
                        note=f"target_id={disabled.operator_id}; role={disabled.role}",
                        **operator_kwargs(current_user),
                    )
                    st.success(f"ユーザーを無効化しました：{disabled.display_name}（{disabled.operator_id}）")
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
