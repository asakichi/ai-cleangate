"""AI CleanGate メイン業務画面（USB ファイル選択・一覧確認・保存完了）."""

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
    finalize_and_export_to_usb,
    list_error_files,
)
from src.priv_helper import (
    BootkeyStatus,
    execute_power_action,
    execute_usb_eject,
    format_bootkey_display_label,
    is_privd_available,
    request_bootkey_status,
)
from src.ui.detail_dialog import render_detail_pane
from src.ui.helpers import (
    USB_ALL_FOLDERS_KEY,
    USB_PICKER_MAX_FILES,
    apply_usb_range_selection,
    build_usb_folder_options,
    build_usb_picker_rows,
    container_align_kwargs,
    discover_usb_input_files_with_limit,
    filter_pending_items,
    filter_usb_files_by_folder,
    format_pane_list_item_label,
    operator_kwargs,
    process_usb_selected_files,
    resolve_selected_pending_id,
    select_target_usb,
    sort_items,
    summarize_pending_counts,
)
from src.ui.session import (
    close_bootkey_reminder_dialog,
    close_help_dialog,
    dialog_kwargs,
    logout_and_lock,
    set_flash,
    persist_active_detail_draft,
)
from src.ui_components import (
    render_clock_reminder_banner,
    render_complete_card,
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
            st.session_state["show_dict_dialog"] = False
            st.session_state["show_admin_dialog"] = False
            st.session_state["show_help"] = False
            st.session_state["power_confirm_mode"] = "poweroff"
            st.rerun()
        if st.button("🔄 再起動する", key="power_req_reboot_btn", disabled=not priv_ok):
            st.session_state["show_dict_dialog"] = False
            st.session_state["show_admin_dialog"] = False
            st.session_state["show_help"] = False
            st.session_state["power_confirm_mode"] = "reboot"
            st.rerun()
        if not priv_ok:
            st.caption("※専用端末モード（Ubuntu 本番・評価機）の稼働時に有効です。")


def _render_usb_eject_buttons(
    usb_mounts: list[Path],
    logger: AuditLogger,
    current_user: AuthUser | None,
    *,
    key_prefix: str,
) -> None:
    """キオスク稼働時に接続中 USB の安全な取り外しボタンを表示する."""
    if not usb_mounts or not is_privd_available():
        return
    if len(usb_mounts) == 1:
        target = usb_mounts[0]
        if st.button("⏏️ USB を安全に取り外す", key=f"{key_prefix}_usb_eject_btn"):
            res = execute_usb_eject(target, logger, current_user)
            st.session_state["usb_eject_flash"] = (res.ok, res.message)
            st.rerun()
    else:
        for idx, mount in enumerate(usb_mounts):
            label = mount.name or f"USB-{idx + 1}"
            if st.button(f"⏏️ {label} を安全に取り外す", key=f"{key_prefix}_usb_eject_btn_{idx}"):
                res = execute_usb_eject(mount, logger, current_user)
                st.session_state["usb_eject_flash"] = (res.ok, res.message)
                st.rerun()


def _render_usb_direct_picker(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
    *,
    key_prefix: str,
) -> None:
    """接続中 USB 内の対応ファイルをフォルダ絞り込み・一括選択・番号範囲・個別チェックで取り込む UI."""
    eject_flash = st.session_state.pop("usb_eject_flash", None)
    if isinstance(eject_flash, tuple) and len(eject_flash) == 2:
        ok_flag, flash_msg = eject_flash
        if ok_flag:
            st.success(str(flash_msg))
        else:
            st.error(str(flash_msg))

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
                _render_usb_eject_buttons(usb_mounts, logger, current_user, key_prefix=f"{key_prefix}_head")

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
            "対応ファイル（Word / Excel / PDF / テキスト）を入れた USB メモリを挿し、下の「USB を再読み込み」を押してください。"
            "</div>"
            "</div>",
            unsafe_allow_html=True,
        )
        with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
            if st.button("🔄 USB を再読み込み", key=f"{key_prefix}_usb_empty_reload_btn"):
                st.rerun()
            _render_usb_eject_buttons(usb_mounts, logger, current_user, key_prefix=f"{key_prefix}_empty")
    else:
        st.markdown(
            '<div class="cg-usb-empty-card">'
            '<div class="cg-usb-empty-title">💾 USB メモリをパソコンに挿してください</div>'
            '<div class="cg-usb-empty-sub">'
            "USB メモリを挿してから下の「USB を探す」を押すと、フォルダごと・複数ファイルをまとめて選べます。"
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
                        st.session_state["show_help"] = False
                        st.session_state["show_admin_dialog"] = False
                        st.session_state["show_dict_dialog"] = True
                        st.rerun()
                    if current_user.is_admin:
                        if st.button(
                            "⚙️ 管理・保守",
                            key="open_admin_btn",
                            help="管理者専用メニュー（ユーザー管理・動作設定・監査ログ・時計・バックアップ・端末保守）を開く",
                        ):
                            persist_active_detail_draft()
                            st.session_state["power_confirm_mode"] = None
                            st.session_state["show_help"] = False
                            st.session_state["show_dict_dialog"] = False
                            st.session_state["settings_focus_clock"] = False
                            st.session_state["settings_focus_bcp"] = False
                            st.session_state["show_admin_dialog"] = True
                            st.rerun()
                    if st.button(
                        "❓ 困ったとき",
                        key="open_help_btn",
                        help="かんたん使い方・トラブル対処を開く",
                    ):
                        persist_active_detail_draft()
                        st.session_state["power_confirm_mode"] = None
                        st.session_state["show_dict_dialog"] = False
                        st.session_state["show_admin_dialog"] = False
                        st.session_state["show_help"] = True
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
                    st.session_state["show_help"] = True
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
                st.session_state["show_dict_dialog"] = False
                st.session_state["settings_focus_clock"] = True
                st.session_state["show_admin_dialog"] = True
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
                st.session_state["show_dict_dialog"] = False
                st.session_state["settings_focus_clock"] = True
                st.session_state["show_admin_dialog"] = True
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


def _reset_review_pane_state() -> None:
    """保存完了・全破棄時に 2 ペイン確認画面の選択・フィルタ状態を次リラン先頭でリセット予約する."""
    st.session_state["active_detail_id"] = None
    st.session_state["_pending_detail_id"] = ""
    st.session_state["_pending_filter_mode"] = "all"
    st.session_state.pop("_initialized_detail_id", None)
    st.session_state.pop("review_flash_notice", None)


def _sync_radio_selection_to_active() -> None:
    """左ペインのラジオ選択変更を active_detail_id へ反映する（変更前の編集中ドラフトも退避）."""
    persist_active_detail_draft()
    chosen = st.session_state.get("pane_file_radio")
    if chosen:
        st.session_state["active_detail_id"] = str(chosen)


def render_list_screen(
    pending_items: list[dict[str, Any]],
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
) -> None:
    ordered = sort_items(pending_items)
    total_count, warn_count, auto_count, done_count = summarize_pending_counts(ordered)
    unreviewed_count = total_count - done_count
    item_by_id = {str(it["item_id"]): it for it in ordered}
    index_by_id = {str(it["item_id"]): idx + 1 for idx, it in enumerate(ordered)}

    # プログラム側からのフィルタ・選択遷移・旧編集状態クリア要求をウィジェット描画前に安全適用
    pending_clear_id = st.session_state.pop("_pending_clear_item_id", None)
    if pending_clear_id:
        for key in (
            f"edit_{pending_clear_id}",
            f"_pending_edit_text_{pending_clear_id}",
            f"draft_restored_{pending_clear_id}",
            f"toggle_edit_{pending_clear_id}",
            f"confirm_quarantine_{pending_clear_id}",
            f"confirm_warn_ok_{pending_clear_id}",
            f"qmemo_{pending_clear_id}",
        ):
            st.session_state.pop(key, None)
        if st.session_state.get("_initialized_detail_id") == str(pending_clear_id):
            st.session_state.pop("_initialized_detail_id", None)

    pending_filter = st.session_state.pop("_pending_filter_mode", None)
    if pending_filter in {"all", "unreviewed", "warn"}:
        st.session_state["list_filter_mode"] = pending_filter

    pending_target = st.session_state.pop("_pending_detail_id", None)
    if pending_target is not None:
        st.session_state["active_detail_id"] = str(pending_target) if pending_target else None

    filter_mode = str(st.session_state.get("list_filter_mode", "all"))
    if filter_mode not in {"all", "unreviewed", "warn"}:
        filter_mode = "all"
        st.session_state["list_filter_mode"] = "all"

    # 遷移先が現在の絞り込み条件に含まれない場合は自動で「すべて」へ戻して右ペインと整合させる
    if pending_target and str(pending_target) in item_by_id:
        candidate_displayed = filter_pending_items(ordered, filter_mode)
        if str(pending_target) not in {str(it["item_id"]) for it in candidate_displayed}:
            filter_mode = "all"
            st.session_state["list_filter_mode"] = "all"

    # ワイド確認画面マーカー（minimal.css の :has(.cg-review-workspace) でウィンドウ全幅 max-width: 100% へ拡張）
    st.markdown('<div class="cg-review-workspace"></div>', unsafe_allow_html=True)

    with st.container(border=True):
        # 全体サマリーバー（自動チェック済と人間による確認済を独立軸で表示）
        st.markdown(
            '<div class="cg-summary-bar">'
            f"<span>処理待ち <strong>全 {total_count} 件</strong></span>"
            f'<span class="cg-sum-sep">｜</span>'
            f'<span class="cg-sum-warn">⚠️ 要確認 {warn_count} 件</span>'
            f'<span class="cg-sum-auto">✓ 自動チェック済 {auto_count} 件</span>'
            f'<span class="cg-sum-done">✓ 確認済 {done_count} 件</span>'
            "</div>",
            unsafe_allow_html=True,
        )

        pane_left, pane_right = st.columns([2.4, 7.6], gap="medium")

        with pane_left:
            st.markdown('<div class="cg-pane-section-title">ファイル一覧</div>', unsafe_allow_html=True)
            filter_labels = {
                "all": f"すべて（{total_count}件）",
                "unreviewed": f"未確認のみ（{unreviewed_count}件）",
                "warn": f"⚠️ 要確認のみ（{warn_count}件）",
            }
            filter_mode = st.selectbox(
                "表示絞り込み",
                options=["all", "unreviewed", "warn"],
                format_func=lambda k: filter_labels[k],
                key="list_filter_mode",
                label_visibility="collapsed",
            )
            displayed = filter_pending_items(ordered, filter_mode)
            displayed_ids = [str(it["item_id"]) for it in displayed]

            selected_id = resolve_selected_pending_id(displayed, st.session_state.get("active_detail_id"))
            st.session_state["active_detail_id"] = selected_id

            if displayed_ids and selected_id is not None:
                st.session_state["pane_file_radio"] = selected_id
                with st.container(height=460, border=False):
                    st.markdown('<div class="cg-pane-list-scope"></div>', unsafe_allow_html=True)
                    st.radio(
                        "確認するファイル",
                        options=displayed_ids,
                        format_func=lambda iid: format_pane_list_item_label(index_by_id[iid], item_by_id[iid]),
                        key="pane_file_radio",
                        label_visibility="collapsed",
                        on_change=_sync_radio_selection_to_active,
                    )
            else:
                empty_msg = (
                    "「⚠️ 要確認」のファイルはありません。"
                    if filter_mode == "warn"
                    else "未確認のファイルはありません（全件確認済）。"
                )
                st.markdown(
                    f'<div class="cg-pane-empty-filter">{html.escape(empty_msg)}</div>',
                    unsafe_allow_html=True,
                )
                if st.button("すべて表示に戻す", key="pane_reset_filter_btn"):
                    st.session_state["_pending_filter_mode"] = "all"
                    st.session_state["_pending_detail_id"] = resolve_selected_pending_id(ordered, None)
                    st.rerun()

        with pane_right:
            if selected_id is not None and selected_id in item_by_id:
                render_detail_pane(
                    item_by_id[selected_id],
                    ordered,
                    anonymizer,
                    logger,
                    current_user,
                )
            else:
                st.markdown(
                    '<div class="cg-pane-empty-filter">'
                    "現在の絞り込み条件に該当するファイルはありません。<br>"
                    "左側の絞り込みを「すべて」に戻すと、各ファイルの中身を確認できます。"
                    "</div>",
                    unsafe_allow_html=True,
                )

        st.markdown('<hr class="cg-section-hr">', unsafe_allow_html=True)

        usb_mounts = find_usb_mounts()
        target_usb: Path | None = None

        if warn_count > 0:
            st.markdown(
                f'<div class="cg-guide-warn">⚠️ 要確認（{warn_count}件）を右の画面で確認・修正してから保存してください</div>',
                unsafe_allow_html=True,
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
        else:
            st.markdown(
                '<div class="cg-dest-note cg-dest-note-top">'
                "USB メモリをパソコンに挿してから、「USB を再検出」ボタンを押してください。"
                "</div>",
                unsafe_allow_html=True,
            )

        # 下部アクションを1行へ統合（左: 保存・追加の日常操作 ／ 右端: 破壊的操作を水平分離＋2段階確認必須）
        confirm_discard_open = bool(st.session_state.get("confirm_discard_all", False))
        show_add_uploader = bool(st.session_state.get("show_add_uploader", False))
        selected_item = item_by_id.get(selected_id) if selected_id is not None else None
        selected_confirm_quarantine = bool(
            selected_id is not None and st.session_state.get(f"confirm_quarantine_{selected_id}", False)
        )
        selected_has_unsaved_edit = bool(
            selected_item is not None
            and str(st.session_state.get(f"edit_{selected_id}", selected_item["anonymized_text"]))
            != selected_item["anonymized_text"]
        )
        # 1画面1主アクション原則：全件確認済かつ確認ダイアログ・追加展開・未保存編集がない場合のみ下部保存を Primary へ昇格
        footer_primary_type = (
            "primary"
            if (
                warn_count == 0
                and unreviewed_count == 0
                and not confirm_discard_open
                and not show_add_uploader
                and not selected_confirm_quarantine
                and not selected_has_unsaved_edit
            )
            else "secondary"
        )
        act_left, act_right = st.columns([6.5, 3.5], vertical_alignment="center")
        with act_left:
            with st.container(
                **container_align_kwargs(
                    horizontal=True,
                    horizontal_alignment="left",
                    vertical_alignment="center",
                )
            ):
                if warn_count > 0:
                    st.button(
                        f"USB に保存（{len(ordered)}件）",
                        type="secondary",
                        disabled=True,
                        key="save_to_usb_disabled_btn",
                    )
                elif target_usb is not None:
                    if st.button(
                        f"USB に保存（{len(ordered)}件）",
                        type=footer_primary_type,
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
                            _reset_review_pane_state()
                            st.rerun()
                        except (OSError, ClockAnomalyError) as exc:
                            st.error(f"USB への保存に失敗しました: {exc}")
                else:
                    if st.button("USB を再検出", type=footer_primary_type, key="rescan_usb_btn"):
                        st.rerun()

                if st.button("＋ ファイルを追加", key="toggle_add_more"):
                    next_open = not show_add_uploader
                    st.session_state["show_add_uploader"] = next_open
                    if next_open:
                        st.session_state["confirm_discard_all"] = False
                        for qk in [k for k in st.session_state if str(k).startswith("confirm_quarantine_")]:
                            st.session_state.pop(qk, None)
                    st.rerun()

        with act_right:
            with st.container(
                **container_align_kwargs(
                    horizontal=True,
                    horizontal_alignment="right",
                    vertical_alignment="center",
                )
            ):
                if st.button(
                    "最初からやり直す（すべて取り消し）",
                    key="discard_all_btn",
                    disabled=confirm_discard_open,
                ):
                    st.session_state["confirm_discard_all"] = True
                    st.session_state["show_add_uploader"] = False
                    for qk in [k for k in st.session_state if str(k).startswith("confirm_quarantine_")]:
                        st.session_state.pop(qk, None)
                    st.rerun()

        if warn_count == 0 and target_usb is not None:
            usb_label = target_usb.name or "USB"
            st.markdown(
                f'<div class="cg-dest-note cg-dest-note-left">'
                f"保存先：{html.escape(usb_label)} / {USB_OUTPUT_DIRNAME}</div>",
                unsafe_allow_html=True,
            )

        if show_add_uploader:
            st.markdown('<hr class="cg-section-hr cg-section-hr-compact">', unsafe_allow_html=True)
            _render_file_input_area(
                anonymizer,
                logger,
                current_user,
                app_settings,
                key_prefix="addmore",
            )

        if confirm_discard_open:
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
                        set_flash("workspace", "error", str(exc))
                        st.rerun()
                        return
                    st.session_state["show_add_uploader"] = False
                    st.session_state["confirm_discard_all"] = False
                    _reset_review_pane_state()
                    st.rerun()


def render_complete_screen(
    info: dict[str, Any],
    logger: AuditLogger,
    current_user: AuthUser | None = None,
) -> None:
    eject_flash = st.session_state.pop("usb_eject_flash", None)
    if isinstance(eject_flash, tuple) and len(eject_flash) == 2:
        ok_flag, flash_msg = eject_flash
        if ok_flag:
            st.success(str(flash_msg))
        else:
            st.error(str(flash_msg))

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
            _render_usb_eject_buttons(usb_mounts, logger, current_user, key_prefix="complete")
            if st.button("続けて別のファイルを処理する", key="next_work_btn"):
                st.session_state.pop("completed_info", None)
                st.rerun()

    err_files = list_error_files()
    writable_usb_mounts = find_usb_mounts(require_writable=True)
    if err_files and writable_usb_mounts:
        st.write("")
        with st.container(**container_align_kwargs(horizontal_alignment="center")):
            if st.button(
                f"隔離ファイル（{len(err_files)}件）を USB へ書き出す",
                key="done_export_err",
            ):
                try:
                    cnt, dest = export_quarantined_to_usb_root(writable_usb_mounts[0])
                    st.success(f"{cnt} 件を {dest.name} へ書き出しました。")
                except OSError as exc:
                    st.error(f"書き出しに失敗しました: {exc}")
