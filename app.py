"""AI CleanGate ローカル Web UI（エントリーポイント・画面ルーティング）."""

from __future__ import annotations

from datetime import datetime
import html

import streamlit as st

from src.audit_log import ClockAnomalyError
from src.common import JST
from src.config import ensure_data_dirs, format_app_version
from src.network_status import check_network_status
from src.priv_helper import request_bootkey_status
from src.pipeline import (
    find_other_pending_owner,
    list_pending_reviews,
    list_raw_files,
    process_raw_file,
)
from src.ui.auth_views import (
    render_initial_setup_screen,
    render_login_screen,
    render_other_pending_guard_screen,
)
from src.ui.helpers import operator_kwargs, resolve_safe_clock_input_date
from src.ui.session import (
    get_anonymizer,
    get_auth_store,
    get_clock_guard,
    get_logger,
    idle_lock_watcher,
    init_session_defaults,
    is_anonymizer_warmed,
    mark_anonymizer_warmed,
    run_daily_audit_maintenance,
    validate_active_session,
)
from src.ui.settings_dialog import show_admin_dialog, show_dictionary_dialog
from src.ui.workspace_views import (
    render_bootkey_reminder_bar,
    render_clock_blocked_screen,
    render_clock_reminder_bar,
    render_complete_screen,
    render_initial_screen,
    render_list_screen,
    render_top_bar,
    show_bootkey_reminder_dialog,
    show_help_dialog,
)
from src.ui_components import MINIMAL_CSS, render_app_footer, render_clock_anomaly_banner, resolve_page_icon

# 既存テスト（tests/test_clock_guard.py）互換エイリアス
_resolve_safe_clock_input_date = resolve_safe_clock_input_date


def main() -> None:
    st.set_page_config(
        page_title="AI CleanGate",
        page_icon=resolve_page_icon(),
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    st.markdown(MINIMAL_CSS, unsafe_allow_html=True)
    ensure_data_dirs()
    init_session_defaults()

    if not is_anonymizer_warmed():
        with st.spinner("アプリを準備しています…（初回起動は十数秒かかることがあります）"):
            anonymizer = get_anonymizer()
        mark_anonymizer_warmed()
    else:
        anonymizer = get_anonymizer()
    run_daily_audit_maintenance(datetime.now(JST).date().isoformat())
    logger = get_logger()
    auth_store = get_auth_store()
    clock_guard = get_clock_guard()
    app_settings = auth_store.get_settings()
    net_status = check_network_status()

    # 1. ログイン済みセッションの有効性・無操作タイムアウト検証
    current_user, locked = validate_active_session(auth_store, logger, app_settings)
    if locked:
        return

    # 2. 極薄トップバー・外部通信警告・起動鍵 USB 抜去保管リマインド・オフライン時刻異常自動検知
    power_dialog_opened = render_top_bar(net_status, current_user, logger, auth_store)

    bootkey_status = request_bootkey_status()
    # 上部通知帯の有無で後続メイン画面（ログインカード等）の DOM インデックスが前後しないよう固定スロットを確保
    bootkey_flash_slot = st.empty()
    if st.session_state.pop("bootkey_removed_flash", False):
        bootkey_flash_slot.success("✅ 起動鍵 USB の取り外しを確認しました。安全な場所へ保管してください。")
    if not bootkey_status.inserted:
        st.session_state["bootkey_still_inserted_warn"] = False
        st.session_state["bootkey_reminder_dismissed"] = False

    bootkey_dialog_open = bool(
        bootkey_status.inserted and not st.session_state.get("bootkey_reminder_dismissed")
    )
    bootkey_bar_slot = st.empty()
    if bootkey_status.inserted and st.session_state.get("bootkey_reminder_dismissed"):
        with bootkey_bar_slot.container():
            render_bootkey_reminder_bar(bootkey_status)
    if not power_dialog_opened and bootkey_dialog_open:
        show_bootkey_reminder_dialog(bootkey_status)
    priority_dialog_open = power_dialog_opened or bootkey_dialog_open

    clock_status = clock_guard.evaluate(
        record_anomaly=True,
        **(operator_kwargs(current_user) if current_user is not None else {}),
    )
    clock_banner_slot = st.empty()
    if not clock_status.ok:
        clock_banner_slot.markdown(
            render_clock_anomaly_banner(
                anomaly_kind=clock_status.anomaly_kind,
                message=clock_status.message,
                now_iso=clock_status.now_iso,
                reference_iso=clock_status.reference_iso,
                is_admin=bool(current_user is not None and current_user.is_admin),
                can_resolve_by_time_check=clock_status.can_resolve_by_time_check,
            ),
            unsafe_allow_html=True,
        )

    main_body_slot = st.empty()

    # 3. 初回セットアップ / 入口認証ゲート（時刻異常時も管理者ログイン・校正のため許可）
    if not auth_store.has_any_active_admin():
        with main_body_slot.container():
            render_initial_setup_screen(auth_store, logger)
        if not priority_dialog_open and st.session_state.get("show_help"):
            show_help_dialog()
        st.markdown(render_app_footer(format_app_version()), unsafe_allow_html=True)
        return
    if current_user is None:
        with main_body_slot.container():
            render_login_screen(auth_store, logger)
        if not priority_dialog_open and st.session_state.get("show_help"):
            show_help_dialog()
        st.markdown(render_app_footer(format_app_version()), unsafe_allow_html=True)
        return

    # 3.5 時刻異常検知中は匿名化・承認・保存処理を一時ブロック
    if not clock_status.ok:
        with main_body_slot.container():
            render_clock_blocked_screen(current_user)
        idle_lock_watcher(app_settings.idle_timeout_minutes)
        if not priority_dialog_open:
            if st.session_state.get("show_admin_dialog") and current_user.is_admin:
                show_admin_dialog(
                    logger, auth_store, clock_guard, clock_status, net_status, current_user, app_settings
                )
            elif st.session_state.get("show_dict_dialog"):
                show_dictionary_dialog(
                    anonymizer, logger, auth_store, clock_status, current_user
                )
            elif st.session_state.get("show_help"):
                show_help_dialog()
        st.markdown(render_app_footer(format_app_version()), unsafe_allow_html=True)
        return

    # 4. 前担当者の未保存作業チェック（別担当者ログイン時は破棄確認ガード）
    pending_items = list_pending_reviews()
    other_owner = find_other_pending_owner(current_user.operator_id) if pending_items else None
    if other_owner is not None:
        with main_body_slot.container():
            render_other_pending_guard_screen(other_owner[0], other_owner[1], pending_items, logger, current_user)
        idle_lock_watcher(app_settings.idle_timeout_minutes)
        st.markdown(render_app_footer(format_app_version()), unsafe_allow_html=True)
        return

    # 5. ローカル 01_RawData に未処理ファイルが残っていた場合は認証済み担当者の作業として引き継ぐ
    leftover_raw = list_raw_files()
    if leftover_raw:
        threshold = float(app_settings.score_threshold)
        for rf in leftover_raw:
            try:
                process_raw_file(rf, anonymizer, logger, score_threshold=threshold, **operator_kwargs(current_user))
            except ClockAnomalyError as exc:
                st.error(str(exc))
                st.rerun()
                return
        pending_items = list_pending_reviews()

    # 6. 状態別メイン画面ルーティング（単一メインスロット内で描画し遷移時の残像を防止）
    completed_info = st.session_state.get("completed_info")
    with main_body_slot.container():
        if current_user.is_admin and clock_status.reminder_due:
            render_clock_reminder_bar(clock_status)
        if "ingest_errors" in st.session_state:
            errs = st.session_state.pop("ingest_errors")
            joined = " / ".join(html.escape(e) for e in errs)
            st.markdown(f'<div class="cg-error-strip">⚠️ 読み込みできなかったファイル：{joined}</div>', unsafe_allow_html=True)

        if pending_items:
            render_list_screen(pending_items, anonymizer, logger, current_user, app_settings)
        elif completed_info:
            render_complete_screen(completed_info, logger, current_user)
        else:
            render_initial_screen(anonymizer, logger, current_user, app_settings)

    idle_lock_watcher(app_settings.idle_timeout_minutes)

    # 7. アクティブモーダル描画（ファイル詳細は 2 ペイン右側へ常時表示・@st.dialog は 1 つだけ開く）
    if not priority_dialog_open:
        if st.session_state.get("show_admin_dialog") and current_user.is_admin:
            show_admin_dialog(
                logger, auth_store, clock_guard, clock_status, net_status, current_user, app_settings
            )
        elif st.session_state.get("show_dict_dialog"):
            show_dictionary_dialog(
                anonymizer, logger, auth_store, clock_status, current_user
            )
        elif st.session_state.get("show_help"):
            show_help_dialog()

    st.markdown(render_app_footer(format_app_version()), unsafe_allow_html=True)


if __name__ == "__main__":
    main()
