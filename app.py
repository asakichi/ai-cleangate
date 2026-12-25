"""AI CleanGate ローカル Web UI（極限シンプル版 + 詳細モーダル）."""

from __future__ import annotations

import html
import inspect
import io
import zipfile
from pathlib import Path
from typing import Any, Callable

import pandas as pd
import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger
from src.config import (
    APP_VERSION,
    AUDIT_DB_PATH,
    BUILD_TIMESTAMP,
    DICTIONARY_DB_PATH,
    LOCAL_DICT_PATH,
    SUPPORTED_EXTENSIONS,
    USB_OUTPUT_DIRNAME,
    ensure_data_dirs,
    find_usb_mounts,
)
from src.network_status import NetworkStatus, check_network_status
from src.pipeline import (
    clear_error_files,
    discard_pending_items,
    export_quarantined_to_usb_root,
    finalize_and_collect_downloads,
    finalize_and_export_to_usb,
    ingest_uploaded_file,
    item_needs_attention,
    list_error_files,
    list_pending_reviews,
    list_raw_files,
    process_raw_file,
    quarantine_item,
    save_item_review,
)
from src.rechecker import recheck_anonymized_text
from src.ui_components import (
    MINIMAL_CSS,
    SVG_ICONS,
    render_complete_card,
    render_drop_hero,
    render_file_row_label,
    render_highlighted_anonymized,
    render_highlighted_original,
    render_legend_chips,
    render_minimal_brand,
    render_network_badge,
    render_network_warning_banner,
    render_status_badge,
)

UPLOAD_TYPES = sorted(ext.lstrip(".") for ext in SUPPORTED_EXTENSIONS)


@st.cache_resource
def get_anonymizer() -> JapaneseAnonymizer:
    return JapaneseAnonymizer(DICTIONARY_DB_PATH, use_presidio=True, seed_json_path=LOCAL_DICT_PATH)


def get_logger() -> AuditLogger:
    return AuditLogger(AUDIT_DB_PATH)


def _init_session_defaults() -> None:
    st.session_state.setdefault("score_threshold", 0.5)
    st.session_state.setdefault("delete_usb_source", False)
    st.session_state.setdefault("uploader_nonce", 0)
    st.session_state.setdefault("show_add_uploader", False)
    st.session_state.setdefault("active_detail_id", None)
    st.session_state.setdefault("show_settings", False)


def _close_detail_dialog() -> None:
    st.session_state["active_detail_id"] = None


def _close_settings_dialog() -> None:
    st.session_state["show_settings"] = False


def _dialog_kwargs(on_dismiss: Callable[[], None]) -> dict[str, Any]:
    """Streamlit バージョン差を吸収しつつ width='large' と on_dismiss を組み立てる."""
    kwargs: dict[str, Any] = {"width": "large"}
    if "on_dismiss" in inspect.signature(st.dialog).parameters:
        kwargs["on_dismiss"] = on_dismiss
    return kwargs


def _render_chips(names: list[str], *, icon: str = "📄", css_class: str = "cg-file-chip") -> None:
    if not names:
        return
    chips = "".join(
        f'<span class="{css_class}">{icon} {html.escape(name)}</span>'
        for name in names
    )
    st.markdown(f'<div class="cg-chip-wrap">{chips}</div>', unsafe_allow_html=True)


def _item_status(item: dict[str, Any]) -> str:
    if item_needs_attention(item):
        return "warn"
    if item.get("reviewed"):
        return "done"
    return "auto"


def _sort_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    order = {"warn": 0, "auto": 1, "done": 2}
    return sorted(items, key=lambda it: (order[_item_status(it)], it.get("filename", "")))


def _find_pending_item(item_id: str) -> dict[str, Any] | None:
    for it in list_pending_reviews():
        if it["item_id"] == item_id:
            return it
    return None


def _process_uploaded_files(
    uploaded_files: list[Any],
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
) -> None:
    """ドロップ／選択されたファイルを即座に匿名化・自動チェックする."""
    if not uploaded_files:
        return

    threshold = float(st.session_state.get("score_threshold", 0.5))
    progress = st.progress(0.0, text="匿名化しています…")
    errors: list[str] = []

    for idx, uf in enumerate(uploaded_files):
        outcome = ingest_uploaded_file(
            uf.name,
            uf.getvalue(),
            anonymizer,
            logger,
            score_threshold=threshold,
        )
        if not outcome.success:
            errors.append(f"{outcome.filename}（読み取り失敗：隔離済み）")
        progress.progress((idx + 1) / len(uploaded_files))

    progress.empty()
    if errors:
        st.session_state["ingest_errors"] = errors
    st.session_state["uploader_nonce"] += 1
    st.session_state["show_add_uploader"] = False
    st.session_state.pop("completed_info", None)
    st.session_state.pop("pending_download", None)
    st.rerun()


def _build_download_payload(files: list[tuple[str, bytes]]) -> tuple[str, bytes, str]:
    """ダウンロード用の単体テキストまたは ZIP バイト列を構築する."""
    if len(files) == 1:
        name, payload = files[0]
        return name, payload, "text/plain; charset=utf-8"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, payload in files:
            zf.writestr(name, payload)
    return "安全化済みファイル.zip", buf.getvalue(), "application/zip"


# ==============================================================================
# 詳細ウィンドウ（モーダル：全ファイルで目視確認・手動修正・隔離）
# ==============================================================================
@st.dialog("ファイル詳細", **_dialog_kwargs(_close_detail_dialog))
def show_detail_dialog(
    item_id: str,
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
) -> None:
    item = _find_pending_item(item_id)
    if item is None:
        st.info("対象のファイルはすでに処理済みです。")
        return

    status = _item_status(item)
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
            f'<span>残存疑い {len(current_warnings)} 件 — 右上の「手動修正」をオンにして書き換えできます</span></div>',
            unsafe_allow_html=True,
        )
        _render_chips([w.matched_text for w in current_warnings[:20]], icon="⚠️", css_class="cg-warn-chip")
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

    act_ng, act_ok = st.columns([1, 1.4])
    with act_ng:
        if st.button("⚠️ 問題あり（隔離）", key=f"ng_{item_id}", use_container_width=True):
            reason_txt = st.session_state.get(f"qmemo_{item_id}", "").strip() or "目視確認により隔離"
            quarantine_item(item_id, reason_txt, logger, edited_text=edited_text)
            st.session_state.pop(edit_key, None)
            st.session_state["active_detail_id"] = None
            st.rerun()

    with act_ok:
        if st.button("✓ 確認OK（確定）", type="primary", key=f"ok_{item_id}", use_container_width=True):
            save_item_review(item_id, edited_text, local_dict_source=anonymizer.dictionary)
            st.session_state["active_detail_id"] = None
            st.rerun()


# ==============================================================================
# 設定ウィンドウ（モーダル：詳細オプション・地元辞書・監査ログを隠蔽集約）
# ==============================================================================
@st.dialog("⚙️ 設定", **_dialog_kwargs(_close_settings_dialog))
def show_settings_dialog(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    net_status: NetworkStatus,
) -> None:
    tab_opt, tab_dict, tab_log = st.tabs(["詳細オプション", "地元辞書", "監査ログ"])

    with tab_opt:
        st.markdown("**現在の通信状態**")
        st.markdown(render_network_badge(net_status.is_isolated), unsafe_allow_html=True)
        if net_status.is_isolated:
            st.caption("インターネットおよび社内ネットワークから遮断された安全な状態です。")
        else:
            detail_msg = " ／ ".join(net_status.reasons) if net_status.reasons else "通信可能なネットワークを検出しました"
            st.markdown(
                f'<div style="color:#DC2626;font-size:0.88rem;font-weight:700;margin-top:6px;">'
                f"外部と通信できる状態です（{html.escape(detail_msg)}）</div>",
                unsafe_allow_html=True,
            )
        st.divider()

        st.slider(
            "AI 検出感度（低いほど厳格）",
            min_value=0.10,
            max_value=0.95,
            step=0.05,
            key="score_threshold",
        )
        st.divider()

        st.toggle(
            "保存後、USB 内の元ファイルを自動削除する（既定：OFF）",
            key="delete_usb_source",
            help="ON にすると、接続中の USB 内からファイル名と内容（SHA-256）が完全一致する元ファイルを自動で消去します。",
        )
        st.divider()

        err_files = list_error_files()
        st.markdown(f"**隔離ファイル（現在 {len(err_files)} 件）**")
        if err_files:
            _render_chips([ef.name for ef in err_files], icon="📄", css_class="cg-warn-chip")
            usb_mounts = find_usb_mounts()
            ec1, ec2 = st.columns(2)
            with ec1:
                if st.button(
                    "USB へ書き出す",
                    disabled=not bool(usb_mounts),
                    use_container_width=True,
                    key="settings_export_err",
                ):
                    try:
                        cnt, dest = export_quarantined_to_usb_root(usb_mounts[0])
                        st.success(f"{cnt} 件を {dest.name} へ書き出しました。")
                    except OSError as exc:
                        st.error(f"書き出しに失敗しました: {exc}")
            with ec2:
                if st.button("端末内を消去", use_container_width=True, key="settings_clear_err"):
                    clear_error_files()
                    st.rerun()
        else:
            st.caption("隔離されたファイルはありません。")

        st.divider()
        st.caption(
            f"Version: {APP_VERSION} ｜ Build: {BUILD_TIMESTAMP} ｜ "
            f"Engine: {anonymizer.engine_mode} ｜ Output: UTF-8 (LF)"
        )

    with tab_dict:
        categories = anonymizer.dictionary.categories
        for cat, terms in categories.items():
            st.markdown(f"**{html.escape(cat)}**")
            _render_chips(terms, icon="🏷️")

        with st.form("add_dict_term_modal", clear_on_submit=True):
            cat_options = list(categories.keys()) or ["LOCAL_FACILITY", "LOCAL_ORG", "LOCAL_AREA"]
            c1, c2 = st.columns([1, 2])
            with c1:
                new_cat = st.selectbox("カテゴリ", options=cat_options)
            with c2:
                new_term = st.text_input("追加する固有名詞", placeholder="例：〇〇小学校")
            if st.form_submit_button("辞書に追加", type="primary", use_container_width=True):
                if anonymizer.dictionary.add_term(new_cat, new_term):
                    st.success(f"追加しました：{new_term.strip()}")
                else:
                    st.warning("空文字、またはすでに登録済みの語句です。")

    with tab_log:
        logs = logger.fetch_recent(100)
        if logs:
            df = pd.DataFrame(logs)
            st.dataframe(
                df[["timestamp", "filename", "action", "status", "recheck_warnings_count", "processing_ms", "note"]],
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.caption("まだ記録がありません。")


# ==============================================================================
# メイン画面（状態に応じて 1 ブロックのみ表示）
# ==============================================================================
def render_initial_screen(anonymizer: JapaneseAnonymizer, logger: AuditLogger) -> None:
    with st.container(border=True):
        st.markdown(render_drop_hero(), unsafe_allow_html=True)
        uploaded = st.file_uploader(
            "ファイルを選択",
            type=UPLOAD_TYPES,
            accept_multiple_files=True,
            key=f"dropzone_{st.session_state['uploader_nonce']}",
            label_visibility="collapsed",
        )
        st.markdown(
            '<div class="cg-ext-hint">txt / csv / docx / xlsx / pdf</div>',
            unsafe_allow_html=True,
        )
        if uploaded:
            _process_uploaded_files(uploaded, anonymizer, logger)


def render_list_screen(
    pending_items: list[dict[str, Any]],
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
) -> None:
    ordered = _sort_items(pending_items)
    warn_count = sum(1 for it in ordered if item_needs_attention(it))

    with st.container(border=True):
        for idx, item in enumerate(ordered):
            item_id = item["item_id"]
            status = _item_status(item)
            col_l, col_r = st.columns([6.5, 1.5], vertical_alignment="center")
            with col_l:
                conv_summary = str(item.get("conversion_summary") or "入力: UTF-8 / LF（変換なし）")
                converted = bool(item.get("encoding_converted") or item.get("newline_converted"))
                st.markdown(
                    render_file_row_label(
                        item["filename"],
                        status,
                        conv_summary,
                        converted=converted,
                    ),
                    unsafe_allow_html=True,
                )
            with col_r:
                if st.button("詳細", key=f"detail_btn_{item_id}", use_container_width=True):
                    st.session_state[f"edit_{item_id}"] = item["anonymized_text"]
                    st.session_state[f"toggle_edit_{item_id}"] = False
                    st.session_state[f"qmemo_{item_id}"] = ""
                    st.session_state["show_settings"] = False
                    st.session_state["active_detail_id"] = item_id
                    st.rerun()
            if idx < len(ordered) - 1:
                st.markdown('<hr style="margin:6px 0;border:none;border-top:1px solid #F1F5F9;">', unsafe_allow_html=True)

        st.markdown('<hr style="margin:14px 0 16px 0;border:none;border-top:1px solid #E2E8F0;">', unsafe_allow_html=True)

        usb_mounts = find_usb_mounts()

        if warn_count > 0:
            st.markdown(
                f'<div class="cg-guide-warn">⚠️ 要確認（{warn_count}件）の「詳細」を確認してください</div>',
                unsafe_allow_html=True,
            )
            st.button(
                f"USB に保存（{len(ordered)}件）",
                type="primary",
                disabled=True,
                use_container_width=True,
            )
        elif usb_mounts:
            if len(usb_mounts) == 1:
                target_usb = usb_mounts[0]
            else:
                target_usb = st.selectbox(
                    "保存先 USB",
                    options=usb_mounts,
                    format_func=lambda p: p.name or str(p),
                    key="target_usb_select",
                )

            if st.button(
                f"USB に保存（{len(ordered)}件）",
                type="primary",
                use_container_width=True,
                key="save_to_usb_btn",
            ):
                try:
                    summary = finalize_and_export_to_usb(
                        target_usb,
                        logger,
                        local_dict_source=anonymizer.dictionary,
                        delete_usb_source=bool(st.session_state.get("delete_usb_source", False)),
                    )
                    usb_label = target_usb.name or "USB"
                    st.session_state["completed_info"] = {
                        "count": summary.exported_count,
                        "dest_label": f"USB（{usb_label}）/ {USB_OUTPUT_DIRNAME}",
                        "deleted_src": summary.deleted_source_count,
                    }
                    st.rerun()
                except OSError as exc:
                    st.error(f"USB への保存に失敗しました（接続を確認してください）: {exc}")

            usb_label = target_usb.name or "USB"
            st.markdown(
                f'<div class="cg-dest-note">保存先：{html.escape(usb_label)} / {USB_OUTPUT_DIRNAME}</div>',
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                '<div class="cg-dest-note" style="margin-bottom:10px;">USB を接続してください</div>',
                unsafe_allow_html=True,
            )
            if st.button("USB を再検出", type="primary", use_container_width=True, key="rescan_usb_btn"):
                st.rerun()
            if st.button(
                f"このPCにダウンロード（{len(ordered)}件）",
                use_container_width=True,
                key="fallback_download_btn",
            ):
                files = finalize_and_collect_downloads(logger, local_dict_source=anonymizer.dictionary)
                dl_name, dl_bytes, mime = _build_download_payload(files)
                st.session_state["pending_download"] = {
                    "name": dl_name,
                    "bytes": dl_bytes,
                    "mime": mime,
                    "count": len(files),
                }
                st.rerun()

        st.write("")
        sub_l, sub_r = st.columns(2)
        with sub_l:
            if st.button("＋ ファイルを追加", use_container_width=True, key="toggle_add_more"):
                st.session_state["show_add_uploader"] = not st.session_state.get("show_add_uploader", False)
                st.rerun()
        with sub_r:
            if st.button("やり直す", use_container_width=True, key="discard_all_btn"):
                discard_pending_items()
                st.session_state["show_add_uploader"] = False
                st.rerun()

        if st.session_state.get("show_add_uploader", False):
            more_files = st.file_uploader(
                "追加するファイルを選択",
                type=UPLOAD_TYPES,
                accept_multiple_files=True,
                key=f"add_more_{st.session_state['uploader_nonce']}",
                label_visibility="collapsed",
            )
            if more_files:
                _process_uploaded_files(more_files, anonymizer, logger)


def render_complete_screen(info: dict[str, Any]) -> None:
    with st.container(border=True):
        st.markdown(
            render_complete_card(
                exported_count=int(info["count"]),
                dest_label=str(info["dest_label"]),
                deleted_src=int(info.get("deleted_src", 0)),
            ),
            unsafe_allow_html=True,
        )
        if st.button("つぎのファイルを処理する", type="primary", use_container_width=True, key="next_work_btn"):
            st.session_state.pop("completed_info", None)
            st.rerun()

    err_files = list_error_files()
    usb_mounts = find_usb_mounts()
    if err_files and usb_mounts:
        st.write("")
        if st.button(
            f"隔離ファイル（{len(err_files)}件）を USB へ書き出す",
            use_container_width=True,
            key="done_export_err",
        ):
            try:
                cnt, dest = export_quarantined_to_usb_root(usb_mounts[0])
                st.success(f"{cnt} 件を {dest.name} へ書き出しました。")
            except OSError as exc:
                st.error(f"書き出しに失敗しました: {exc}")


def render_download_ready_screen(dl_info: dict[str, Any]) -> None:
    with st.container(border=True):
        st.markdown(
            render_complete_card(
                exported_count=int(dl_info["count"]),
                dest_label="ダウンロード準備完了",
                title="準備できました",
            ),
            unsafe_allow_html=True,
        )
        st.download_button(
            label=f"ファイルを保存する（{dl_info['name']}）",
            data=dl_info["bytes"],
            file_name=dl_info["name"],
            mime=dl_info["mime"],
            type="primary",
            use_container_width=True,
            key="actual_download_btn",
        )
        st.write("")
        if st.button("つぎのファイルを処理する", use_container_width=True, key="next_after_dl_btn"):
            st.session_state.pop("pending_download", None)
            st.rerun()


def main() -> None:
    st.set_page_config(
        page_title="AI CleanGate",
        page_icon="🛡️",
        layout="centered",
        initial_sidebar_state="collapsed",
    )
    st.markdown(MINIMAL_CSS, unsafe_allow_html=True)
    ensure_data_dirs()
    _init_session_defaults()

    anonymizer = get_anonymizer()
    logger = get_logger()
    net_status = check_network_status()

    # 万一ローカル 01_RawData に未処理ファイルが残っていた場合は自動処理して引き継ぐ
    leftover_raw = list_raw_files()
    if leftover_raw:
        threshold = float(st.session_state.get("score_threshold", 0.5))
        for rf in leftover_raw:
            process_raw_file(rf, anonymizer, logger, score_threshold=threshold)

    # 極薄トップバー（ロゴ + 外部通信ステータス + 右上設定ボタン）
    top_l, top_r = st.columns([10, 1], vertical_alignment="center")
    with top_l:
        st.markdown(render_minimal_brand(is_isolated=net_status.is_isolated), unsafe_allow_html=True)
    with top_r:
        if st.button("⚙️", key="open_settings_btn", help="設定"):
            st.session_state["active_detail_id"] = None
            st.session_state["show_settings"] = True
            st.rerun()
    st.markdown('<hr class="cg-min-divider">', unsafe_allow_html=True)

    # 外部通信が有効な場合は赤文字で明確に警告を表示
    if not net_status.is_isolated:
        st.markdown(render_network_warning_banner(net_status.reasons), unsafe_allow_html=True)

    # 取り込み時の読み取り失敗があれば簡潔に1行表示
    if "ingest_errors" in st.session_state:
        errs = st.session_state.pop("ingest_errors")
        joined = " / ".join(html.escape(e) for e in errs)
        st.markdown(f'<div class="cg-error-strip">⚠️ 読み込みできなかったファイル：{joined}</div>', unsafe_allow_html=True)

    pending_items = list_pending_reviews()
    completed_info = st.session_state.get("completed_info")
    pending_download = st.session_state.get("pending_download")

    if pending_items:
        render_list_screen(pending_items, anonymizer, logger)
    elif completed_info:
        render_complete_screen(completed_info)
    elif pending_download:
        render_download_ready_screen(pending_download)
    else:
        render_initial_screen(anonymizer, logger)

    # アクティブなモーダルを描画（Streamlit の再実行でも閉じずに編集・操作を継続可能）
    active_detail_id = st.session_state.get("active_detail_id")
    if active_detail_id:
        show_detail_dialog(active_detail_id, anonymizer, logger)
    elif st.session_state.get("show_settings"):
        show_settings_dialog(anonymizer, logger, net_status)


if __name__ == "__main__":
    main()
