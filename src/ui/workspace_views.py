"""AI CleanGate メイン業務画面（ドロップ初期画面・一覧・完了・ダウンロード準備）."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

import pandas as pd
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
    load_item_draft,
)
from src.ui.helpers import (
    UPLOAD_TYPES,
    USB_ALL_FOLDERS_KEY,
    USB_PICKER_MAX_FILES,
    apply_usb_range_selection,
    build_download_payload,
    build_usb_folder_options,
    build_usb_picker_rows,
    container_align_kwargs,
    discover_usb_input_files_with_limit,
    filter_usb_files_by_folder,
    item_status,
    operator_kwargs,
    process_uploaded_files,
    process_usb_selected_files,
    select_target_usb,
    sort_items,
)
from src.ui.session import close_help_dialog, dialog_kwargs, logout_and_lock
from src.ui_components import (
    render_clock_reminder_banner,
    render_complete_card,
    render_drop_hero,
    render_file_row_label,
    render_minimal_brand,
    render_network_warning_banner,
    render_operator_pill,
)


@st.dialog("❓ かんたん使い方・困ったとき", **dialog_kwargs(close_help_dialog))
def show_help_dialog() -> None:
    """全画面共通の平易なヘルプ・トラブル対処ガイド（WCAG 2.2 3.2.6 準拠）."""
    st.markdown("#### 基本の 3 ステップ")
    st.markdown(
        "1. **ファイルを入れる**：USB メモリを挿してファイルを選ぶか、枠へドラッグ＆ドロップします。\n"
        "2. **要確認をチェック**：オレンジ色の「⚠️ 要確認」があるファイルだけ「確認・修正」を開き、赤枠に個人情報が残っていないか見比べます。\n"
        "3. **USB に保存して終了**：青い「USB に保存」ボタンを押して完了です。終わったら「終了してログアウト」を押してください。"
    )
    st.divider()
    with st.expander("USB メモリの挿し方・安全な抜き方"):
        st.markdown(
            "- **取り込むとき**：USB メモリをパソコンに挿すと、「💾 USB メモリから選ぶ」タブにファイル一覧が表示されます（出ない場合は「USB を探す」または「USB を再読み込み」を押してください）。\n"
            "- **保存先**：USB メモリの中に自動で `安全化済み` フォルダが作られ、その中に保存されます。\n"
            "- **抜くとき**：保存完了後、ファイル管理画面の取り出しアイコン（⏏️）を押してから USB メモリを抜いてください。"
        )
    with st.expander("赤く「外部通信が有効です」と出たとき"):
        st.markdown(
            "- このパソコンがインターネットや社内ネットワークにつながっている状態です。\n"
            "- **対処方法**：LAN ケーブルが挿さっていれば抜くか、画面右上のメニューから **Wi-Fi をオフ** にしてください。\n"
            "- 緑色の「● 外部通信 遮断中」に戻れば安全に作業できます。判断に迷う場合は導入元の保守窓口へ連絡してください。"
        )
    with st.expander("「要確認」が出たときの直し方"):
        st.markdown(
            "- 対象ファイルの「確認・修正」ボタンを押し、左（原文）と右（匿名化後）を見比べます。\n"
            "- **個人情報が残っていたら**：右上の「手動修正」をオンにして、`[氏名]` や `〇〇` に書き換えるか削除してください（「まとめて `[マスク済]` に置き換える」ボタンも使えます）。\n"
            "- **個人情報ではなかったら（誤検出）**：そのまま下部の確認チェックを入れて「✓ 確認OK（確定）」を押してください。"
        )
    with st.expander("画面が勝手にロックされた・時計のエラーが出たとき"):
        st.markdown(
            "- **自動ロック**：一定時間操作がないと安全のため自動でロックされます。作業途中のファイルや手動修正の内容は自動保護されているため、もう一度ログインすれば続きから再開できます。\n"
            "- **時計の異常で止まったとき**：管理者アカウントでログインし、「⚙️ 設定」→「時計の点検・合わせ」からスマホ等の正確な時計に合わせて調整してください。解決しない場合は導入元の保守窓口へ連絡してください。"
        )


def _render_usb_direct_picker(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
    *,
    key_prefix: str,
) -> None:
    """接続中 USB 内の対応ファイルをフォルダ絞り込み・一括選択・番号範囲・個別チェックで取り込む UI."""
    usb_files, is_truncated = discover_usb_input_files_with_limit()
    usb_mounts = find_usb_mounts(require_writable=False)

    if usb_files:
        sel_key = f"{key_prefix}_usb_selected_paths"
        editor_nonce_key = f"{key_prefix}_usb_editor_nonce"
        all_option_paths = [fpath for _, fpath in usb_files]
        valid_path_strs = {str(p) for p in all_option_paths}
        total_files = len(all_option_paths)

        st.session_state.setdefault(editor_nonce_key, 0)
        raw_selected = st.session_state.get(sel_key)
        selected_set: set[str] = (
            {str(p) for p in raw_selected if str(p) in valid_path_strs}
            if isinstance(raw_selected, (set, list, tuple))
            else set()
        )
        st.session_state[sel_key] = selected_set

        head_l, head_r = st.columns([6.8, 3.2], vertical_alignment="center")
        with head_l:
            st.caption(
                "フォルダを選んで表示を絞り込み、右のボタンまたはチェック欄でファイルを選択してください"
                "（Word / Excel / PDF / テキスト対応）。"
            )
        with head_r:
            with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="right")):
                if st.button("🔄 USB を再読み込み", key=f"{key_prefix}_usb_reload_btn"):
                    st.session_state[sel_key] = set()
                    st.session_state[editor_nonce_key] = int(st.session_state.get(editor_nonce_key, 0)) + 1
                    st.rerun()

        # 1. 表示フォルダ絞り込み ＋ プルダウンすぐ右に隣接した一括選択／解除ボタン
        folder_options = build_usb_folder_options(usb_files)
        folder_keys = [opt[0] for opt in folder_options]
        folder_label_map = {opt[0]: opt[1] for opt in folder_options}

        folder_select_key = f"{key_prefix}_usb_folder_select"
        if st.session_state.get(folder_select_key) not in folder_label_map:
            st.session_state[folder_select_key] = folder_keys[0]

        f_col, f_btn_col = st.columns([4.5, 5.5], vertical_alignment="bottom")
        with f_col:
            chosen_folder_key = st.selectbox(
                "表示するフォルダ（サブフォルダ配下も含みます）",
                options=folder_keys,
                format_func=lambda k: folder_label_map.get(k, k),
                key=folder_select_key,
            )

        visible_files = filter_usb_files_by_folder(usb_files, folder_options, chosen_folder_key)
        visible_paths = [fpath for _, fpath in visible_files]
        visible_path_strs = {str(p) for p in visible_paths}
        visible_count = len(visible_paths)
        is_all_folders = chosen_folder_key == USB_ALL_FOLDERS_KEY
        select_visible_label = (
            f"すべて選択（{visible_count}件）"
            if is_all_folders
            else f"このフォルダをすべて選択（{visible_count}件）"
        )

        with f_btn_col:
            with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="left")):
                if st.button(select_visible_label, key=f"{key_prefix}_usb_select_visible_btn"):
                    st.session_state[sel_key] = selected_set | visible_path_strs
                    st.session_state[editor_nonce_key] = int(st.session_state.get(editor_nonce_key, 0)) + 1
                    st.rerun()
                if st.button("解除", key=f"{key_prefix}_usb_clear_visible_btn"):
                    st.session_state[sel_key] = selected_set - visible_path_strs
                    st.session_state[editor_nonce_key] = int(st.session_state.get(editor_nonce_key, 0)) + 1
                    st.rerun()

        # 2. 番号の範囲選択（折りたたみ：表示中が 2 件以上のとき表示）
        if visible_count >= 2:
            with st.expander("🔢 番号の範囲でまとめて選ぶ（例：1番〜100番）", expanded=False):
                start_key = f"{key_prefix}_usb_range_start"
                end_key = f"{key_prefix}_usb_range_end"
                cur_start = int(st.session_state.get(start_key, 1))
                cur_end = int(st.session_state.get(end_key, min(100, visible_count)))
                st.session_state[start_key] = max(1, min(cur_start, visible_count))
                st.session_state[end_key] = max(1, min(cur_end, visible_count))

                r1, r2, r3 = st.columns([2.2, 2.2, 5.6], vertical_alignment="bottom")
                with r1:
                    range_start = st.number_input(
                        "開始番号",
                        min_value=1,
                        max_value=visible_count,
                        step=1,
                        key=start_key,
                    )
                with r2:
                    range_end = st.number_input(
                        "終了番号",
                        min_value=1,
                        max_value=visible_count,
                        step=1,
                        key=end_key,
                    )
                with r3:
                    with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="left")):
                        if st.button("この範囲を選択", key=f"{key_prefix}_usb_range_select_btn"):
                            st.session_state[sel_key] = apply_usb_range_selection(
                                visible_paths,
                                selected_set,
                                int(range_start),
                                int(range_end),
                                select=True,
                            )
                            st.session_state[editor_nonce_key] = int(st.session_state.get(editor_nonce_key, 0)) + 1
                            st.rerun()
                        if st.button("この範囲を解除", key=f"{key_prefix}_usb_range_deselect_btn"):
                            st.session_state[sel_key] = apply_usb_range_selection(
                                visible_paths,
                                selected_set,
                                int(range_start),
                                int(range_end),
                                select=False,
                            )
                            st.session_state[editor_nonce_key] = int(st.session_state.get(editor_nonce_key, 0)) + 1
                            st.rerun()

        # 3. チェックボックス付きファイル一覧テーブル（表示中フォルダのみ描画・個別微調整可）
        rows = build_usb_picker_rows(visible_files, selected_set)
        df = pd.DataFrame(rows)
        table_height = min(320, max(110, 38 + len(rows) * 35))
        folder_idx = folder_keys.index(chosen_folder_key)
        table_key = (
            f"{key_prefix}_usb_table_{st.session_state['uploader_nonce']}"
            f"_{st.session_state[editor_nonce_key]}_{folder_idx}"
        )
        edited_df = st.data_editor(
            df,
            hide_index=True,
            num_rows="fixed",
            height=table_height,
            disabled=["No.", "フォルダ", "ファイル名"],
            column_config={
                "選択": st.column_config.CheckboxColumn("選択", width="small"),
                "No.": st.column_config.NumberColumn("No.", width="small", format="%d"),
                "フォルダ": st.column_config.TextColumn("フォルダ", width="medium"),
                "ファイル名": st.column_config.TextColumn("ファイル名", width="large"),
            },
            key=table_key,
        )

        checked_flags = edited_df["選択"].tolist() if "選択" in edited_df else []
        visible_checked_strs = {
            str(visible_paths[i])
            for i, flag in enumerate(checked_flags)
            if i < visible_count and bool(flag)
        }
        updated_selected = (selected_set - visible_path_strs) | visible_checked_strs
        st.session_state[sel_key] = updated_selected

        picked = [p for p in all_option_paths if str(p) in updated_selected]
        visible_selected_count = len(visible_checked_strs)
        other_selected_count = len(picked) - visible_selected_count

        # 4. 選択件数サマリー（他フォルダ選択があるときのみ全解除ボタンを段階表示）
        if other_selected_count > 0:
            sum_l, sum_r = st.columns([6.8, 3.2], vertical_alignment="center")
            with sum_l:
                st.markdown(
                    '<div class="cg-usb-sel-summary cg-usb-sel-summary-left">'
                    f"選択中：<strong>合計 {len(picked)} 件</strong>"
                    f"（表示中 {visible_selected_count} 件 ＋ 他フォルダ {other_selected_count} 件）"
                    "</div>",
                    unsafe_allow_html=True,
                )
            with sum_r:
                with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="right")):
                    if st.button(
                        f"すべての選択を解除（{len(picked)}件）",
                        key=f"{key_prefix}_usb_clear_all_folders_btn",
                    ):
                        st.session_state[sel_key] = set()
                        st.session_state[editor_nonce_key] = int(st.session_state.get(editor_nonce_key, 0)) + 1
                        st.rerun()
        else:
            scope_note = f"全 {total_files} 件" if is_all_folders else f"表示中 {visible_count} 件"
            st.markdown(
                f'<div class="cg-usb-sel-summary">選択中：<strong>{len(picked)} 件</strong> ／ {scope_note}</div>',
                unsafe_allow_html=True,
            )

        if is_truncated:
            st.markdown(
                '<div class="cg-usb-limit-warn">'
                f"⚠️ USB 内の対応ファイルが上限（{USB_PICKER_MAX_FILES}件）を超えているため、"
                f"先頭 {USB_PICKER_MAX_FILES} 件のみ表示しています。フォルダを分けて取り込んでください。"
                "</div>",
                unsafe_allow_html=True,
            )

        with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
            if st.button(
                f"選んだファイルを匿名化する（{len(picked)}件）" if picked else "選んだファイルを匿名化する",
                type="primary",
                disabled=not bool(picked),
                key=f"{key_prefix}_usb_import_btn",
            ):
                process_usb_selected_files(picked, anonymizer, logger, current_user, app_settings)
    elif usb_mounts:
        st.markdown(
            '<div class="cg-usb-empty-card">'
            '<div class="cg-usb-empty-title">💾 接続中の USB メモリ内には、未処理の対応ファイルが見つかりませんでした</div>'
            '<div class="cg-usb-empty-sub">'
            "対応ファイル（Word / Excel / PDF / テキスト）を入れて「USB を再読み込み」を押すか、"
            "パソコン内のファイルを使う場合は上の「💻 ドラッグ＆ドロップ / PC から選ぶ」タブへ切り替えてください。"
            "</div>"
            "</div>",
            unsafe_allow_html=True,
        )
        with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
            if st.button("🔄 USB を再読み込み", key=f"{key_prefix}_usb_empty_reload_btn"):
                st.rerun()
    else:
        st.markdown(
            '<div class="cg-usb-empty-card">'
            '<div class="cg-usb-empty-title">💾 USB メモリをパソコンに挿してください</div>'
            '<div class="cg-usb-empty-sub">'
            "USB メモリを挿してから下の「USB を探す」を押すと、フォルダごと・複数ファイルをまとめて選べます。<br>"
            "パソコン内のファイルを使う場合は、上の「💻 ドラッグ＆ドロップ / PC から選ぶ」タブへ切り替えてください。"
            "</div>"
            "</div>",
            unsafe_allow_html=True,
        )
        with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
            if st.button("🔄 USB を探す", type="primary", key=f"{key_prefix}_usb_scan_btn"):
                st.rerun()


def _render_file_input_area(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
    *,
    key_prefix: str,
    show_drop_hero: bool = True,
) -> None:
    """1画面1入口のファイル取り込みタブ（USB メモリから選ぶ ／ ドラッグ＆ドロップ・PC から選ぶ）."""
    tab_usb, tab_pc = st.tabs(["💾 USB メモリから選ぶ", "💻 ドラッグ＆ドロップ / PC から選ぶ"])
    with tab_usb:
        _render_usb_direct_picker(
            anonymizer,
            logger,
            current_user,
            app_settings,
            key_prefix=key_prefix,
        )
    with tab_pc:
        if show_drop_hero:
            st.markdown(render_drop_hero(), unsafe_allow_html=True)
        uploaded = st.file_uploader(
            "ファイルを選択（Browse files ボタンから選べます）",
            type=UPLOAD_TYPES,
            accept_multiple_files=True,
            key=f"{key_prefix}_dropzone_{st.session_state['uploader_nonce']}",
            label_visibility="collapsed",
        )
        st.markdown(
            '<div class="cg-ext-hint">'
            "対応ファイル：Word（.docx）・Excel（.xlsx）・PDF（.pdf）・テキスト（.txt / .csv）"
            "</div>",
            unsafe_allow_html=True,
        )
        if uploaded:
            process_uploaded_files(uploaded, anonymizer, logger, current_user, app_settings)


def render_top_bar(
    net_status: NetworkStatus,
    current_user: AuthUser | None,
    logger: AuditLogger,
    auth_store: AuthStore | None = None,
) -> None:
    """極薄トップバー（1段目: ブランド＋通信状態 / 2段目: ログインユーザー＋アカウント切替・設定・ヘルプ）を描画する."""
    st.markdown(render_minimal_brand(is_isolated=net_status.is_isolated), unsafe_allow_html=True)

    if current_user is not None:
        u_info, u_actions = st.columns([4.6, 5.4], vertical_alignment="center")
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
                    st.session_state["show_help"] = False
                    st.session_state["settings_focus_clock"] = False
                    st.session_state["settings_focus_bcp"] = False
                    st.session_state["show_settings"] = True
                    st.rerun()
                if st.button(
                    "❓ 困ったとき",
                    key="open_help_btn",
                    help="かんたん使い方・トラブル対処を開く",
                ):
                    st.session_state["active_detail_id"] = None
                    st.session_state["show_settings"] = False
                    st.session_state["show_help"] = True
                    st.rerun()
    else:
        with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="right")):
            if st.button(
                "❓ 困ったとき",
                key="open_help_btn",
                help="かんたん使い方・トラブル対処を開く",
            ):
                st.session_state["show_help"] = True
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
        _render_file_input_area(
            anonymizer,
            logger,
            current_user,
            app_settings,
            key_prefix="init",
            show_drop_hero=True,
        )


def render_list_screen(
    pending_items: list[dict[str, Any]],
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
) -> None:
    ordered = sort_items(pending_items)
    warn_count = sum(1 for it in ordered if item_needs_attention(it))
    done_count = sum(1 for it in ordered if item_status(it) == "done")
    auto_count = len(ordered) - warn_count - done_count

    with st.container(border=True):
        # 全体サマリーバー（大量投入時でも進捗を一目で把握）
        st.markdown(
            '<div class="cg-summary-bar">'
            f"<span>処理待ち <strong>全 {len(ordered)} 件</strong></span>"
            f'<span class="cg-sum-sep">｜</span>'
            f'<span class="cg-sum-warn">⚠️ 要確認 {warn_count} 件</span>'
            f'<span class="cg-sum-auto">✓ 自動チェック済 {auto_count} 件</span>'
            f'<span class="cg-sum-done">✓ 確認済 {done_count} 件</span>'
            "</div>",
            unsafe_allow_html=True,
        )

        displayed = ordered
        if len(ordered) >= 10 and warn_count > 0:
            only_warn = st.toggle(
                f"「⚠️ 要確認」のファイルだけを表示する（{warn_count}件）",
                value=False,
                key="list_only_warn_toggle",
            )
            if only_warn:
                displayed = [it for it in ordered if item_needs_attention(it)]

        for idx, item in enumerate(displayed):
            item_id = item["item_id"]
            status = item_status(item)
            col_l, col_r = st.columns([6.3, 1.7], vertical_alignment="center")
            with col_l:
                conv_summary = str(item.get("conversion_summary") or "入力: UTF-8 / LF（変換なし）")
                converted = bool(item.get("encoding_converted") or item.get("newline_converted"))
                st.markdown(
                    render_file_row_label(
                        item["filename"],
                        status,
                        conv_summary,
                        converted=converted,
                        show_conversion=False,
                    ),
                    unsafe_allow_html=True,
                )
            with col_r:
                with st.container(**container_align_kwargs(horizontal_alignment="right")):
                    btn_text = "確認・修正" if status == "warn" else "中身を見る"
                    if st.button(btn_text, key=f"detail_btn_{item_id}"):
                        saved_draft = load_item_draft(item_id, current_user.operator_id)
                        if saved_draft is not None and saved_draft != item["anonymized_text"]:
                            st.session_state[f"edit_{item_id}"] = saved_draft
                            st.session_state[f"draft_restored_{item_id}"] = True
                            st.session_state[f"toggle_edit_{item_id}"] = True
                        else:
                            st.session_state[f"edit_{item_id}"] = item["anonymized_text"]
                            st.session_state[f"draft_restored_{item_id}"] = False
                            st.session_state[f"toggle_edit_{item_id}"] = False
                        st.session_state[f"qmemo_{item_id}"] = ""
                        st.session_state.pop(f"confirm_quarantine_{item_id}", None)
                        st.session_state["show_settings"] = False
                        st.session_state["show_help"] = False
                        st.session_state["active_detail_id"] = item_id
                        st.rerun()
            if idx < len(displayed) - 1:
                st.markdown('<hr style="margin:6px 0;border:none;border-top:1px solid #F1F5F9;">', unsafe_allow_html=True)

        st.markdown('<hr style="margin:14px 0 16px 0;border:none;border-top:1px solid #E2E8F0;">', unsafe_allow_html=True)

        usb_mounts = find_usb_mounts()

        if warn_count > 0:
            st.markdown(
                f'<div class="cg-guide-warn">⚠️ 要確認（{warn_count}件）の「確認・修正」を開いて確認してください</div>',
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
                        with st.spinner("USB メモリへ保存しています…"):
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
                        st.session_state["confirm_discard_all"] = False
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
                '<div class="cg-dest-note" style="margin-bottom:10px;">'
                "USB メモリをパソコンに挿してから、下の「USB を再検出」ボタンを押してください。"
                "</div>",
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
                        with st.spinner("ダウンロード用のファイルを準備しています…"):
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
                    st.session_state["download_clicked"] = False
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
                st.session_state["confirm_discard_all"] = False
                st.rerun()

        if st.session_state.get("show_add_uploader", False):
            st.markdown('<hr style="margin:12px 0;border:none;border-top:1px solid #E2E8F0;">', unsafe_allow_html=True)
            _render_file_input_area(
                anonymizer,
                logger,
                current_user,
                app_settings,
                key_prefix="addmore",
                show_drop_hero=False,
            )

        # 破壊的操作「やり直す」は「＋ファイルを追加」から空間分離し、2段階確認を必須化（One-Way Door 保護）
        st.markdown('<hr style="margin:18px 0 12px 0;border:none;border-top:1px dashed #E2E8F0;">', unsafe_allow_html=True)
        if st.session_state.get("confirm_discard_all", False):
            st.markdown(
                '<div class="cg-confirm-box">'
                f"<strong>⚠️ 本当にすべてやり直しますか？（対象：{len(ordered)} 件）</strong><br>"
                "確認・手動修正した内容も含め、この一覧のファイルはすべて取り消されます（USB 内の元ファイルは消えません）。"
                "</div>",
                unsafe_allow_html=True,
            )
            with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
                if st.button("やめる（一覧に戻る）", type="primary", key="cancel_discard_all_btn"):
                    st.session_state["confirm_discard_all"] = False
                    st.rerun()
                if st.button("はい、すべて破棄してやり直す", key="execute_discard_all_btn"):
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
                    st.session_state["confirm_discard_all"] = False
                    st.rerun()
        else:
            with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
                if st.button("最初からやり直す（すべて取り消し）", key="discard_all_btn"):
                    st.session_state["confirm_discard_all"] = True
                    st.rerun()


def render_complete_screen(info: dict[str, Any], logger: AuditLogger) -> None:
    with st.container(border=True):
        st.markdown(
            render_complete_card(
                exported_count=int(info["count"]),
                dest_label=str(info["dest_label"]),
                deleted_src=int(info.get("deleted_src", 0)),
                show_usb_eject_hint=True,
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


def _mark_download_clicked() -> None:
    st.session_state["download_clicked"] = True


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
                on_click=_mark_download_clicked,
            )
        if not st.session_state.get("download_clicked", False):
            st.markdown(
                '<div class="cg-guide-warn" style="margin-top:12px;">'
                "⚠️ 先に上の青い「ファイルを保存する」ボタンを押して、パソコンに保存してください。"
                "</div>",
                unsafe_allow_html=True,
            )
        else:
            st.success("保存ボタンを押しました。パソコンの「ダウンロード」フォルダに保存されているか確認してください。")
        st.write("")
        with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
            if st.button(
                "終了してログアウト（次のユーザーへ）",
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
                st.session_state["download_clicked"] = False
                st.rerun()
