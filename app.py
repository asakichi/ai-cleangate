"""AI CleanGate MVP ローカル Web UI (Streamlit - モダン・直感操作版)."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger
from src.config import (
    APP_VERSION,
    AUDIT_DB_PATH,
    BUILD_TIMESTAMP,
    LOCAL_DICT_PATH,
    ensure_data_dirs,
    find_usb_data_roots,
)
from src.pipeline import (
    approve_to_clean,
    clear_error_files,
    export_clean_to_usb,
    export_errors_to_usb,
    import_from_usb,
    list_clean_files,
    list_error_files,
    list_pending_reviews,
    list_raw_files,
    list_usb_raw_files,
    process_raw_file,
    quarantine_item,
)
from src.rechecker import recheck_anonymized_text
from src.ui_components import (
    MODERN_CSS,
    SVG_ICONS,
    render_header,
    render_highlighted_anonymized,
    render_highlighted_original,
    render_legend_chips,
    render_stepper,
)


def go_step(step_num: int) -> None:
    st.session_state["active_step"] = step_num
    if step_num != 4:
        st.session_state.pop("just_completed", None)


@st.cache_resource
def get_anonymizer() -> JapaneseAnonymizer:
    return JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=True)


def get_logger() -> AuditLogger:
    return AuditLogger(AUDIT_DB_PATH)


def _render_file_chips(names: list[str], *, icon: str = "📄", css_class: str = "cg-file-chip") -> None:
    if not names:
        return
    chips = "".join(
        f'<span class="{css_class}">{icon} {html.escape(name)}</span>'
        for name in names
    )
    st.markdown(f'<div class="cg-chip-wrap">{chips}</div>', unsafe_allow_html=True)


def _render_usb_selector(refresh_key: str, ready_label: str) -> Path | None:
    """USB 接続ステータスカード＋再検出ボタンを描画し、選択中の USB DATA ルートを返す."""
    usb_roots = find_usb_data_roots()
    top_l, top_r = st.columns([4, 1.4])
    with top_l:
        if usb_roots:
            st.markdown(
                '<div class="cg-usb-card cg-usb-connected">'
                f'<div><strong>🔌 {html.escape(ready_label)}</strong></div>'
                '<span style="font-weight:800;">● READY</span></div>',
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                '<div class="cg-usb-card cg-usb-waiting">'
                '<div><strong>🔌 USB を挿入してください</strong>（挿入後に右の「再検出」を押します）</div>'
                '<span style="font-weight:700;">待機中</span></div>',
                unsafe_allow_html=True,
            )
    with top_r:
        st.write("")
        if st.button("🔄 USB 再検出", key=refresh_key, use_container_width=True):
            st.rerun()

    if not usb_roots:
        return None
    if len(usb_roots) == 1:
        return usb_roots[0]
    return st.selectbox(
        "対象 USB",
        options=usb_roots,
        format_func=lambda p: p.parent.name,
        key=f"sel_{refresh_key}",
    )


def _render_flash_banners() -> None:
    if "flash_success" in st.session_state:
        msg = html.escape(st.session_state.pop("flash_success"))
        st.markdown(
            f'<div class="cg-action-banner cg-banner-ok">{SVG_ICONS["check"]} <span>{msg}</span></div>',
            unsafe_allow_html=True,
        )
    elif "flash_warning" in st.session_state:
        msg = html.escape(st.session_state.pop("flash_warning"))
        st.markdown(
            f'<div class="cg-action-banner cg-banner-warn">{SVG_ICONS["warn"]} <span>{msg}</span></div>',
            unsafe_allow_html=True,
        )


def render_step1_import(raw_files: list[Path]) -> None:
    st.markdown(
        f"""
        <div class="cg-flow-strip">
          <div class="cg-flow-node accent">{SVG_ICONS["usb"]} USB (01_RawData)</div>
          <div>{SVG_ICONS["arrow"]}</div>
          <div class="cg-flow-node">💻 安全化 PC へ取込</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    selected_usb = _render_usb_selector("refresh_usb_1", "USB 接続済み（対象フォルダを検出しました）")
    if selected_usb is not None:
        usb_raw_dir = selected_usb / "01_RawData"
        if usb_raw_dir.is_dir():
            usb_raw_files = list_usb_raw_files(selected_usb)
            if usb_raw_files:
                _render_file_chips([p.name for p in usb_raw_files])
            else:
                st.info("USB の `01_RawData` に対象ファイルがありません。")

            remove_from_usb = st.checkbox("取込後、USB 側の生データを自動削除（推奨）", value=True)
            if st.button(
                f"📥 USB から {len(usb_raw_files)} 件を取り込む",
                type="primary",
                disabled=len(usb_raw_files) == 0,
                use_container_width=True,
            ):
                try:
                    imported = import_from_usb(selected_usb, remove_source=remove_from_usb)
                    st.session_state["flash_success"] = (
                        f"{imported} 件を取り込みました。下の「⚡ 匿名化を実行する」を押してください。"
                    )
                    st.session_state["active_step"] = 2
                except OSError as exc:
                    st.session_state["flash_warning"] = f"USB からの取込に失敗しました（接続状態を確認してください）: {exc}"
                st.rerun()
        else:
            st.warning("USB 内に `01_RawData` フォルダが見つかりません。")

    if raw_files:
        st.divider()
        st.button(
            f"▶ STEP 2：AI 匿名化へ進む（{len(raw_files)} 件待機中）",
            type="primary",
            on_click=go_step,
            args=(2,),
            use_container_width=True,
        )


def render_step2_anonymize(
    raw_files: list[Path],
    pending_items: list[dict[str, Any]],
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    score_threshold: float,
) -> None:
    st.markdown(
        f"""
        <div class="cg-flow-strip">
          <div class="cg-flow-node">📄 待機ファイル ({len(raw_files)} 件)</div>
          <div>{SVG_ICONS["arrow"]}</div>
          <div class="cg-flow-node accent">{SVG_ICONS["spark"]} AI ＋ 地元辞書でマスク</div>
          <div>{SVG_ICONS["arrow"]}</div>
          <div class="cg-flow-node">🔍 自動再検査</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if "step2_outcomes" in st.session_state:
        for item_o in st.session_state.pop("step2_outcomes"):
            if item_o["success"]:
                badge = (
                    f'<span style="background:#FEF3C7;color:#92400E;padding:3px 10px;border-radius:999px;font-weight:800;">⚠️ 要確認 {item_o["warns"]} 件</span>'
                    if item_o["warns"] > 0
                    else '<span style="background:#D1FAE5;color:#065F46;padding:3px 10px;border-radius:999px;font-weight:800;">✅ 再検査 PASS</span>'
                )
                st.markdown(
                    f'<div class="cg-usb-card" style="background:#F8FAFC;border:1.5px solid #CBD5E1;padding:12px 16px;">'
                    f'<div><strong>📄 {html.escape(item_o["filename"])}</strong> '
                    f'<span style="color:#64748B;font-size:0.9rem;">({item_o["ms"]} ms)</span></div>'
                    f'{badge}</div>',
                    unsafe_allow_html=True,
                )
            else:
                st.error(f"❌ {item_o['filename']} — {item_o['error']}")

    if raw_files:
        _render_file_chips([rf.name for rf in raw_files])
        if st.button(f"⚡ {len(raw_files)} 件の匿名化を実行する", type="primary", use_container_width=True):
            progress = st.progress(0.0)
            outcomes_summary: list[dict[str, Any]] = []
            for idx, rf in enumerate(raw_files):
                out = process_raw_file(rf, anonymizer, logger, score_threshold=score_threshold)
                outcomes_summary.append(
                    {
                        "filename": out.filename,
                        "success": out.success,
                        "warns": len(out.recheck_warnings),
                        "ms": out.processing_ms,
                        "error": out.error_message,
                    }
                )
                progress.progress((idx + 1) / len(raw_files))

            ok_cnt = sum(1 for o in outcomes_summary if o["success"])
            ng_cnt = len(outcomes_summary) - ok_cnt
            st.session_state["step2_outcomes"] = outcomes_summary
            st.session_state["flash_success"] = (
                f"匿名化が完了しました（成功 {ok_cnt} 件" + (f" / エラー {ng_cnt} 件" if ng_cnt else "") + "）。"
            )
            st.rerun()
    elif pending_items:
        st.button(
            f"▶ STEP 3：目視確認へ進む（{len(pending_items)} 件）",
            type="primary",
            on_click=go_step,
            args=(3,),
            use_container_width=True,
        )
    else:
        st.info("待機中のファイルはありません。")
        st.button("◀ STEP 1：USB 取込へ", on_click=go_step, args=(1,))


def render_step3_review(
    pending_items: list[dict[str, Any]],
    clean_files: list[Path],
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
) -> None:
    if not pending_items:
        if clean_files:
            st.markdown(
                '<div class="cg-verdict-pass">'
                f'{SVG_ICONS["check"]} <span>全件の目視確認が完了しました！（{len(clean_files)} 件が搬出待ち）</span></div>',
                unsafe_allow_html=True,
            )
            st.button(
                f"▶ STEP 4：USB 搬出へ進む（{len(clean_files)} 件）",
                type="primary",
                on_click=go_step,
                args=(4,),
                use_container_width=True,
            )
        else:
            st.info("確認待ちのファイルはありません。")
            st.button("◀ STEP 1：USB 取込へ", on_click=go_step, args=(1,))
        return

    sel_col, cnt_col = st.columns([3, 1])
    with sel_col:
        selected_idx = st.selectbox(
            "確認対象ファイル",
            options=range(len(pending_items)),
            format_func=lambda i: (
                f"{'⚠️ 要確認' if pending_items[i]['recheck_warnings'] else '✅ PASS'} ｜ "
                f"{pending_items[i]['filename']}"
            ),
        )
    with cnt_col:
        st.metric("残り確認数", f"{len(pending_items)} 件")

    item = pending_items[selected_idx]
    item_id = item["item_id"]

    legend_html = render_legend_chips(item.get("entity_counts", {}))
    if legend_html:
        st.markdown(legend_html, unsafe_allow_html=True)

    edit_key = f"edit_{item_id}"
    if edit_key not in st.session_state:
        st.session_state[edit_key] = item["anonymized_text"]

    left_col, right_col = st.columns(2)
    with left_col:
        st.markdown("**📄 原文（色付き箇所がマスク対象）**")
        st.markdown(
            render_highlighted_original(item["original_text"], item.get("matches", [])),
            unsafe_allow_html=True,
        )

    with right_col:
        hdr_l, hdr_r = st.columns([2.2, 1.3])
        with hdr_l:
            st.markdown("**🛡️ 匿名化後（赤色＝残存疑い）**")
        with hdr_r:
            edit_mode = st.toggle("✏️ 直接修正", value=False, key=f"toggle_edit_{item_id}")

        if edit_mode:
            edited_text = st.text_area(
                "匿名化後",
                height=400,
                key=edit_key,
                label_visibility="collapsed",
            )
        else:
            edited_text = st.session_state[edit_key]
            preview_warnings = recheck_anonymized_text(edited_text, anonymizer.dictionary)
            st.markdown(
                render_highlighted_anonymized(edited_text, preview_warnings),
                unsafe_allow_html=True,
            )

    current_warnings = recheck_anonymized_text(edited_text, anonymizer.dictionary)
    if current_warnings:
        st.markdown(
            f'<div class="cg-verdict-warn">{SVG_ICONS["warn"]} '
            f'<span>自動チェック：{len(current_warnings)} 件の残存疑いあり（右欄で修正、または NG 移動）</span></div>',
            unsafe_allow_html=True,
        )
        _render_file_chips([w.matched_text for w in current_warnings[:20]], icon="⚠️", css_class="cg-warn-chip")
        if len(current_warnings) > 20:
            st.caption(f"…ほか {len(current_warnings) - 20} 件")
    else:
        st.markdown(
            f'<div class="cg-verdict-pass">{SVG_ICONS["check"]} '
            '<span>自動チェック PASS（個人情報の残存なし）— 問題なければ下の「OK」へ</span></div>',
            unsafe_allow_html=True,
        )

    act_ok, act_ng = st.columns(2)
    with act_ok:
        if st.button(
            "✅ OK（承認して 04_CleanData へ確定）",
            type="primary",
            key=f"ok_{item_id}",
            use_container_width=True,
        ):
            out_path = approve_to_clean(item_id, edited_text, logger, local_dict_source=anonymizer.dictionary)
            rem = len(pending_items) - 1
            if rem > 0:
                st.session_state["flash_success"] = f"承認完了：{out_path.name}（残り {rem} 件）"
            else:
                st.session_state["flash_success"] = "全件の承認が完了しました！USB へ搬出してください。"
                st.session_state["active_step"] = 4
            st.rerun()

    with act_ng:
        if st.button(
            "⚠️ NG（調査用に 05_Error_Files へ移動）",
            key=f"ng_{item_id}",
            use_container_width=True,
        ):
            reason_txt = st.session_state.get(f"qmemo_{item_id}", "").strip() or "目視確認により隔離（生データ・匿名化後を保存）"
            quarantine_item(item_id, reason_txt, logger, edited_text=edited_text)
            st.session_state["flash_warning"] = "05_Error_Files へ移動しました（生データ＋匿名化後を同梱）。"
            st.rerun()

    with st.expander("📝 NG 移動時のメモを添える（任意）"):
        st.text_input(
            "調査用メモ",
            key=f"qmemo_{item_id}",
            placeholder="例：人名の検出漏れ / 誤変換あり",
            label_visibility="collapsed",
        )


def render_step4_export(
    clean_files: list[Path],
    error_files: list[Path],
    just_completed: bool,
) -> None:
    if just_completed and not clean_files:
        st.markdown(
            f"""
            <div class="cg-complete-hero">
              <div style="color:#10B981;display:inline-flex;padding:12px;background:#D1FAE5;border-radius:999px;">
                {SVG_ICONS["check"]}
              </div>
              <div class="cg-complete-title">すべての処理が完了しました！</div>
              <div class="cg-complete-sub">
                サイドバーの USB アイコンを右クリック ➔「取り外し」で安全に抜去してください。
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.button(
            "🔄 新しい作業をはじめる（STEP 1 へ）",
            type="primary",
            on_click=go_step,
            args=(1,),
            use_container_width=True,
        )
    else:
        st.markdown(
            f"""
            <div class="cg-flow-strip">
              <div class="cg-flow-node accent">📦 承認済み ({len(clean_files)} 件)</div>
              <div>{SVG_ICONS["arrow"]}</div>
              <div class="cg-flow-node">{SVG_ICONS["usb"]} USB (04_CleanData)</div>
              <div>{SVG_ICONS["arrow"]}</div>
              <div class="cg-flow-node success">{SVG_ICONS["check"]} 端末消去・完了</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        target_usb = _render_usb_selector("refresh_usb_4", "書き出し先 USB 接続済み")
        if clean_files:
            _render_file_chips([cf.name for cf in clean_files], icon="✅")
            if target_usb is not None:
                remove_after_export = st.checkbox("書き出し後、端末内の 04_CleanData を自動消去（推奨）", value=True)
                if st.button(
                    f"📤 {len(clean_files)} 件を USB へ書き出して完了する",
                    type="primary",
                    use_container_width=True,
                ):
                    try:
                        cnt = export_clean_to_usb(target_usb, remove_local=remove_after_export)
                        st.session_state["just_completed"] = remove_after_export
                        st.session_state["flash_success"] = f"{cnt} 件を USB へ書き出しました！"
                    except OSError as exc:
                        st.session_state["flash_warning"] = f"USB への書き出しに失敗しました（接続状態を確認してください）: {exc}"
                    st.rerun()
        else:
            st.info("搬出待ちのファイルはありません。")

    if error_files:
        st.divider()
        st.markdown(f"**⚠️ 調査用エラーファイル（`05_Error_Files`：{len(error_files)} 件）**")
        _render_file_chips([ef.name for ef in error_files], icon="📄", css_class="cg-warn-chip")

        usb_roots_err = find_usb_data_roots()
        ec1, ec2 = st.columns(2)
        with ec1:
            if st.button(
                "📤 エラーファイルを USB へ書き出す",
                disabled=not bool(usb_roots_err),
                use_container_width=True,
            ):
                try:
                    cnt = export_errors_to_usb(usb_roots_err[0])
                    st.session_state["flash_success"] = f"エラーファイル {cnt} 件を USB へ書き出しました。"
                except OSError as exc:
                    st.session_state["flash_warning"] = f"エラーファイルの書き出しに失敗しました: {exc}"
                st.rerun()
        with ec2:
            if st.button("🧹 端末内のエラーファイルを消去", use_container_width=True):
                clear_error_files()
                st.session_state["flash_success"] = "端末内の 05_Error_Files を消去しました。"
                st.rerun()


def render_step5_admin(
    recommended_step: int,
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
) -> None:
    st.button("◀ 作業画面へ戻る", on_click=go_step, args=(recommended_step,))
    st.divider()

    col_dict, col_log = st.columns([1, 1.8])
    with col_dict:
        st.subheader("📖 地元辞書")
        categories = anonymizer.dictionary.categories
        for cat, terms in categories.items():
            st.markdown(f"**{html.escape(cat)}**")
            _render_file_chips(terms, icon="🏷️")

        with st.form("add_dict_term"):
            cat_options = list(categories.keys()) or ["LOCAL_FACILITY", "LOCAL_ORG", "LOCAL_AREA"]
            new_cat = st.selectbox("カテゴリ", options=cat_options)
            new_term = st.text_input("追加する固有名詞", placeholder="例：〇〇小学校")
            if st.form_submit_button("➕ 辞書に追加", use_container_width=True):
                if anonymizer.dictionary.add_term(new_cat, new_term):
                    st.session_state["flash_success"] = f"辞書に追加しました：{new_term.strip()}"
                    st.rerun()
                else:
                    st.warning("空文字、またはすでに登録済みの語句です。")

    with col_log:
        st.subheader("📜 監査ログ（本文非保存）")
        logs = logger.fetch_recent(100)
        if logs:
            df = pd.DataFrame(logs)
            st.dataframe(
                df[["timestamp", "filename", "action", "status", "recheck_warnings_count", "processing_ms", "note"]],
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("まだ記録がありません。")


def main() -> None:
    st.set_page_config(
        page_title="AI CleanGate",
        page_icon="🛡️",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    st.markdown(MODERN_CSS, unsafe_allow_html=True)
    ensure_data_dirs()

    if "active_step" not in st.session_state:
        st.session_state["active_step"] = 1

    anonymizer = get_anonymizer()
    logger = get_logger()

    raw_files = list_raw_files()
    pending_items = list_pending_reviews()
    clean_files = list_clean_files()
    error_files = list_error_files()

    if raw_files:
        recommended_step = 2
    elif pending_items:
        recommended_step = 3
    elif clean_files:
        recommended_step = 4
    else:
        recommended_step = 1

    just_completed = bool(st.session_state.get("just_completed", False)) and recommended_step == 1

    st.markdown(render_header(APP_VERSION, BUILD_TIMESTAMP, anonymizer.engine_mode), unsafe_allow_html=True)

    with st.sidebar:
        st.subheader("⚙️ 詳細設定")
        score_threshold = st.slider(
            "AI 検出感度（低いほど厳格）",
            min_value=0.1,
            max_value=0.95,
            value=0.5,
            step=0.05,
        )
        st.divider()
        st.caption(f"Engine: `{anonymizer.engine_mode}`")
        st.caption(f"Version: `{APP_VERSION}`")
        st.caption(f"Build: `{BUILD_TIMESTAMP}`")
        st.caption("Output: `UTF-8 (BOMなし) / LF`")

    active_step = st.session_state["active_step"]
    st.markdown(
        render_stepper(
            active_step=active_step,
            recommended_step=recommended_step,
            raw_count=len(raw_files),
            pending_count=len(pending_items),
            clean_count=len(clean_files),
            just_completed=just_completed,
        ),
        unsafe_allow_html=True,
    )

    nav_cols = st.columns([2, 2, 2, 2, 1.3])
    nav_defs = [
        (1, "① USB 取込"),
        (2, "② AI 匿名化"),
        (3, "③ 目視確認"),
        (4, "④ USB 搬出"),
        (5, "⚙️ 辞書・ログ"),
    ]
    for col, (s_num, s_label) in zip(nav_cols, nav_defs):
        with col:
            st.button(
                s_label,
                key=f"nav_{s_num}",
                type="primary" if active_step == s_num else "secondary",
                use_container_width=True,
                on_click=go_step,
                args=(s_num,),
            )

    _render_flash_banners()

    with st.container(border=True):
        if active_step == 1:
            render_step1_import(raw_files)
        elif active_step == 2:
            render_step2_anonymize(raw_files, pending_items, anonymizer, logger, score_threshold)
        elif active_step == 3:
            render_step3_review(pending_items, clean_files, anonymizer, logger)
        elif active_step == 4:
            render_step4_export(clean_files, error_files, just_completed)
        elif active_step == 5:
            render_step5_admin(recommended_step, anonymizer, logger)


if __name__ == "__main__":
    main()
