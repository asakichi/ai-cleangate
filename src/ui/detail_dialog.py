"""AI CleanGate ファイル詳細ペイン（原文／匿名化後ハイライト・手動修正・隔離・連続確定）."""

from __future__ import annotations

import html
import time
from typing import Any, Sequence

import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger, ClockAnomalyError
from src.auth import AuthUser
from src.pipeline import load_item_draft, quarantine_item, save_item_draft, save_item_review
from src.rechecker import recheck_anonymized_text
from src.ui.helpers import (
    container_align_kwargs,
    find_next_item_id,
    find_pending_item,
    item_status,
    operator_kwargs,
    render_hidden_html_script,
)
from src.ui.session import close_detail_dialog, dialog_kwargs, set_flash
from src.ui.warning_jump import (
    build_warning_jump_script,
    build_warning_jump_targets,
    normalize_jump_item_id,
    render_warning_jump_bar,
    render_warning_jump_chips,
)
from src.ui_components import (
    SVG_ICONS,
    render_highlighted_anonymized,
    render_highlighted_original,
    render_legend_chips,
    render_status_badge,
)


def prepare_detail_item_state(
    item: dict[str, Any],
    operator_id: str,
    *,
    previous_item_id: str | None = None,
) -> None:
    """右ペインへ表示するファイルの編集状態・ドラフト復元を準備し、直前ファイルの途中編集を退避する."""
    item_id = str(item["item_id"])

    if previous_item_id and str(previous_item_id) != item_id:
        prev_id = str(previous_item_id)
        prev_edit_key = f"edit_{prev_id}"
        if prev_edit_key in st.session_state and isinstance(st.session_state[prev_edit_key], str):
            save_item_draft(prev_id, st.session_state[prev_edit_key], operator_id)
        st.session_state.pop(f"confirm_quarantine_{prev_id}", None)
        st.session_state.pop(f"_pending_edit_text_{prev_id}", None)

    edit_key = f"edit_{item_id}"
    draft_restored_key = f"draft_restored_{item_id}"
    toggle_key = f"toggle_edit_{item_id}"
    if st.session_state.get("_initialized_detail_id") != item_id or edit_key not in st.session_state:
        saved_draft = load_item_draft(item_id, operator_id)
        if saved_draft is not None and saved_draft != item["anonymized_text"]:
            st.session_state[edit_key] = saved_draft
            st.session_state[draft_restored_key] = True
            st.session_state[toggle_key] = True
        else:
            st.session_state[edit_key] = item["anonymized_text"]
            st.session_state[draft_restored_key] = False
            st.session_state[toggle_key] = False
        st.session_state.setdefault(f"qmemo_{item_id}", "")
        st.session_state.pop(f"confirm_quarantine_{item_id}", None)
        st.session_state["_initialized_detail_id"] = item_id

    # 一括置換ボタン等からの本文更新予約を st.text_area 生成前に安全適用する
    pending_edit_text = st.session_state.pop(f"_pending_edit_text_{item_id}", None)
    if isinstance(pending_edit_text, str):
        st.session_state[edit_key] = pending_edit_text


def _schedule_item_widget_reset(item_id: str) -> None:
    """確定・隔離後に当該アイテムの編集状態を次リラン先頭（ウィジェット描画前）でリセット予約する."""
    st.session_state["_pending_clear_item_id"] = str(item_id)
    if st.session_state.get("_initialized_detail_id") == str(item_id):
        st.session_state.pop("_initialized_detail_id", None)


def render_detail_pane(
    item: dict[str, Any],
    ordered_items: Sequence[dict[str, Any]],
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
) -> None:
    """2ペイン右側へ選択中ファイルの原文／匿名化後比較・手動修正・2系統連続確定を描画する."""
    item_id = str(item["item_id"])
    prepare_detail_item_state(
        item,
        current_user.operator_id,
        previous_item_id=st.session_state.get("_initialized_detail_id"),
    )

    flash_notice = st.session_state.pop("review_flash_notice", None)
    if flash_notice:
        st.success(str(flash_notice))

    ordered_ids = [str(it["item_id"]) for it in ordered_items]
    cur_pos = (ordered_ids.index(item_id) + 1) if item_id in ordered_ids else 1
    total_count = len(ordered_ids)
    prev_id = find_next_item_id(ordered_items, item_id, mode="prev")
    next_id = find_next_item_id(ordered_items, item_id, mode="next")
    next_unreviewed_id = find_next_item_id(ordered_items, item_id, mode="unreviewed")
    next_warn_id = find_next_item_id(ordered_items, item_id, mode="warn")

    status = item_status(item)
    hdr_left, hdr_right = st.columns([6.6, 3.4], vertical_alignment="center")
    with hdr_left:
        st.markdown(
            f'<div class="cg-row-label cg-pane-detail-header">'
            f"{render_status_badge(status)}"
            f'<span class="cg-pane-detail-filename">{html.escape(item["filename"])}</span>'
            f'<span class="cg-pane-pos-pill">{cur_pos} / {total_count}</span>'
            "</div>",
            unsafe_allow_html=True,
        )
    with hdr_right:
        with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="right")):
            if st.button("← 前へ", key=f"pane_prev_btn_{item_id}", disabled=prev_id is None):
                st.session_state["_pending_detail_id"] = prev_id
                st.rerun()
            if st.button("次へ →", key=f"pane_next_btn_{item_id}", disabled=next_id is None):
                st.session_state["_pending_detail_id"] = next_id
                st.rerun()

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

    current_text = str(st.session_state.get(edit_key, item["anonymized_text"]))
    current_warnings = recheck_anonymized_text(current_text, anonymizer.dictionary)
    jump_targets = build_warning_jump_targets(
        item["original_text"],
        item.get("matches", []),
        current_text,
        current_warnings,
    )

    if jump_targets:
        st.markdown(render_warning_jump_bar(item_id, jump_targets), unsafe_allow_html=True)

    left_col, right_col = st.columns(2)
    with left_col:
        st.markdown("**原文（色付き箇所が自動で隠された部分）**")
        st.markdown(
            render_highlighted_original(
                item["original_text"],
                item.get("matches", []),
                extra_entity_styles=custom_entity_styles,
                jump_targets=jump_targets if jump_targets else None,
                pane_item_id=item_id,
            ),
            unsafe_allow_html=True,
        )

    with right_col:
        with st.container(
            **container_align_kwargs(
                horizontal=True,
                horizontal_alignment="distribute",
                vertical_alignment="center",
            )
        ):
            st.markdown("**匿名化後（赤枠＝確認が必要）**")
            edit_mode = st.toggle("手動修正", key=toggle_key)

        if edit_mode:
            st.markdown(
                f'<div class="cg-anon-editor-scope" data-cg-item-id="{html.escape(normalize_jump_item_id(item_id), quote=True)}"></div>',
                unsafe_allow_html=True,
            )
            edited_text = st.text_area(
                "匿名化後テキスト",
                height=300,
                key=edit_key,
                label_visibility="collapsed",
                on_change=_on_edit_text_change,
            )
            st.caption(
                "💡 残っている個人情報を `[氏名]`・`[電話]`・`〇〇` に書き換えるか削除してください。"
                "修正内容は自動保存されます。"
            )
            if edited_text != current_text:
                current_warnings = recheck_anonymized_text(edited_text, anonymizer.dictionary)
                jump_targets = build_warning_jump_targets(
                    item["original_text"],
                    item.get("matches", []),
                    edited_text,
                    current_warnings,
                )
        else:
            edited_text = current_text
            st.markdown(
                render_highlighted_anonymized(
                    edited_text,
                    current_warnings,
                    jump_targets=jump_targets,
                    pane_item_id=item_id,
                ),
                unsafe_allow_html=True,
            )

    if jump_targets:
        warn_count = len(jump_targets)
        guide_suffix = (
            "下の「まとめて置き換え」か上の欄で直接書き換えてください（項目クリックで左右同時に移動します）"
            if edit_mode
            else "右上の「手動修正」をオンにして書き換えできます（項目クリックで左右同時に移動します）"
        )
        st.markdown(
            f'<div class="cg-verdict-warn">{SVG_ICONS["warn"]} '
            f"<span>残存疑い {warn_count} 件 — {guide_suffix}</span></div>",
            unsafe_allow_html=True,
        )
        st.markdown(render_warning_jump_chips(item_id, jump_targets), unsafe_allow_html=True)
        if warn_count > 20:
            st.caption(f"…ほか {warn_count - 20} 件（上の「次の箇所 ▶」で全件へ移動できます）")

        render_hidden_html_script(
            build_warning_jump_script(
                item_id,
                jump_targets,
                edit_mode=edit_mode,
                auto_jump_first=True,
            ),
            title="要確認箇所ジャンプ連動",
        )

        if edit_mode:
            with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="left")):
                if st.button(
                    f"残存疑い {warn_count} 件をまとめて [マスク済] に置き換える",
                    key=f"bulk_mask_btn_{item_id}",
                ):
                    new_text = edited_text
                    for t in sorted(jump_targets, key=lambda x: x.anon_start, reverse=True):
                        new_text = new_text[: t.anon_start] + "[マスク済]" + new_text[t.anon_end :]
                    st.session_state[f"_pending_edit_text_{item_id}"] = new_text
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
            "<span>自動チェック完了（残存疑いなし）— 問題なければ下の「確認OK」ボタンへ</span></div>",
            unsafe_allow_html=True,
        )

    # 残存疑いが 1 件以上残っている場合は誤確定防止の確認チェックを必須化（ポカヨケ）
    warn_ack_ok = True
    if jump_targets:
        warn_ack_ok = st.checkbox(
            f"上記の赤枠（{len(jump_targets)}件）を確認し、個人情報ではない（誤検出である）ことを確認しました",
            value=False,
            key=f"confirm_warn_ok_{item_id}",
        )

    _render_detail_footer_actions(
        item=item,
        item_id=item_id,
        ordered_items=ordered_items,
        edited_text=edited_text,
        warn_ack_ok=warn_ack_ok,
        next_unreviewed_id=next_unreviewed_id,
        next_warn_id=next_warn_id,
        anonymizer=anonymizer,
        logger=logger,
        current_user=current_user,
    )


def _render_detail_footer_actions(
    *,
    item: dict[str, Any],
    item_id: str,
    ordered_items: Sequence[dict[str, Any]],
    edited_text: str,
    warn_ack_ok: bool,
    next_unreviewed_id: str | None,
    next_warn_id: str | None,
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
) -> None:
    """右ペイン下部の隔離 2 段階確認および確認 OK 確定・次遷移アクション群を描画する."""
    confirm_q_key = f"confirm_quarantine_{item_id}"
    confirm_discard_open = bool(st.session_state.get("confirm_discard_all", False))
    show_add_uploader = bool(st.session_state.get("show_add_uploader", False))
    if st.session_state.get(confirm_q_key, False):
        st.markdown(
            '<div class="cg-confirm-box">'
            "<strong>⚠️ このファイルを隔離して作業一覧から外しますか？</strong><br>"
            "隔離したファイルは USB の通常出力には含まれません（あとで「⚙️ 管理・保守」の「動作設定・隔離」タブから確認・書き出しできます）。"
            "</div>",
            unsafe_allow_html=True,
        )
        st.text_input(
            "隔離メモ（任意）",
            key=f"qmemo_{item_id}",
            placeholder="例：人名の検出漏れ / 誤変換あり",
        )
        cancel_ng_type = "secondary" if (confirm_discard_open or show_add_uploader) else "primary"
        with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
            if st.button("やめる（元の画面に戻る）", type=cancel_ng_type, key=f"cancel_ng_{item_id}"):
                st.session_state[confirm_q_key] = False
                st.rerun()
            if st.button("はい、このファイルを隔離する", key=f"exec_ng_{item_id}"):
                reason_txt = st.session_state.get(f"qmemo_{item_id}", "").strip() or "目視確認により隔離"
                next_after_remove = find_next_item_id(ordered_items, item_id, mode="after_remove")
                try:
                    quarantine_item(
                        item_id,
                        reason_txt,
                        logger,
                        edited_text=edited_text,
                        **operator_kwargs(current_user),
                    )
                except ClockAnomalyError as exc:
                    set_flash("workspace", "error", str(exc))
                    st.rerun()
                    return
                _schedule_item_widget_reset(item_id)
                st.session_state["_pending_detail_id"] = next_after_remove or ""
                st.session_state["active_detail_id"] = next_after_remove
                st.rerun()
        return

    unreviewed_label = (
        "✓ 確認OK → 次の未確認へ" if next_unreviewed_id is not None else "✓ 確認OK（確定）"
    )
    has_unsaved_edit = edited_text != item["anonymized_text"]
    needs_review_action = (
        (not bool(item.get("reviewed", False)))
        or (next_unreviewed_id is not None)
        or has_unsaved_edit
    )
    if confirm_discard_open or show_add_uploader:
        unreviewed_type = "secondary"
        warn_type = "secondary"
    elif next_warn_id is not None:
        unreviewed_type = "secondary"
        warn_type = "primary"
    elif needs_review_action:
        unreviewed_type = "primary"
        warn_type = "secondary"
    else:
        unreviewed_type = "secondary"
        warn_type = "secondary"

    with st.container(**container_align_kwargs(horizontal=True, horizontal_alignment="center")):
        if st.button("⚠️ 問題あり（隔離）", key=f"ng_{item_id}"):
            st.session_state[confirm_q_key] = True
            st.session_state["confirm_discard_all"] = False
            st.session_state["show_add_uploader"] = False
            st.rerun()

        if st.button(
            unreviewed_label,
            type=unreviewed_type,
            disabled=not warn_ack_ok,
            key=f"ok_next_unreviewed_{item_id}",
        ):
            save_item_review(item_id, edited_text, local_dict_source=anonymizer.dictionary)
            _schedule_item_widget_reset(item_id)
            if next_unreviewed_id is not None:
                st.session_state["_pending_detail_id"] = next_unreviewed_id
            else:
                st.session_state["_pending_detail_id"] = item_id
                st.session_state["review_flash_notice"] = (
                    f"✓ 「{item['filename']}」を確認済にしました。すべてのファイルが確認済です。"
                )
            st.rerun()

        if st.button(
            "✓ 確認OK → 次の⚠️要確認へ",
            type=warn_type,
            disabled=(not warn_ack_ok) or (next_warn_id is None),
            help="ほかに要確認ファイルはありません" if next_warn_id is None else None,
            key=f"ok_next_warn_{item_id}",
        ):
            save_item_review(item_id, edited_text, local_dict_source=anonymizer.dictionary)
            _schedule_item_widget_reset(item_id)
            st.session_state["_pending_detail_id"] = next_warn_id
            st.rerun()


@st.dialog("ファイル詳細", **dialog_kwargs(close_detail_dialog))
def show_detail_dialog(
    item_id: str,
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
) -> None:
    """後方互換用の詳細モーダルラッパー（通常業務は 2 ペイン右側の render_detail_pane を使用）."""
    item = find_pending_item(item_id)
    if item is None:
        st.info("対象のファイルはすでに処理済みです。")
        return
    render_detail_pane(item, [item], anonymizer, logger, current_user)
