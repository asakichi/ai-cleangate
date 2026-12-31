"""AI CleanGate ファイル詳細モーダル（原文／匿名化後ハイライト・手動修正・隔離・確定）."""

from __future__ import annotations

import html
import time

import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger, ClockAnomalyError
from src.auth import AuthUser
from src.pipeline import quarantine_item, save_item_draft, save_item_review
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
    st.markdown(
        f'<div class="cg-row-label" style="margin-bottom:6px;">'
        f'{render_status_badge(status)}'
        f'<span style="font-size:1.15rem;font-weight:800;">{html.escape(item["filename"])}</span>'
        f"</div>",
        unsafe_allow_html=True,
    )

    draft_restored_key = f"draft_restored_{item_id}"
    if st.session_state.get(draft_restored_key):
        st.info("💾 前回の手動修正の途中内容を復元しました。続きから編集・確定できます。")

    custom_entity_styles = anonymizer.dictionary.entity_style_map()
    legend_html = render_legend_chips(
        item.get("entity_counts", {}),
        extra_entity_styles=custom_entity_styles,
    )
    if legend_html:
        st.markdown(legend_html, unsafe_allow_html=True)

    edit_key = f"edit_{item_id}"
    toggle_key = f"toggle_edit_{item_id}"
    st.session_state.setdefault(edit_key, item["anonymized_text"])
    st.session_state.setdefault(toggle_key, False)

    def _on_edit_text_change() -> None:
        st.session_state["last_activity_ts"] = time.time()
        save_item_draft(item_id, str(st.session_state.get(edit_key, "")), current_user.operator_id)

    left_col, right_col = st.columns(2)
    with left_col:
        st.markdown("**原文（色付き箇所が自動で隠された部分）**")
        st.markdown(
            render_highlighted_original(
                item["original_text"],
                item.get("matches", []),
                extra_entity_styles=custom_entity_styles,
            ),
            unsafe_allow_html=True,
        )

    with right_col:
        hdr_l, hdr_r = st.columns([2.2, 1.2], vertical_alignment="center")
        with hdr_l:
            st.markdown("**匿名化後（赤枠＝確認が必要）**")
        with hdr_r:
            edit_mode = st.toggle("手動修正", key=toggle_key)

        if edit_mode:
            st.caption(
                "💡 残っている個人情報を `[氏名]`・`[電話]`・`〇〇` に書き換えるか削除してください。"
                "修正内容は自動保存されます。"
            )
            edited_text = st.text_area(
                "匿名化後テキスト",
                height=330,
                key=edit_key,
                label_visibility="collapsed",
                on_change=_on_edit_text_change,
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
        guide_suffix = (
            "下の「まとめて置き換え」か上の欄で直接書き換えてください"
            if edit_mode
            else "右上の「手動修正」をオンにして書き換えできます"
        )
        st.markdown(
            f'<div class="cg-verdict-warn">{SVG_ICONS["warn"]} '
            f'<span>残存疑い {len(current_warnings)} 件 — {guide_suffix}</span></div>',
            unsafe_allow_html=True,
        )
        render_chips([w.matched_text for w in current_warnings[:20]], icon="⚠️", css_class="cg-warn-chip")
        if len(current_warnings) > 20:
            st.caption(f"…ほか {len(current_warnings) - 20} 件")

        if edit_mode:
            with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="left")):
                if st.button(
                    f"残存疑い {len(current_warnings)} 件をまとめて [マスク済] に置き換える",
                    key=f"bulk_mask_btn_{item_id}",
                ):
                    new_text = edited_text
                    for w in sorted(current_warnings, key=lambda x: x.start, reverse=True):
                        new_text = new_text[: w.start] + "[マスク済]" + new_text[w.end :]
                    st.session_state[edit_key] = new_text
                    st.session_state["last_activity_ts"] = time.time()
                    save_item_draft(item_id, new_text, current_user.operator_id)
                    st.rerun()
                if st.button("入力内容を再チェック", key=f"recheck_btn_{item_id}"):
                    st.session_state["last_activity_ts"] = time.time()
                    save_item_draft(item_id, edited_text, current_user.operator_id)
                    st.rerun()
    else:
        st.markdown(
            f'<div class="cg-verdict-pass">{SVG_ICONS["check"]} '
            '<span>自動チェック PASS（残存疑いなし）— 原文と見比べて問題なければ「✓ 確認OK（確定）」へ</span></div>',
            unsafe_allow_html=True,
        )

    # 残存疑いが 1 件以上残っている場合は誤確定防止の確認チェックを必須化（ポカヨケ）
    warn_ack_ok = True
    if current_warnings:
        warn_ack_ok = st.checkbox(
            f"上記の赤枠（{len(current_warnings)}件）を確認し、個人情報ではない（誤検出である）ことを確認しました",
            value=False,
            key=f"confirm_warn_ok_{item_id}",
        )

    with st.expander("隔離メモを添える・ファイル技術情報を見る（任意）"):
        st.text_input(
            "調査用メモ（隔離する場合に入力）",
            key=f"qmemo_{item_id}",
            placeholder="例：人名の検出漏れ / 誤変換あり",
        )
        st.caption(f"ファイル変換情報：{conv_summary}")

    confirm_q_key = f"confirm_quarantine_{item_id}"
    if st.session_state.get(confirm_q_key, False):
        st.markdown(
            '<div class="cg-confirm-box">'
            "<strong>⚠️ このファイルを隔離して作業一覧から外しますか？</strong><br>"
            "隔離したファイルは USB の通常出力には含まれません（あとで「⚙️ 設定」から確認・書き出しできます）。"
            "</div>",
            unsafe_allow_html=True,
        )
        with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
            if st.button("やめる（元の画面に戻る）", type="primary", key=f"cancel_ng_{item_id}"):
                st.session_state[confirm_q_key] = False
                st.rerun()
            if st.button("はい、このファイルを隔離する", key=f"exec_ng_{item_id}"):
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
                st.session_state.pop(draft_restored_key, None)
                st.session_state.pop(confirm_q_key, None)
                st.session_state["active_detail_id"] = None
                st.rerun()
    else:
        with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
            if st.button("⚠️ 問題あり（隔離）", key=f"ng_{item_id}"):
                st.session_state[confirm_q_key] = True
                st.rerun()

            if st.button(
                "✓ 確認OK（確定）",
                type="primary",
                disabled=not warn_ack_ok,
                key=f"ok_{item_id}",
            ):
                save_item_review(item_id, edited_text, local_dict_source=anonymizer.dictionary)
                st.session_state.pop(draft_restored_key, None)
                st.session_state["active_detail_id"] = None
                st.rerun()
