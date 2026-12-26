"""AI CleanGate ファイル詳細モーダル（原文／匿名化後ハイライト・手動修正・隔離・確定）."""

from __future__ import annotations

import html

import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger, ClockAnomalyError
from src.auth import AuthUser
from src.pipeline import quarantine_item, save_item_review
from src.rechecker import recheck_anonymized_text
from src.ui.helpers import (
    container_align_kwargs,
    find_pending_item,
    item_status,
    operator_kwargs,
    render_chips,
)
from src.ui.session import close_detail_dialog, dialog_kwargs
from src.ui_components import (
    SVG_ICONS,
    render_highlighted_anonymized,
    render_highlighted_original,
    render_legend_chips,
    render_status_badge,
)


@st.dialog("ファイル詳細", **dialog_kwargs(close_detail_dialog))
def show_detail_dialog(
    item_id: str,
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
) -> None:
    item = find_pending_item(item_id)
    if item is None:
        st.info("対象のファイルはすでに処理済みです。")
        return

    status = item_status(item)
    conv_summary = str(item.get("conversion_summary") or "入力: UTF-8 / LF（変換なし）")
    converted = bool(item.get("encoding_converted") or item.get("newline_converted"))
    conv_cls = "cg-conv-note is-converted" if converted else "cg-conv-note"
    st.markdown(
        f'<div class="cg-row-label" style="margin-bottom:2px;">'
        f'{render_status_badge(status)}'
        f'<span style="font-size:1.15rem;font-weight:800;">{html.escape(item["filename"])}</span>'
        f"</div>"
        f'<div class="{conv_cls}" style="margin-bottom:8px;">{html.escape(conv_summary)}</div>',
        unsafe_allow_html=True,
    )

    legend_html = render_legend_chips(item.get("entity_counts", {}))
    if legend_html:
        st.markdown(legend_html, unsafe_allow_html=True)

    edit_key = f"edit_{item_id}"
    toggle_key = f"toggle_edit_{item_id}"
    st.session_state.setdefault(edit_key, item["anonymized_text"])
    st.session_state.setdefault(toggle_key, False)

    left_col, right_col = st.columns(2)
    with left_col:
        st.markdown("**原文（色付き箇所がマスク対象）**")
        st.markdown(
            render_highlighted_original(item["original_text"], item.get("matches", [])),
            unsafe_allow_html=True,
        )

    with right_col:
        hdr_l, hdr_r = st.columns([2.2, 1.2], vertical_alignment="center")
        with hdr_l:
            st.markdown("**匿名化後（赤色＝残存疑い）**")
        with hdr_r:
            edit_mode = st.toggle("手動修正", key=toggle_key)

        if edit_mode:
            edited_text = st.text_area(
                "匿名化後テキスト",
                height=360,
                key=edit_key,
                label_visibility="collapsed",
            )
            current_warnings = recheck_anonymized_text(edited_text, anonymizer.dictionary)
        else:
            edited_text = st.session_state[edit_key]
            current_warnings = recheck_anonymized_text(edited_text, anonymizer.dictionary)
            st.markdown(
                render_highlighted_anonymized(edited_text, current_warnings),
                unsafe_allow_html=True,
            )

    if current_warnings:
        st.markdown(
            f'<div class="cg-verdict-warn">{SVG_ICONS["warn"]} '
            f'<span>残存疑い {len(current_warnings)} 件 — 右上の「手動修正」をオンにして書き換えできます</span></div>',
            unsafe_allow_html=True,
        )
        render_chips([w.matched_text for w in current_warnings[:20]], icon="⚠️", css_class="cg-warn-chip")
        if len(current_warnings) > 20:
            st.caption(f"…ほか {len(current_warnings) - 20} 件")
    else:
        st.markdown(
            f'<div class="cg-verdict-pass">{SVG_ICONS["check"]} '
            '<span>自動チェック PASS（残存疑いなし）— 原文と見比べて問題なければ「確認OK」へ</span></div>',
            unsafe_allow_html=True,
        )

    with st.expander("隔離メモを添える（任意）"):
        st.text_input(
            "調査用メモ",
            key=f"qmemo_{item_id}",
            placeholder="例：人名の検出漏れ / 誤変換あり",
            label_visibility="collapsed",
        )

    with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
        if st.button("⚠️ 問題あり（隔離）", key=f"ng_{item_id}"):
            reason_txt = st.session_state.get(f"qmemo_{item_id}", "").strip() or "目視確認により隔離"
            try:
                quarantine_item(
                    item_id,
                    reason_txt,
                    logger,
                    edited_text=edited_text,
                    **operator_kwargs(current_user),
                )
            except ClockAnomalyError as exc:
                st.error(str(exc))
                st.rerun()
                return
            st.session_state.pop(edit_key, None)
            st.session_state["active_detail_id"] = None
            st.rerun()

        if st.button("✓ 確認OK（確定）", type="primary", key=f"ok_{item_id}"):
            save_item_review(item_id, edited_text, local_dict_source=anonymizer.dictionary)
            st.session_state["active_detail_id"] = None
            st.rerun()
