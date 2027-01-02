"""管理・保守モーダル：動作設定・隔離タブ（管理者専用：動作設定・隔離ファイル管理）."""

from __future__ import annotations

import streamlit as st

from src.audit_log import AuditLogger, ClockAnomalyError
from src.auth import AppSettings, AuthStore, AuthUser, has_permission
from src.auth_service import update_app_settings_with_audit
from src.config import (
    IDLE_TIMEOUT_DEFAULT_MINUTES,
    IDLE_TIMEOUT_MAX_MINUTES,
    IDLE_TIMEOUT_MIN_MINUTES,
    USB_ERROR_DIRNAME,
)
from src.pipeline import clear_error_files, export_quarantined_to_usb_root, list_error_files
from src.ui.common_flows import render_confirm_action_box
from src.ui.helpers import (
    DETECTION_PRESETS,
    NARROW_FIELD_COLUMNS,
    container_align_kwargs,
    preset_key_to_threshold,
    render_chips,
    select_target_usb,
    threshold_to_preset_key,
)
from src.ui.session import render_flash, set_flash


def render_admin_options_tab(
    auth_store: AuthStore,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
    *,
    clock_blocked: bool = False,
) -> None:
    """管理者専用：動作設定（永続化）・隔離ファイル管理."""
    if not has_permission(current_user.role, "manage_settings"):
        st.error("この操作は管理者のみ実行できます。")
        return

    render_flash("options_tab")

    if clock_blocked:
        st.error("時刻異常を検知中のため、動作設定の変更は一時停止しています。")

    _, opt_col, _ = st.columns(NARROW_FIELD_COLUMNS)
    with opt_col:
        preset_keys = [k for k, _, _ in DETECTION_PRESETS]
        preset_labels = {k: label for k, label, _ in DETECTION_PRESETS}
        current_preset = threshold_to_preset_key(float(app_settings.score_threshold))

        idle_options = list(range(IDLE_TIMEOUT_MIN_MINUTES, IDLE_TIMEOUT_MAX_MINUTES + 1))
        current_idle = max(
            IDLE_TIMEOUT_MIN_MINUTES,
            min(IDLE_TIMEOUT_MAX_MINUTES, int(app_settings.idle_timeout_minutes)),
        )

        with st.form("admin_settings_form"):
            idle_min = st.selectbox(
                "無操作で自動ロックするまでの時間（分）",
                options=idle_options,
                index=idle_options.index(current_idle),
                format_func=lambda m: f"{m}分（既定）" if m == IDLE_TIMEOUT_DEFAULT_MINUTES else f"{m}分",
                help=f"画面操作がない状態が続いたときに自動でロックするまでの時間です（既定：{IDLE_TIMEOUT_DEFAULT_MINUTES}分）。作業中の内容は保護されます。",
            )
            picked_preset = st.selectbox(
                "個人情報の見つけ方（検出の厳しさ）",
                options=preset_keys,
                index=preset_keys.index(current_preset),
                format_func=lambda k: preset_labels[k],
                help="通常は「標準（おすすめ）」のままで問題ありません。",
            )
            del_src = st.toggle(
                "保存後、USB 内の元ファイルを自動削除する（既定：OFF）",
                value=bool(app_settings.delete_usb_source),
                help="ON にすると、安全化済みファイルを保存したあと、USB 内の同じ元ファイルを自動で消去します。",
            )
            if st.form_submit_button(
                "設定を保存",
                type="primary",
                disabled=clock_blocked,
            ):
                final_threshold = preset_key_to_threshold(picked_preset)
                try:
                    update_app_settings_with_audit(
                        auth_store,
                        logger,
                        idle_timeout_minutes=int(idle_min),
                        score_threshold=final_threshold,
                        delete_usb_source=bool(del_src),
                        actor=current_user,
                    )
                    set_flash("options_tab", "success", "設定を保存しました。")
                    st.rerun()
                except (ValueError, PermissionError, ClockAnomalyError) as exc:
                    st.error(str(exc))

    st.divider()
    err_files = list_error_files()
    st.markdown(f"**隔離ファイル（現在 {len(err_files)} 件）**")
    if err_files:
        render_chips([ef.name for ef in err_files], icon="📄", css_class="cg-warn-chip")
        target_usb = select_target_usb(
            USB_ERROR_DIRNAME,
            key="options_err_usb_select",
            show_single_caption=False,
        )
        if st.session_state.get("confirm_clear_errors", False):
            decision = render_confirm_action_box(
                f"隔離ファイル {len(err_files)} 件をこのパソコンから完全に消去しますか？",
                "消去すると元に戻せません。必要な場合は先に「USB へ書き出す」を実行してください。",
                confirm_label="はい、完全に消去する",
                cancel_key="cancel_clear_err_btn",
                confirm_key="exec_clear_err_btn",
            )
            if decision == "cancel":
                st.session_state["confirm_clear_errors"] = False
                st.rerun()
            elif decision == "confirm":
                clear_error_files()
                st.session_state["confirm_clear_errors"] = False
                set_flash("options_tab", "success", "隔離ファイルを消去しました。")
                st.rerun()
        else:
            with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
                if st.button(
                    "USB へ書き出す",
                    disabled=(target_usb is None),
                    key="settings_export_err",
                ):
                    if target_usb is not None:
                        try:
                            cnt, dest = export_quarantined_to_usb_root(target_usb)
                            st.success(f"{cnt} 件を {dest.name} へ書き出しました。")
                        except OSError as exc:
                            st.error(f"書き出しに失敗しました: {exc}")
                if st.button("端末内を消去", key="settings_clear_err"):
                    st.session_state["confirm_clear_errors"] = True
                    st.rerun()
    else:
        st.caption("隔離されたファイルはありません。")
