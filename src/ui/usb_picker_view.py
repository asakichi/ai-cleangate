"""オフライン専用機向け USB ファイル直接選択・安全な取り外し UI コンポーネント."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger
from src.auth import AppSettings, AuthUser
from src.config import find_usb_mounts
from src.priv_helper import execute_usb_eject, is_privd_available
from src.ui.helpers import (
    USB_ALL_FOLDERS_KEY,
    USB_PICKER_MAX_FILES,
    apply_usb_range_selection,
    build_usb_folder_options,
    build_usb_picker_rows,
    container_align_kwargs,
    discover_usb_input_files_with_limit,
    filter_usb_files_by_folder,
    process_usb_selected_files,
)


def render_usb_eject_buttons(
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


def render_usb_eject_flash() -> None:
    """直前の USB 安全取り外し結果フラッシュを表示する."""
    eject_flash = st.session_state.pop("usb_eject_flash", None)
    if isinstance(eject_flash, tuple) and len(eject_flash) == 2:
        ok_flag, flash_msg = eject_flash
        if ok_flag:
            st.success(str(flash_msg))
        else:
            st.error(str(flash_msg))


def _render_usb_range_selector(
    *,
    key_prefix: str,
    sel_key: str,
    editor_nonce_key: str,
    visible_paths: list[Path],
    selected_set: set[str],
) -> None:
    """表示中ファイル群に対する番号範囲の一括選択／解除 UI."""
    visible_count = len(visible_paths)
    if visible_count < 2:
        return
    with st.expander("🔢 番号の範囲でまとめて選ぶ（例：1番〜100番）", expanded=False):
        start_key = f"{key_prefix}_usb_range_start"
        end_key = f"{key_prefix}_usb_range_end"
        cur_start = int(st.session_state.get(start_key, 1))
        cur_end = int(st.session_state.get(end_key, min(100, visible_count)))
        st.session_state[start_key] = max(1, min(cur_start, visible_count))
        st.session_state[end_key] = max(1, min(cur_end, visible_count))

        r1, r2, r3 = st.columns([2.2, 2.2, 5.6], vertical_alignment="bottom")
        with r1:
            range_start = st.number_input("開始番号", min_value=1, max_value=visible_count, step=1, key=start_key)
        with r2:
            range_end = st.number_input("終了番号", min_value=1, max_value=visible_count, step=1, key=end_key)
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


def _render_usb_selection_summary(
    *,
    key_prefix: str,
    sel_key: str,
    editor_nonce_key: str,
    picked_count: int,
    visible_selected_count: int,
    total_files: int,
    visible_count: int,
    is_all_folders: bool,
    is_truncated: bool,
) -> None:
    """選択件数サマリー・他フォルダ選択時の一括解除・上限警告を表示する."""
    other_selected_count = picked_count - visible_selected_count
    if other_selected_count > 0:
        sum_l, sum_r = st.columns([6.8, 3.2], vertical_alignment="center")
        with sum_l:
            st.markdown(
                '<div class="cg-usb-sel-summary cg-usb-sel-summary-left">'
                f"選択中：<strong>合計 {picked_count} 件</strong>"
                f"（表示中 {visible_selected_count} 件 ＋ 他フォルダ {other_selected_count} 件）"
                "</div>",
                unsafe_allow_html=True,
            )
        with sum_r:
            with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="right")):
                if st.button(
                    f"すべての選択を解除（{picked_count}件）",
                    key=f"{key_prefix}_usb_clear_all_folders_btn",
                ):
                    st.session_state[sel_key] = set()
                    st.session_state[editor_nonce_key] = int(st.session_state.get(editor_nonce_key, 0)) + 1
                    st.rerun()
    else:
        scope_note = f"全 {total_files} 件" if is_all_folders else f"表示中 {visible_count} 件"
        st.markdown(
            f'<div class="cg-usb-sel-summary">選択中：<strong>{picked_count} 件</strong> ／ {scope_note}</div>',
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


def render_usb_direct_picker(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
    *,
    key_prefix: str,
) -> None:
    """接続中 USB 内の対応ファイルをフォルダ絞り込み・一括選択・番号範囲・個別チェックで取り込む UI."""
    render_usb_eject_flash()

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
                render_usb_eject_buttons(usb_mounts, logger, current_user, key_prefix=f"{key_prefix}_head")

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

        _render_usb_range_selector(
            key_prefix=key_prefix,
            sel_key=sel_key,
            editor_nonce_key=editor_nonce_key,
            visible_paths=visible_paths,
            selected_set=selected_set,
        )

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
        _render_usb_selection_summary(
            key_prefix=key_prefix,
            sel_key=sel_key,
            editor_nonce_key=editor_nonce_key,
            picked_count=len(picked),
            visible_selected_count=len(visible_checked_strs),
            total_files=total_files,
            visible_count=visible_count,
            is_all_folders=is_all_folders,
            is_truncated=is_truncated,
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
            render_usb_eject_buttons(usb_mounts, logger, current_user, key_prefix=f"{key_prefix}_empty")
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
