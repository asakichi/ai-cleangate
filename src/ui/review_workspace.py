"""2 ペイン確認・一括保存・やり直しワークスペース画面."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger, ClockAnomalyError
from src.auth import AppSettings, AuthUser
from src.config import USB_OUTPUT_DIRNAME, find_usb_mounts
from src.pipeline import discard_pending_items, finalize_and_export_to_usb
from src.ui.common_flows import render_confirm_action_box
from src.ui.detail_dialog import render_detail_pane
from src.ui.helpers import (
    container_align_kwargs,
    filter_pending_items,
    format_pane_list_item_label,
    operator_kwargs,
    resolve_selected_pending_id,
    select_target_usb,
    sort_items,
    summarize_pending_counts,
)
from src.ui.session import persist_active_detail_draft, set_flash
from src.ui.usb_picker_view import render_usb_direct_picker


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


def _apply_pending_navigation_state(
    ordered: list[dict[str, Any]],
    item_by_id: dict[str, dict[str, Any]],
) -> str:
    """プログラム側からのフィルタ・選択遷移・旧編集状態クリア要求をウィジェット描画前に安全適用する."""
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

    if pending_target and str(pending_target) in item_by_id:
        candidate_displayed = filter_pending_items(ordered, filter_mode)
        if str(pending_target) not in {str(it["item_id"]) for it in candidate_displayed}:
            filter_mode = "all"
            st.session_state["list_filter_mode"] = "all"

    return filter_mode


def _render_review_footer_actions(
    *,
    ordered: list[dict[str, Any]],
    item_by_id: dict[str, dict[str, Any]],
    selected_id: str | None,
    warn_count: int,
    unreviewed_count: int,
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
) -> None:
    """下部アクションバー（USB 保存・ファイル追加・全やり直し確認）を描画する."""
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
    else:
        st.markdown(
            '<div class="cg-dest-note cg-dest-note-top">'
            "USB メモリをパソコンに挿してから、「USB を再検出」ボタンを押してください。"
            "</div>",
            unsafe_allow_html=True,
        )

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
        render_usb_direct_picker(
            anonymizer,
            logger,
            current_user,
            app_settings,
            key_prefix="addmore",
        )

    if confirm_discard_open:
        decision = render_confirm_action_box(
            f"本当にすべてやり直しますか？（対象：{len(ordered)} 件）",
            "確認・手動修正した内容も含め、この一覧のファイルはすべて取り消されます（USB 内の元ファイルは消えません）。",
            cancel_label="やめる（一覧に戻る）",
            confirm_label="はい、すべて破棄してやり直す",
            cancel_key="cancel_discard_all_btn",
            confirm_key="execute_discard_all_btn",
        )
        if decision == "cancel":
            st.session_state["confirm_discard_all"] = False
            st.rerun()
        elif decision == "confirm":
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


def render_list_screen(
    pending_items: list[dict[str, Any]],
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
) -> None:
    """2 ペイン確認画面（左：絞り込み一覧、右：原文/匿名化対比、下：一括保存）を描画する."""
    ordered = sort_items(pending_items)
    total_count, warn_count, auto_count, done_count = summarize_pending_counts(ordered)
    unreviewed_count = total_count - done_count
    item_by_id = {str(it["item_id"]): it for it in ordered}
    index_by_id = {str(it["item_id"]): idx + 1 for idx, it in enumerate(ordered)}

    _apply_pending_navigation_state(ordered, item_by_id)

    # ワイド確認画面マーカー（minimal.css の :has(.cg-review-workspace) でウィンドウ全幅 max-width: 100% へ拡張）
    st.markdown('<div class="cg-review-workspace"></div>', unsafe_allow_html=True)

    with st.container(border=True):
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
        _render_review_footer_actions(
            ordered=ordered,
            item_by_id=item_by_id,
            selected_id=selected_id,
            warn_count=warn_count,
            unreviewed_count=unreviewed_count,
            anonymizer=anonymizer,
            logger=logger,
            current_user=current_user,
            app_settings=app_settings,
        )
