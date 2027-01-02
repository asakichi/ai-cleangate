"""AI CleanGate メイン業務画面（トップバー・共通モーダル・各業務画面ファサード）."""

from __future__ import annotations

import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger
from src.auth import AppSettings, AuthStore, AuthUser
from src.clock_guard import ClockStatus
from src.network_status import NetworkStatus
from src.priv_helper import (
    BootkeyStatus,
    execute_power_action,
    format_bootkey_display_label,
    is_privd_available,
    request_bootkey_status,
)
from src.ui.complete_view import render_complete_screen
from src.ui.helpers import container_align_kwargs
from src.ui.review_workspace import (
    _reset_review_pane_state,
    _sync_radio_selection_to_active,
    render_list_screen,
)
from src.ui.session import (
    close_all_modals,
    close_bootkey_reminder_dialog,
    close_help_dialog,
    dialog_kwargs,
    logout_and_lock,
    open_exclusive_modal,
    persist_active_detail_draft,
)
from src.ui.usb_picker_view import (
    render_usb_direct_picker as _render_usb_direct_picker,
    render_usb_eject_buttons as _render_usb_eject_buttons,
)
from src.ui_components import (
    render_clock_reminder_banner,
    render_minimal_brand,
    render_network_warning_banner,
    render_operator_pill,
)


@st.dialog("❓ かんたん使い方・困ったとき", **dialog_kwargs(close_help_dialog))
def show_help_dialog() -> None:
    """全画面共通の平易なヘルプ・トラブル対処ガイド（WCAG 2.2 3.2.6 準拠）."""
    st.markdown("#### 基本の 3 ステップ")
    st.markdown(
        "1. **ファイルを選ぶ**：USB メモリを挿して、匿名化したいファイルを選びます。\n"
        "2. **要確認をチェック**：左の一覧で「⚠️」が付いたファイルを選び、右の画面で原文と匿名化後を見比べて「✓ 確認OK → 次の⚠️要確認へ」等で確定します。\n"
        "3. **USB に保存して終了**：青い「USB に保存」ボタンを押して完了です。終わったら「終了してログアウト」を押してください。"
    )
    st.divider()
    with st.expander("USB メモリの挿し方・安全な抜き方"):
        st.markdown(
            "- **取り込むとき**：USB メモリをパソコンに挿すと、画面にファイル一覧が表示されます（出ない場合は「USB を探す」または「USB を再読み込み」を押してください）。\n"
            "- **保存先**：USB メモリの中に自動で `安全化済み` フォルダが作られ、その中に保存されます。\n"
            "- **抜くとき**：保存完了後、画面の「⏏️ USB を安全に取り外す」ボタンを押してから USB メモリを抜いてください（通常デスクトップ構成ではファイル管理画面の取り出しアイコンを使用します）。"
        )
    with st.expander("赤く「外部通信が有効です」と出たとき"):
        st.markdown(
            "- このパソコンがインターネットや社内ネットワークにつながっている状態です。\n"
            "- **対処方法**：LAN ケーブルが挿さっていれば抜いてください。無線通信が有効な場合は導入元の保守窓口へ連絡してください。\n"
            "- 緑色の「● 外部通信 遮断中」に戻れば安全に作業できます。判断に迷う場合は導入元の保守窓口へ連絡してください。"
        )
    with st.expander("「要確認」が出たときの直し方"):
        st.markdown(
            "- 左の一覧から「⚠️」が付いたファイルを選ぶと、右の画面に原文（左）と匿名化後（右）が表示されます。\n"
            "- **個人情報が残っていたら**：右上の「手動修正」をオンにして、`[氏名]` や `〇〇` に書き換えるか削除してください（「まとめて `[マスク済]` に置き換える」ボタンも使えます）。\n"
            "- **個人情報ではなかったら（誤検出）**：そのまま下部の確認チェックを入れて「✓ 確認OK → 次の⚠️要確認へ」または「✓ 確認OK → 次の未確認へ」を押してください。"
        )
    with st.expander("画面が勝手にロックされた・時計のエラーが出たとき"):
        st.markdown(
            "- **自動ロック**：一定時間操作がないと安全のため自動でロックされます。作業途中のファイルや手動修正の内容は自動保護されているため、もう一度ログインすれば続きから再開できます。\n"
            "- **時計の異常で止まったとき**：管理者アカウントでログインし、「⚙️ 管理・保守」→「時計の点検・合わせ」からスマホ等の正確な時計に合わせて調整してください。解決しない場合は導入元の保守窓口へ連絡してください。"
        )


def _close_power_confirm_dialog() -> None:
    st.session_state["power_confirm_mode"] = None


@st.dialog("🔑 起動鍵 USB を抜いて保管してください", **dialog_kwargs(close_bootkey_reminder_dialog))
def show_bootkey_reminder_dialog(bootkey_status: BootkeyStatus) -> None:
    """アプリ起動時に正鍵・予備合鍵 USB が挿入されたままの場合に抜去保管を促すモーダル."""
    label = format_bootkey_display_label(bootkey_status)
    st.warning(f"{label} がパソコンに挿さったままになっています。")
    st.markdown(
        "端末の起動が完了したため、**そのまま引き抜いて安全な場所（金庫など）へ保管してください。**"
    )
    st.caption(
        "※起動鍵 USB はシステムにマウントされない専用仕様のため、安全な取り外し操作なしでそのまま抜いて問題ありません。"
    )
    if st.session_state.get("bootkey_still_inserted_warn"):
        st.error("まだ起動鍵 USB が挿さったままです。パソコンから抜いてからもう一度押してください。")

    with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
        if st.button("✅ 抜いたことを確認", type="primary", key="bootkey_dialog_recheck_btn"):
            latest = request_bootkey_status()
            if not latest.inserted:
                st.session_state["bootkey_still_inserted_warn"] = False
                st.session_state["bootkey_reminder_dismissed"] = True
                st.session_state["bootkey_removed_flash"] = True
            else:
                st.session_state["bootkey_still_inserted_warn"] = True
            st.rerun()
        if st.button("あとで抜く（閉じる）", key="bootkey_dialog_dismiss_btn"):
            st.session_state["bootkey_still_inserted_warn"] = False
            st.session_state["bootkey_reminder_dismissed"] = True
            st.rerun()


def render_bootkey_reminder_bar(bootkey_status: BootkeyStatus) -> None:
    """起動鍵 USB 抜去ポップアップを閉じた後も挿入継続中であれば上部に常時リマインドを表示する."""
    label = format_bootkey_display_label(bootkey_status)
    rem_l, rem_r = st.columns([6.2, 2.0], vertical_alignment="center")
    with rem_l:
        st.warning(
            f"🔑 {label} が挿さったままです。起動完了後はそのまま抜いて安全な場所へ保管してください。"
        )
    with rem_r:
        if st.button("✅ 抜いたことを確認", key="bootkey_bar_recheck_btn"):
            latest = request_bootkey_status()
            if not latest.inserted:
                st.session_state["bootkey_still_inserted_warn"] = False
                st.session_state["bootkey_removed_flash"] = True
            else:
                st.session_state["bootkey_still_inserted_warn"] = True
            st.rerun()
    if st.session_state.get("bootkey_still_inserted_warn"):
        st.caption("⚠️ まだ起動鍵 USB が接続されています。抜いてから再度確認してください。")


@st.dialog("⏻ 電源操作の確認", **dialog_kwargs(_close_power_confirm_dialog))
def _show_power_confirm_dialog(logger: AuditLogger, current_user: AuthUser | None) -> None:
    """電源オフ／再起動の 2 段階確認モーダル（popover の rerun 自動クローズを回避）."""
    confirm_mode = st.session_state.get("power_confirm_mode")
    if confirm_mode not in ("poweroff", "reboot"):
        st.session_state["power_confirm_mode"] = None
        st.rerun()
        return

    priv_ok = is_privd_available()
    is_off = confirm_mode == "poweroff"
    st.warning(
        "本当にこのパソコンの電源を切りますか？"
        if is_off
        else "本当にこのパソコンを再起動しますか？"
    )
    st.caption("※起動鍵 USB を抜いて保管する場合は、電源が切れた後に抜いてください。")
    exec_label = "はい、電源を切る" if is_off else "はい、再起動する"
    with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
        if st.button("キャンセル", key="power_confirm_cancel_btn"):
            st.session_state["power_confirm_mode"] = None
            st.rerun()
        if st.button(
            exec_label,
            key="power_confirm_exec_btn",
            disabled=not priv_ok,
        ):
            res = execute_power_action(confirm_mode, logger, current_user)
            st.session_state["power_confirm_mode"] = None
            if res.ok:
                st.success(res.message)
            else:
                st.error(res.message)


def _render_power_popover(logger: AuditLogger, current_user: AuthUser | None) -> None:
    """トップバー右端の電源メニュー（1 段階目選択 → モーダルで 2 段階確認・全ボタン secondary）."""
    _ = (logger, current_user)
    priv_ok = is_privd_available()
    with st.popover("⏻ 電源", help="端末の電源オフまたは再起動を行います"):
        st.caption("操作を選んでください（実行前に確認画面が開きます）。")
        if st.button("⏻ 電源を切る", key="power_req_poweroff_btn", disabled=not priv_ok):
            close_all_modals()
            st.session_state["power_confirm_mode"] = "poweroff"
            st.rerun()
        if st.button("🔄 再起動する", key="power_req_reboot_btn", disabled=not priv_ok):
            close_all_modals()
            st.session_state["power_confirm_mode"] = "reboot"
            st.rerun()
        if not priv_ok:
            st.caption("※専用端末モード（Ubuntu 本番・評価機）の稼働時に有効です。")


def _render_file_input_area(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
    *,
    key_prefix: str,
) -> None:
    """オフライン専用機向け USB ファイル取り込みエリア."""
    _render_usb_direct_picker(
        anonymizer,
        logger,
        current_user,
        app_settings,
        key_prefix=key_prefix,
    )


def render_top_bar(
    net_status: NetworkStatus,
    current_user: AuthUser | None,
    logger: AuditLogger,
    auth_store: AuthStore | None = None,
) -> bool:
    """極薄トップバー（1段目: ブランド＋通信状態 / 2段目: ログインユーザー＋地元辞書・管理保守・ヘルプ・電源）を描画し、電源モーダルを開いたか返す."""
    st.markdown(render_minimal_brand(is_isolated=net_status.is_isolated), unsafe_allow_html=True)

    # 未ログイン⇔ログイン後の 2 段目レイアウト切替を単一スロットへ閉じ込め、後続要素の DOM ズレを防止
    topbar_row_slot = st.empty()
    with topbar_row_slot.container():
        if current_user is not None:
            u_info, u_actions = st.columns([2.4, 7.6], vertical_alignment="center")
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
                        "📖 地元辞書",
                        key="open_dict_btn",
                        help="地元辞書を開く",
                    ):
                        persist_active_detail_draft()
                        st.session_state["power_confirm_mode"] = None
                        open_exclusive_modal("dict")
                        st.rerun()
                    if current_user.is_admin:
                        if st.button(
                            "⚙️ 管理・保守",
                            key="open_admin_btn",
                            help="管理者専用メニュー（ユーザー管理・動作設定・監査ログ・時計・バックアップ・端末保守）を開く",
                        ):
                            persist_active_detail_draft()
                            st.session_state["power_confirm_mode"] = None
                            open_exclusive_modal("admin")
                            st.rerun()
                    if st.button(
                        "❓ 困ったとき",
                        key="open_help_btn",
                        help="かんたん使い方・トラブル対処を開く",
                    ):
                        persist_active_detail_draft()
                        st.session_state["power_confirm_mode"] = None
                        open_exclusive_modal("help")
                        st.rerun()
                    _render_power_popover(logger, current_user)
        else:
            with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="right")):
                if st.button(
                    "❓ 困ったとき",
                    key="open_help_btn",
                    help="かんたん使い方・トラブル対処を開く",
                ):
                    st.session_state["power_confirm_mode"] = None
                    open_exclusive_modal("help")
                    st.rerun()
                _render_power_popover(logger, None)

    st.markdown('<hr class="cg-min-divider">', unsafe_allow_html=True)

    net_warn_slot = st.empty()
    if not net_status.is_isolated:
        net_warn_slot.markdown(render_network_warning_banner(net_status.reasons), unsafe_allow_html=True)

    if st.session_state.get("power_confirm_mode") in ("poweroff", "reboot"):
        _show_power_confirm_dialog(logger, current_user)
        return True
    return False


def render_clock_blocked_screen(current_user: AuthUser) -> None:
    """時刻異常検知中の業務処理一時停止カードを描画する."""
    with st.container(border=True):
        st.markdown("### 🕒 時刻確認が完了するまで業務処理を一時停止しています")
        st.write(
            "誤った日付で監査ログが記録されるのを防ぐため、ファイル投入・匿名化・保存処理を一時ブロックしています。"
        )
        if current_user.is_admin:
            if st.button(
                "🕒 時計の点検・合わせを開く",
                type="primary",
                key="clock_block_open_settings_btn",
            ):
                persist_active_detail_draft()
                st.session_state["power_confirm_mode"] = None
                open_exclusive_modal("admin", focus_clock=True)
                st.rerun()
        else:
            st.info("管理者に連絡し、管理者アカウントでログインのうえ時計の確認・調整を行ってもらってください。")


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
            if st.button("🕒 時計の点検を開く", key="clock_reminder_open_btn"):
                persist_active_detail_draft()
                st.session_state["power_confirm_mode"] = None
                open_exclusive_modal("admin", focus_clock=True)
                st.rerun()


def render_initial_screen(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
) -> None:
    with st.container(border=True):
        _render_file_input_area(
            anonymizer,
            logger,
            current_user,
            app_settings,
            key_prefix="init",
        )


__all__ = [
    "_render_file_input_area",
    "_render_power_popover",
    "_render_usb_direct_picker",
    "_render_usb_eject_buttons",
    "_reset_review_pane_state",
    "_show_power_confirm_dialog",
    "_sync_radio_selection_to_active",
    "render_bootkey_reminder_bar",
    "render_clock_blocked_screen",
    "render_clock_reminder_bar",
    "render_complete_screen",
    "render_initial_screen",
    "render_list_screen",
    "render_top_bar",
    "show_bootkey_reminder_dialog",
    "show_help_dialog",
]
