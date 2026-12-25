"""AI CleanGate ローカル Web UI（極限シンプル版 + 詳細モーダル）."""

from __future__ import annotations

from datetime import date, datetime
import html
import inspect
import io
from pathlib import Path
import sqlite3
import tempfile
import time
import zipfile
from typing import Any, Callable

import pandas as pd
import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import (
    AuditLogger,
    AuditVerificationResult,
    ClockAnomalyError,
    resolve_export_date_range,
)
from src.common import JST
from src.auth import (
    ROLE_LABELS,
    AppSettings,
    AuthStore,
    AuthUser,
    has_permission,
    is_session_idle_expired,
)
from src.bcp_backup import (
    BcpInspectResult,
    create_bcp_backup,
    discover_usb_bcp_backups,
    inspect_bcp_backup,
    restore_bcp_backup,
)
from src.clock_guard import (
    ClockGuard,
    ClockStatus,
    find_release_floor,
    format_delta_human,
    is_clock_helper_available,
    requires_adjust_reason,
)
from src.config import (
    APP_VERSION,
    AUDIT_DB_PATH,
    BUILD_TIMESTAMP,
    CLOCK_HELPER_PATH,
    DICTIONARY_DB_PATH,
    IDLE_TIMEOUT_MAX_MINUTES,
    IDLE_TIMEOUT_MIN_MINUTES,
    LEGACY_AUDIT_DB_PATH,
    LOCAL_DICT_PATH,
    LOCAL_RELEASE_INFO_PATH,
    MIN_PASSPHRASE_LENGTH,
    PLAN_POLICY_PATH,
    SUPPORTED_EXTENSIONS,
    USB_AUDIT_EXPORT_DIRNAME,
    USB_BACKUP_EXPORT_DIRNAME,
    USB_DICT_EXPORT_DIRNAME,
    USB_OUTPUT_DIRNAME,
    ensure_data_dirs,
    find_usb_mounts,
)
from src.dict_transfer import (
    discover_usb_custom_dictionaries,
    discover_usb_dictionary_packs,
    export_dictionary_to_usb,
    import_custom_dictionary_file,
    import_signed_dictionary_pack,
)
from src.network_status import NetworkStatus, check_network_status
from src.pipeline import (
    add_dictionary_term_with_audit,
    clear_error_files,
    disable_dictionary_term_with_audit,
    discard_pending_items,
    enable_dictionary_term_with_audit,
    export_quarantined_to_usb_root,
    finalize_and_collect_downloads,
    finalize_and_export_to_usb,
    find_other_pending_owner,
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
    render_audit_policy_card,
    render_audit_verify_banner,
    render_auth_hero,
    render_bcp_inspect_card,
    render_clock_anomaly_banner,
    render_clock_reminder_banner,
    render_clock_status_card,
    render_complete_card,
    render_drop_hero,
    render_file_row_label,
    render_highlighted_anonymized,
    render_highlighted_original,
    render_legend_chips,
    render_minimal_brand,
    render_network_badge,
    render_network_warning_banner,
    render_pending_owner_guard_card,
    render_sensitive_export_warning,
    render_status_badge,
)

UPLOAD_TYPES = sorted(ext.lstrip(".") for ext in SUPPORTED_EXTENSIONS)
IDLE_WATCH_INTERVAL_SECONDS = 15


@st.cache_resource
def get_anonymizer() -> JapaneseAnonymizer:
    return JapaneseAnonymizer(DICTIONARY_DB_PATH, use_presidio=True, seed_json_path=LOCAL_DICT_PATH)


def _release_floor_provider() -> tuple[datetime | None, str]:
    info = find_release_floor(local_release_info=LOCAL_RELEASE_INFO_PATH)
    if info is None:
        return None, ""
    return info.built_at, info.label


@st.cache_resource
def get_logger() -> AuditLogger:
    return AuditLogger(
        AUDIT_DB_PATH,
        legacy_db_path=LEGACY_AUDIT_DB_PATH,
        policy_path=PLAN_POLICY_PATH,
        enforce_clock_guard=True,
        release_floor_provider=_release_floor_provider,
    )


@st.cache_resource
def get_clock_guard() -> ClockGuard:
    return ClockGuard(
        get_logger(),
        helper_path=CLOCK_HELPER_PATH,
        local_release_info=LOCAL_RELEASE_INFO_PATH,
    )


@st.cache_resource
def _run_daily_audit_maintenance(jst_date_key: str) -> bool:
    """起動時および JST 日付跨ぎ時（1 日 1 回）に保持期間ローテーション（安全弁付き）を実行する."""
    _ = jst_date_key
    logger = get_logger()
    logger.prune_expired_logs()
    return True


@st.cache_resource
def get_auth_store() -> AuthStore:
    return AuthStore(AUDIT_DB_PATH)


def _init_session_defaults() -> None:
    st.session_state.setdefault("uploader_nonce", 0)
    st.session_state.setdefault("show_add_uploader", False)
    st.session_state.setdefault("active_detail_id", None)
    st.session_state.setdefault("show_settings", False)
    st.session_state.setdefault("settings_focus_clock", False)
    st.session_state.setdefault("settings_focus_bcp", False)
    st.session_state.setdefault("auth_user", None)
    st.session_state.setdefault("last_activity_ts", None)


def _rerun_app() -> None:
    if "scope" in inspect.signature(st.rerun).parameters:
        st.rerun(scope="app")
    else:
        st.rerun()


def _clear_auth_session(*, notice: str = "") -> None:
    """認証セッションおよび画面一時状態のみを消去する（未保存ファイルは保持）."""
    st.session_state["auth_user"] = None
    st.session_state["last_activity_ts"] = None
    st.session_state["active_detail_id"] = None
    st.session_state["show_settings"] = False
    st.session_state["settings_focus_clock"] = False
    st.session_state["settings_focus_bcp"] = False
    st.session_state["show_add_uploader"] = False
    st.session_state.pop("completed_info", None)
    st.session_state.pop("pending_download", None)
    st.session_state.pop("last_audit_verify", None)
    st.session_state.pop("bcp_inspect_result", None)
    st.session_state.pop("init_bcp_inspect", None)
    st.session_state.pop("dict_flash_success", None)
    st.session_state.pop("bcp_flash_success", None)
    st.session_state.pop("clock_flash_success", None)
    if notice:
        st.session_state["auth_notice"] = notice


def _logout_and_lock(
    logger: AuditLogger,
    *,
    action: str = "LOGOUT",
    note: str = "",
    notice: str = "ロックしました。",
    full_app_rerun: bool = False,
) -> None:
    user: AuthUser | None = st.session_state.get("auth_user")
    if user is not None:
        logger.log_event(
            action=action,
            status="INFO",
            note=note,
            operator_id=user.operator_id,
            operator_name=user.display_name,
            operator_role=user.role,
        )
    _clear_auth_session(notice=notice)
    if full_app_rerun:
        _rerun_app()
    else:
        st.rerun()


def _operator_kwargs(user: AuthUser) -> dict[str, str]:
    return user.to_context().as_kwargs()


@st.fragment(run_every=IDLE_WATCH_INTERVAL_SECONDS)
def _idle_lock_watcher(timeout_minutes: int) -> None:
    """無操作タイムアウトを定期監視し、超過時のみ全画面を自動ロックする（last_activity_ts は更新しない）."""
    user: AuthUser | None = st.session_state.get("auth_user")
    last_ts = st.session_state.get("last_activity_ts")
    if user is None or last_ts is None:
        return
    if is_session_idle_expired(float(last_ts), timeout_minutes):
        _logout_and_lock(
            get_logger(),
            action="AUTO_LOCK",
            note=f"timeout_min={timeout_minutes}; trigger=watcher",
            notice=f"一定時間（{timeout_minutes}分）操作がなかったため、自動的にロックしました。",
            full_app_rerun=True,
        )


def _close_detail_dialog() -> None:
    st.session_state["active_detail_id"] = None


def _close_settings_dialog() -> None:
    st.session_state["show_settings"] = False
    st.session_state["settings_focus_clock"] = False
    st.session_state["settings_focus_bcp"] = False


def _reset_runtime_after_bcp_restore(*, notice: str) -> None:
    """BCP 復元直後にキャッシュ（辞書 Trie / Logger）とセッション状態を完全にリフレッシュする."""
    st.cache_resource.clear()
    _clear_auth_session(notice=notice)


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
    current_user: AuthUser,
    app_settings: AppSettings,
) -> None:
    """ドロップ／選択されたファイルを即座に匿名化・自動チェックする."""
    if not uploaded_files:
        return

    threshold = float(app_settings.score_threshold)
    progress = st.progress(0.0, text="匿名化しています…")
    errors: list[str] = []

    for idx, uf in enumerate(uploaded_files):
        try:
            outcome = ingest_uploaded_file(
                uf.name,
                uf.getvalue(),
                anonymizer,
                logger,
                score_threshold=threshold,
                **_operator_kwargs(current_user),
            )
        except ClockAnomalyError as exc:
            progress.empty()
            st.error(str(exc))
            st.rerun()
            return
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
    current_user: AuthUser,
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
            try:
                quarantine_item(
                    item_id,
                    reason_txt,
                    logger,
                    edited_text=edited_text,
                    **_operator_kwargs(current_user),
                )
            except ClockAnomalyError as exc:
                st.error(str(exc))
                st.rerun()
                return
            st.session_state.pop(edit_key, None)
            st.session_state["active_detail_id"] = None
            st.rerun()

    with act_ok:
        if st.button("✓ 確認OK（確定）", type="primary", key=f"ok_{item_id}", use_container_width=True):
            save_item_review(item_id, edited_text, local_dict_source=anonymizer.dictionary)
            st.session_state["active_detail_id"] = None
            st.rerun()


# ==============================================================================
# 設定ウィンドウ（モーダル：ロール別にタブ・機能を厳格分離）
# ==============================================================================
def _render_dictionary_settings_tab(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    *,
    auth_store: AuthStore | None = None,
    clock_blocked: bool = False,
) -> None:
    """地元辞書の閲覧・追加・削除（論理無効化）・再有効化および管理者専用エクスポート／マージ取込."""
    dict_flash = st.session_state.pop("dict_flash_success", None)
    if dict_flash:
        st.success(str(dict_flash))

    if clock_blocked:
        st.error("時刻異常を検知中のため、辞書の追加・削除・出力・取込は一時停止しています。")

    categories = anonymizer.dictionary.categories
    for cat, terms in categories.items():
        st.markdown(f"**{html.escape(cat)}**（{len(terms)}件）")
        _render_chips(terms, icon="🏷️")

    st.divider()
    with st.form("add_dict_term_modal", clear_on_submit=True):
        st.markdown("**語句を追加**")
        cat_options = list(categories.keys()) or ["LOCAL_FACILITY", "LOCAL_ORG", "LOCAL_AREA"]
        c1, c2 = st.columns([1, 2])
        with c1:
            new_cat = st.selectbox("カテゴリ", options=cat_options, key="dict_add_cat")
        with c2:
            new_term = st.text_input("追加する固有名詞", placeholder="例：〇〇小学校", key="dict_add_term")
        if st.form_submit_button(
            "辞書に追加",
            type="primary",
            disabled=clock_blocked,
            use_container_width=True,
        ):
            try:
                added = add_dictionary_term_with_audit(
                    anonymizer.dictionary,
                    new_cat,
                    new_term,
                    logger,
                    **_operator_kwargs(current_user),
                )
            except ClockAnomalyError as exc:
                st.error(str(exc))
                return
            if added:
                st.session_state["dict_flash_success"] = f"追加しました：{new_term.strip()}"
                st.rerun()
            else:
                st.warning("空文字、またはすでに登録済みの語句です。")

    non_empty_cats = [cat for cat, terms in categories.items() if terms]
    if non_empty_cats:
        st.divider()
        st.markdown("**語句を削除（無効化）**")
        del_cat = st.selectbox("削除対象カテゴリ", options=non_empty_cats, key="dict_del_cat")
        del_terms = categories.get(del_cat, [])
        del_term = st.selectbox("削除する語句", options=del_terms, key="dict_del_term")
        if st.button(
            "選択した語句を辞書から削除",
            key="dict_del_btn",
            disabled=clock_blocked,
            use_container_width=True,
        ):
            try:
                disabled = disable_dictionary_term_with_audit(
                    anonymizer.dictionary,
                    del_cat,
                    del_term,
                    logger,
                    **_operator_kwargs(current_user),
                )
            except ClockAnomalyError as exc:
                st.error(str(exc))
                return
            if disabled:
                st.session_state["dict_flash_success"] = "選択した語句を削除（無効化）しました。"
                st.rerun()
            else:
                st.warning("対象の語句はすでに削除されています。")

    # 無効化済み語句の再有効化（誤検出除外の見直し用）
    inactive_terms = [
        row for row in anonymizer.dictionary.list_terms(include_inactive=True) if int(row.get("is_active", 1)) == 0
    ]
    if inactive_terms:
        with st.expander(f"無効化済みの語句を確認・再有効化（{len(inactive_terms)}件）"):
            inact_options = [(str(r["category"]), str(r["term"])) for r in inactive_terms]
            picked_inact = st.selectbox(
                "再有効化する語句",
                options=inact_options,
                format_func=lambda pair: f"[{pair[0]}] {pair[1]}",
                key="dict_reenable_select",
            )
            if st.button(
                "選択した語句を再有効化",
                key="dict_reenable_btn",
                disabled=clock_blocked,
                use_container_width=True,
            ):
                try:
                    enabled = enable_dictionary_term_with_audit(
                        anonymizer.dictionary,
                        picked_inact[0],
                        picked_inact[1],
                        logger,
                        **_operator_kwargs(current_user),
                    )
                except ClockAnomalyError as exc:
                    st.error(str(exc))
                    return
                if enabled:
                    st.session_state["dict_flash_success"] = f"再有効化しました：{picked_inact[1]}"
                    st.rerun()

    # 管理者専用：育成辞書の持ち出し・更新辞書 USB 安全マージ・他拠点辞書マージ（§8.4）
    if auth_store is not None and has_permission(current_user.role, "manage_dictionary_transfer"):
        st.divider()
        st.markdown("**管理者専用：育成辞書のエクスポート・安全マージ取込**")

        # 1. 棚卸し・拠点展開用エクスポート（USB:/辞書_出力/）
        with st.expander(f"📤 育成辞書を USB へエクスポート（USB / {USB_DICT_EXPORT_DIRNAME}）"):
            st.markdown(
                render_sensitive_export_warning(
                    "機密情報の持ち出し注意",
                    "育成辞書には職員名・取引先名等の機密情報が含まれるため、組織承認済みの暗号化 USB のみを使用してください。",
                ),
                unsafe_allow_html=True,
            )
            exp_scope = st.selectbox(
                "出力対象",
                options=["user_custom", "all_active"],
                format_func=lambda s: "お客様育成辞書のみ（user_custom）" if s == "user_custom" else "有効な全辞書（マスタ＋育成）",
                key="dict_exp_scope",
            )
            exp_encrypt = st.toggle(
                "パスフレーズで暗号化アーカイブ（.cgdict）として出力する",
                value=False,
                key="dict_exp_encrypt_toggle",
            )
            usb_mounts = find_usb_mounts()
            target_usb: Path | None = None
            if len(usb_mounts) == 1:
                target_usb = usb_mounts[0]
                st.caption(f"出力先：{target_usb.name or str(target_usb)} / {USB_DICT_EXPORT_DIRNAME}")
            elif len(usb_mounts) > 1:
                target_usb = st.selectbox(
                    "出力先 USB",
                    options=usb_mounts,
                    format_func=lambda p: p.name or str(p),
                    key="dict_exp_usb_select",
                )
            else:
                st.caption("書き込み可能な USB メモリを接続してください。")

            with st.form("admin_dict_export_form", clear_on_submit=True):
                exp_pass1 = ""
                exp_pass2 = ""
                if exp_encrypt:
                    ep1, ep2 = st.columns(2)
                    with ep1:
                        exp_pass1 = st.text_input(
                            f"暗号化パスフレーズ（{MIN_PASSPHRASE_LENGTH}文字以上）",
                            type="password",
                        )
                    with ep2:
                        exp_pass2 = st.text_input("暗号化パスフレーズ（確認）", type="password")
                consent_ok = st.checkbox(
                    "組織承認済みの暗号化 USB を使用し、機密情報の取り扱いに同意します",
                    value=False,
                )
                reauth_pin = st.text_input(
                    "管理者 PIN 再認証（4〜6桁数字・必須）",
                    type="password",
                    max_chars=6,
                )
                exp_submitted = st.form_submit_button(
                    f"USB（{USB_DICT_EXPORT_DIRNAME}）へエクスポート",
                    type="primary",
                    disabled=clock_blocked or (target_usb is None),
                    use_container_width=True,
                )

            if exp_submitted and target_usb is not None:
                if exp_encrypt and exp_pass1 != exp_pass2:
                    st.error("確認用の暗号化パスフレーズが一致しません。")
                else:
                    try:
                        exp_res = export_dictionary_to_usb(
                            anonymizer.dictionary,
                            target_usb,
                            logger,
                            auth_store,
                            scope=exp_scope,
                            consent_confirmed=consent_ok,
                            admin_pin=reauth_pin,
                            encrypt=exp_encrypt,
                            passphrase=exp_pass1,
                            **_operator_kwargs(current_user),
                        )
                        if exp_res.ok:
                            st.session_state["dict_flash_success"] = exp_res.message
                            st.rerun()
                        else:
                            st.error(exp_res.message)
                    except (PermissionError, ClockAnomalyError, OSError) as exc:
                        st.error(str(exc))

        # 2. 更新辞書 USB（月額サービス／買い切りオプション）ワンクリック安全マージ
        with st.expander("📥 更新辞書 USB パックをワンクリック安全マージ（署名 .sha256 必須）"):
            st.caption("※お客様育成語句（user_custom）や誤検出除外（無効化）設定は一切上書き・復活させません。")
            detected_packs = discover_usb_dictionary_packs()
            if detected_packs:
                pack_map = {str(p.path): p for p in detected_packs}
                picked_pack_key = st.selectbox(
                    "USB 内で検出された更新辞書パック",
                    options=list(pack_map.keys()),
                    format_func=lambda k: (
                        f"{pack_map[k].pack_name}（v{pack_map[k].version} / {pack_map[k].term_count}語 / {pack_map[k].path.name}）"
                    ),
                    key="dict_pack_usb_select",
                )
                if st.button(
                    "選択した更新辞書パックを安全マージ取込",
                    type="primary",
                    disabled=clock_blocked,
                    use_container_width=True,
                    key="dict_pack_usb_import_btn",
                ):
                    try:
                        imp_res = import_signed_dictionary_pack(
                            anonymizer.dictionary,
                            pack_map[picked_pack_key].path,
                            logger,
                            auth_store=auth_store,
                            **_operator_kwargs(current_user),
                        )
                        if imp_res.ok:
                            st.session_state["dict_flash_success"] = imp_res.message
                            st.rerun()
                        else:
                            st.error(imp_res.message)
                    except (PermissionError, ClockAnomalyError) as exc:
                        st.error(str(exc))
            else:
                st.caption("USB 内に署名付き更新辞書パック（.json ＋ .json.sha256）は検出されませんでした。")

            st.markdown("**またはファイルを選択して取込（.json ＋ .sha256 必須）**")
            up_pack = st.file_uploader("更新辞書パック (.json)", type=["json"], key="dict_pack_file_up")
            up_sha = st.file_uploader("署名チェックサム (.sha256)", type=["sha256", "txt"], key="dict_pack_sha_up")
            if st.button(
                "アップロードした更新辞書パックを取り込む",
                disabled=clock_blocked or (up_pack is None) or (up_sha is None),
                use_container_width=True,
                key="dict_pack_upload_btn",
            ):
                assert up_pack is not None and up_sha is not None
                with tempfile.TemporaryDirectory(prefix="cleangate_pack_up_") as tmp_str:
                    tmp_dir = Path(tmp_str)
                    safe_pack_name = Path(up_pack.name).name or "update_pack.json"
                    pack_file = tmp_dir / safe_pack_name
                    pack_file.write_bytes(up_pack.getvalue())
                    Path(f"{pack_file}.sha256").write_bytes(up_sha.getvalue())
                    try:
                        imp_res = import_signed_dictionary_pack(
                            anonymizer.dictionary,
                            pack_file,
                            logger,
                            auth_store=auth_store,
                            **_operator_kwargs(current_user),
                        )
                        if imp_res.ok:
                            st.session_state["dict_flash_success"] = imp_res.message
                            st.rerun()
                        else:
                            st.error(imp_res.message)
                    except (PermissionError, ClockAnomalyError) as exc:
                        st.error(str(exc))

        # 3. 他拠点辞書（JSON / CSV / 暗号化 .cgdict）のマージ取込 ＆ パック履歴
        with st.expander("🔄 他拠点辞書（JSON / CSV / .cgdict）マージ取込 ＆ 取込履歴"):
            usb_dict_files = discover_usb_custom_dictionaries()
            if usb_dict_files:
                with st.form("admin_dict_custom_usb_form", clear_on_submit=True):
                    picked_custom = st.selectbox(
                        "USB 内の辞書ファイル",
                        options=usb_dict_files,
                        format_func=lambda p: f"{p.parent.name}/{p.name}",
                    )
                    custom_pass = st.text_input(
                        "暗号化ファイル（.cgdict）の復号パスフレーズ（.json / .csv は空欄で可）",
                        type="password",
                    )
                    custom_usb_sub = st.form_submit_button(
                        "選択した USB 辞書を非破壊マージ取込",
                        disabled=clock_blocked,
                        use_container_width=True,
                    )
                if custom_usb_sub:
                    try:
                        res = import_custom_dictionary_file(
                            anonymizer.dictionary,
                            picked_custom,
                            logger,
                            auth_store=auth_store,
                            passphrase=custom_pass,
                            **_operator_kwargs(current_user),
                        )
                        if res.ok:
                            st.session_state["dict_flash_success"] = res.message
                            st.rerun()
                        else:
                            st.error(res.message)
                    except (PermissionError, ClockAnomalyError, OSError, sqlite3.Error, ValueError) as exc:
                        st.error(str(exc))
            else:
                st.caption("USB 内に辞書ファイル（.json / .csv / .cgdict）は検出されませんでした。")

            up_custom = st.file_uploader(
                "またはファイルを選択（.json / .csv）",
                type=["json", "csv"],
                key="dict_custom_file_up",
            )
            if st.button(
                "選択したファイルをマージ取込",
                disabled=clock_blocked or (up_custom is None),
                use_container_width=True,
                key="dict_custom_up_btn",
            ):
                assert up_custom is not None
                with tempfile.TemporaryDirectory(prefix="cleangate_custom_up_") as tmp_str:
                    safe_name = Path(up_custom.name).name or "custom_dict.json"
                    dst_file = Path(tmp_str) / safe_name
                    dst_file.write_bytes(up_custom.getvalue())
                    try:
                        res = import_custom_dictionary_file(
                            anonymizer.dictionary,
                            dst_file,
                            logger,
                            auth_store=auth_store,
                            **_operator_kwargs(current_user),
                        )
                        if res.ok:
                            st.session_state["dict_flash_success"] = res.message
                            st.rerun()
                        else:
                            st.error(res.message)
                    except (PermissionError, ClockAnomalyError) as exc:
                        st.error(str(exc))

            packs = anonymizer.dictionary.list_packs()
            if packs:
                st.markdown("**取込済み辞書パック履歴**")
                p_df = pd.DataFrame(packs)
                p_cols = [
                    c
                    for c in ("imported_at", "pack_name", "pack_type", "version", "added_count", "skipped_count", "imported_by")
                    if c in p_df.columns
                ]
                st.dataframe(p_df[p_cols], use_container_width=True, hide_index=True)


def _render_user_management_tab(
    auth_store: AuthStore,
    logger: AuditLogger,
    current_user: AuthUser,
) -> None:
    """管理者専用：担当者の追加・PIN リセット・論理無効化."""
    if not has_permission(current_user.role, "manage_users"):
        st.error("この操作は管理者のみ実行できます。")
        return

    all_users = auth_store.list_all_users()
    rows = [
        {
            "担当者 ID": u.operator_id,
            "氏名": u.display_name,
            "権限": u.role_label,
            "状態": "有効" if u.is_active else "無効（削除済）",
            "失敗回数": u.failed_attempts,
        }
        for u in all_users
    ]
    st.markdown("**登録済み担当者一覧**")
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    st.divider()
    with st.form("admin_add_user_form", clear_on_submit=True):
        st.markdown("**新規担当者の追加**")
        u1, u2 = st.columns(2)
        with u1:
            new_id = st.text_input("担当者 ID（半角英数字）", placeholder="例：emp001")
        with u2:
            new_name = st.text_input("氏名", placeholder="例：山田 太郎")
        u3, u4, u5 = st.columns(3)
        with u3:
            new_role = st.selectbox(
                "権限",
                options=["operator", "admin"],
                format_func=lambda r: ROLE_LABELS[r],
            )
        with u4:
            new_pin = st.text_input("初期 PIN（4〜6桁数字）", type="password", max_chars=6)
        with u5:
            new_pin_confirm = st.text_input("初期 PIN（確認）", type="password", max_chars=6)
        if st.form_submit_button("担当者を追加", type="primary", use_container_width=True):
            if new_pin != new_pin_confirm:
                st.error("確認用 PIN が一致しません。")
            else:
                try:
                    created = auth_store.add_user(
                        new_id,
                        new_name,
                        new_role,
                        new_pin,
                        actor_id=current_user.operator_id,
                    )
                    logger.log_event(
                        action="USER_ADD",
                        status="INFO",
                        note=f"target_id={created.operator_id}; role={created.role}",
                        **_operator_kwargs(current_user),
                    )
                    st.success(f"担当者を追加しました：{created.display_name}（{created.operator_id}）")
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))

    active_users = auth_store.list_active_users()
    if active_users:
        st.divider()
        with st.form("admin_reset_pin_form", clear_on_submit=True):
            st.markdown("**PIN の再設定（ロック解除含む）**")
            target_reset = st.selectbox(
                "対象担当者",
                options=[u.operator_id for u in active_users],
                format_func=lambda oid: next(
                    f"{u.display_name}（{u.operator_id} / {u.role_label}）"
                    for u in active_users
                    if u.operator_id == oid
                ),
            )
            r1, r2 = st.columns(2)
            with r1:
                reset_pin_val = st.text_input("新しい PIN（4〜6桁数字）", type="password", max_chars=6)
            with r2:
                reset_pin_confirm = st.text_input("新しい PIN（確認）", type="password", max_chars=6)
            if st.form_submit_button("PIN を再設定", use_container_width=True):
                if reset_pin_val != reset_pin_confirm:
                    st.error("確認用 PIN が一致しません。")
                else:
                    try:
                        auth_store.reset_pin(
                            target_reset,
                            reset_pin_val,
                            actor_id=current_user.operator_id,
                        )
                        logger.log_event(
                            action="USER_PIN_RESET",
                            status="INFO",
                            note=f"target_id={target_reset}",
                            **_operator_kwargs(current_user),
                        )
                        st.success(f"PIN を再設定しました（{target_reset}）。")
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))

    removable_users = [u for u in active_users if u.operator_id != current_user.operator_id]
    if removable_users:
        st.divider()
        st.markdown("**担当者の削除（ログイン無効化）**")
        st.caption("※過去の操作履歴を保持するため、アカウントは無効化扱いとなりログイン不可になります。")
        target_disable = st.selectbox(
            "削除する担当者",
            options=[u.operator_id for u in removable_users],
            format_func=lambda oid: next(
                f"{u.display_name}（{u.operator_id} / {u.role_label}）"
                for u in removable_users
                if u.operator_id == oid
            ),
            key="admin_disable_user_select",
        )
        if st.button("選択した担当者を削除（無効化）", key="admin_disable_user_btn", use_container_width=True):
            try:
                disabled = auth_store.disable_user(target_disable, actor_id=current_user.operator_id)
                logger.log_event(
                    action="USER_DISABLE",
                    status="INFO",
                    note=f"target_id={disabled.operator_id}; role={disabled.role}",
                    **_operator_kwargs(current_user),
                )
                st.success(f"担当者を無効化しました：{disabled.display_name}（{disabled.operator_id}）")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))


def _render_admin_options_tab(
    auth_store: AuthStore,
    logger: AuditLogger,
    net_status: NetworkStatus,
    current_user: AuthUser,
    app_settings: AppSettings,
    *,
    clock_blocked: bool = False,
) -> None:
    """管理者専用：通信状態・詳細オプション（永続化）・隔離ファイル管理."""
    if not has_permission(current_user.role, "manage_settings"):
        st.error("この操作は管理者のみ実行できます。")
        return

    if clock_blocked:
        st.error("時刻異常を検知中のため、詳細オプションの変更は一時停止しています。")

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

    with st.form("admin_settings_form"):
        idle_min = st.slider(
            "無操作自動ロック時間（分）",
            min_value=IDLE_TIMEOUT_MIN_MINUTES,
            max_value=IDLE_TIMEOUT_MAX_MINUTES,
            value=int(app_settings.idle_timeout_minutes),
            step=1,
            help="画面操作がない状態が続いたときに自動でロックするまでの時間です（既定：3分）。",
        )
        threshold = st.slider(
            "AI 検出感度（低いほど厳格）",
            min_value=0.10,
            max_value=0.95,
            value=float(app_settings.score_threshold),
            step=0.05,
        )
        del_src = st.toggle(
            "保存後、USB 内の元ファイルを自動削除する（既定：OFF）",
            value=bool(app_settings.delete_usb_source),
            help="ON にすると、接続中の USB 内からファイル名と内容（SHA-256）が完全一致する元ファイルを自動で消去します。",
        )
        if st.form_submit_button(
            "設定を保存",
            type="primary",
            disabled=clock_blocked,
            use_container_width=True,
        ):
            try:
                logger.assert_clock_safe(**_operator_kwargs(current_user))
                saved = auth_store.update_settings(
                    idle_timeout_minutes=int(idle_min),
                    score_threshold=float(threshold),
                    delete_usb_source=bool(del_src),
                    actor_id=current_user.operator_id,
                )
                logger.log_event(
                    action="SETTINGS_UPDATE",
                    status="INFO",
                    note=(
                        f"idle_timeout_minutes={saved.idle_timeout_minutes}; "
                        f"score_threshold={saved.score_threshold:.2f}; "
                        f"delete_usb_source={int(saved.delete_usb_source)}"
                    ),
                    **_operator_kwargs(current_user),
                )
                st.success("設定を保存しました。")
                st.rerun()
            except (ValueError, ClockAnomalyError) as exc:
                st.error(str(exc))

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
    st.caption(f"Version: {APP_VERSION} ｜ Build: {BUILD_TIMESTAMP} ｜ Output: UTF-8 (LF)")


def _render_audit_log_tab(logger: AuditLogger, current_user: AuthUser) -> None:
    """管理者専用：監査ログ閲覧・改ざん整合性検証・提出用 USB エクスポート（削除・編集は完全禁止）."""
    if not has_permission(current_user.role, "view_audit_logs"):
        st.error("この操作は管理者のみ実行できます。")
        return

    st.caption("※監査ログは追記専用・閲覧専用です（管理者を含め削除・編集はできません）。")

    # 1. 保持ポリシー（読み取り専用）
    policy = logger.get_plan_policy()
    st.markdown(
        render_audit_policy_card(
            policy.description,
            policy.audit_retention_days,
            fallback_reason=policy.fallback_reason,
        ),
        unsafe_allow_html=True,
    )

    # 2. ハッシュチェーン整合性検証
    st.markdown("**改ざん検知・整合性検証**")
    if st.button(
        "ハッシュチェーン整合性検証を実行",
        key="audit_verify_chain_btn",
        use_container_width=True,
    ):
        verify_res = logger.verify_chain(
            record_audit=True,
            **_operator_kwargs(current_user),
        )
        st.session_state["last_audit_verify"] = verify_res

    last_verify: AuditVerificationResult | None = st.session_state.get("last_audit_verify")
    if last_verify is not None:
        st.markdown(
            render_audit_verify_banner(
                ok=last_verify.ok,
                total_rows=last_verify.total_rows,
                verified_rows=last_verify.verified_rows,
                legacy_rows=last_verify.legacy_rows,
                tampered_ids=last_verify.tampered_ids,
                checked_at=last_verify.checked_at,
            ),
            unsafe_allow_html=True,
        )
        if last_verify.issues:
            for issue in last_verify.issues[:10]:
                st.error(f"ID {issue.row_id}: {issue.reason}")
            if len(last_verify.issues) > 10:
                st.caption(f"…ほか {len(last_verify.issues) - 10} 件の不整合")

    # 3. 監査提出用 USB エクスポート
    st.divider()
    st.markdown(f"**監査提出用 USB エクスポート（USB / {USB_AUDIT_EXPORT_DIRNAME}）**")
    if has_permission(current_user.role, "export_audit_logs"):
        preset_labels = {
            "this_month": "今月",
            "last_month": "前月",
            "this_fiscal_year": "今年度（4月〜現在）",
            "all": "全期間",
            "custom": "任意期間を指定",
        }
        preset = st.selectbox(
            "出力対象期間",
            options=list(preset_labels.keys()),
            format_func=lambda k: preset_labels[k],
            key="audit_export_preset",
        )
        custom_from: date | None = None
        custom_to: date | None = None
        if preset == "custom":
            min_pick = date(2020, 1, 1)
            max_pick = date(2099, 12, 31)
            today_jst = datetime.now(JST).date()
            safe_today = max(min_pick, min(max_pick, today_jst))
            dc1, dc2 = st.columns(2)
            with dc1:
                custom_from = st.date_input(
                    "開始日",
                    value=safe_today.replace(day=1),
                    min_value=min_pick,
                    max_value=max_pick,
                    key="audit_exp_from",
                )
            with dc2:
                custom_to = st.date_input(
                    "終了日",
                    value=safe_today,
                    min_value=min_pick,
                    max_value=max_pick,
                    key="audit_exp_to",
                )

        usb_mounts = find_usb_mounts()
        target_usb = None
        if len(usb_mounts) == 1:
            target_usb = usb_mounts[0]
            st.caption(f"出力先：{target_usb.name or str(target_usb)} / {USB_AUDIT_EXPORT_DIRNAME}")
        elif len(usb_mounts) > 1:
            target_usb = st.selectbox(
                "出力先 USB",
                options=usb_mounts,
                format_func=lambda p: p.name or str(p),
                key="audit_export_usb_select",
            )
        else:
            st.caption("USB メモリを接続すると監査提出用ファイル（CSV＋検証レポート）を書き出せます。")

        if st.button(
            f"USB（{USB_AUDIT_EXPORT_DIRNAME}）へ出力する",
            type="primary",
            disabled=target_usb is None,
            use_container_width=True,
            key="audit_export_usb_btn",
        ):
            assert target_usb is not None
            try:
                d_from, d_to = resolve_export_date_range(
                    preset,
                    custom_from=custom_from,
                    custom_to=custom_to,
                )
                exp_res = logger.export_audit_package(
                    target_usb,
                    date_from=d_from,
                    date_to=d_to,
                    policy=policy,
                    **_operator_kwargs(current_user),
                )
                st.session_state["last_audit_verify"] = exp_res.verification
                st.success(
                    f"{exp_res.exported_count} 件を書き出しました："
                    f"{exp_res.csv_path.name} / {exp_res.report_path.name}"
                )
                st.caption(f"CSV SHA-256: {exp_res.csv_sha256}")
            except (ValueError, OSError) as exc:
                st.error(f"監査ログの出力に失敗しました: {exc}")

    # 4. 監査ログ一覧（直近 200 件・フィルタ付き）
    st.divider()
    st.markdown("**直近の監査ログ**")
    action_filter = st.selectbox(
        "操作種別で絞り込み",
        options=[
            "ALL",
            "ANONYMIZE",
            "APPROVE_EXPORT",
            "APPROVE_DOWNLOAD",
            "QUARANTINE",
            "DISCARD",
            "DICT_ADD",
            "DICT_DELETE",
            "DICT_EXPORT",
            "DICT_IMPORT",
            "DICT_PACK_IMPORT",
            "LOGIN_OK",
            "LOGIN_FAIL",
            "LOGOUT",
            "AUTO_LOCK",
            "USER_ADD",
            "USER_DISABLE",
            "USER_PIN_RESET",
            "SETTINGS_UPDATE",
            "AUDIT_VERIFY",
            "AUDIT_EXPORT",
            "RETENTION_PRUNE",
            "BACKUP_EXPORT",
            "BACKUP_RESTORE",
            "TIME_CHECK",
            "TIME_ADJUST",
            "CLOCK_ANOMALY",
        ],
        format_func=lambda a: "すべて表示" if a == "ALL" else a,
        key="audit_log_action_filter",
    )
    logs = logger.fetch_recent(
        200,
        action=None if action_filter == "ALL" else action_filter,
    )
    if logs:
        df = pd.DataFrame(logs)
        for hash_col in ("input_sha256", "output_sha256", "dictionary_sha256"):
            if hash_col in df.columns:
                df[hash_col] = df[hash_col].map(lambda v: str(v)[:12] if v else "")
        if "manual_edited" in df.columns:
            df["manual_edited"] = df["manual_edited"].map(lambda v: "あり" if int(v or 0) else "なし")
        cols = [
            c
            for c in (
                "id",
                "timestamp",
                "operator_id",
                "operator_name",
                "action",
                "status",
                "filename",
                "manual_edited",
                "recheck_warnings_count",
                "input_sha256",
                "output_sha256",
                "dictionary_sha256",
                "note",
            )
            if c in df.columns
        ]
        st.dataframe(df[cols], use_container_width=True, hide_index=True)
    else:
        st.caption("該当する記録がありません。")


def _resolve_safe_clock_input_date(now_date: date, clock_status: ClockStatus) -> date:
    """CMOS 電池切れ（1970年）や 2099 年超でも st.date_input が有効レンジ内に収まる既定日付を返す."""
    min_d = date(2020, 1, 1)
    max_d = date(2099, 12, 31)
    if min_d <= now_date <= max_d:
        return now_date
    if clock_status.trusted_latest is not None:
        ref_d = clock_status.trusted_latest.date()
        if min_d <= ref_d <= max_d:
            return ref_d
    if clock_status.release_floor is not None:
        fl_d = clock_status.release_floor.built_at.date()
        if min_d <= fl_d <= max_d:
            return fl_d
    return date(2026, 1, 1)


def _render_clock_settings_tab(
    clock_guard: ClockGuard,
    clock_status: ClockStatus,
    auth_store: AuthStore,
    current_user: AuthUser,
) -> None:
    """管理者専用：オフライン時刻点検（TIME_CHECK）・時刻校正（TIME_ADJUST）."""
    if not has_permission(current_user.role, "manage_clock"):
        st.error("時刻点検・校正は管理者のみ実行できます。")
        return

    flash_msg = st.session_state.pop("clock_flash_success", None)
    if flash_msg:
        st.success(str(flash_msg))

    helper_ok, helper_msg = is_clock_helper_available(clock_guard.helper_path)
    floor_text = (
        f"{clock_status.release_floor.built_at.isoformat(timespec='seconds')}（{clock_status.release_floor.label}）"
        if clock_status.release_floor is not None
        else "参照対象なし"
    )
    st.markdown(
        render_clock_status_card(
            status_ok=clock_status.ok,
            now_iso=clock_status.now_iso,
            trusted_latest_iso=clock_status.trusted_latest_iso,
            last_check_iso=clock_status.last_check_or_adjust_iso,
            last_check_action=clock_status.last_check_or_adjust_action,
            release_floor_text=floor_text,
            helper_available=helper_ok,
            helper_message=helper_msg,
        ),
        unsafe_allow_html=True,
    )

    # 1. 定期点検（ズレなし確認 / 長期休業明け未来飛び解除）
    st.markdown("**① 定期時刻点検（ズレなし確認）**")
    if clock_status.ok or clock_status.can_resolve_by_time_check:
        if clock_status.can_resolve_by_time_check:
            st.warning(
                "前回の利用から 30 日以上経過しています。スマートフォン等の正確な時計と照合し、"
                "現在の端末時刻が正しければ下のボタンで承認解除できます。"
            )
        else:
            st.caption("スマートフォン等の正確な時計と照合し、ズレがなければ「ズレなし確認」を記録してください（30日ごとにリマインド表示）。")

        with st.form("admin_time_check_form", clear_on_submit=True):
            chk_memo = st.text_input(
                "確認メモ（任意）",
                placeholder="例：月次点検・スマホ時計と照合OK / 長期休業明け確認",
            )
            btn_label = (
                "✓ 現在時刻が正確であることを確認し、ブロックを解除（TIME_CHECK）"
                if clock_status.can_resolve_by_time_check
                else "✓ ズレなし確認を記録する（TIME_CHECK）"
            )
            if st.form_submit_button(btn_label, type="primary", use_container_width=True):
                try:
                    clock_guard.record_time_check(
                        note=chk_memo,
                        **_operator_kwargs(current_user),
                    )
                    st.session_state["last_activity_ts"] = time.time()
                    st.session_state["settings_focus_clock"] = True
                    st.session_state["clock_flash_success"] = "時刻点検（TIME_CHECK）を監査ログへ記録しました。"
                    st.rerun()
                except (PermissionError, ValueError) as exc:
                    st.error(str(exc))
    else:
        st.error(
            "時刻の巻き戻し、または配布パッケージ作成日時より過去の状態は「ズレなし確認」では解除できません。"
            "下の「② オフライン時刻校正」から正しい現在時刻を設定してください。"
        )

    # 2. オフライン時刻校正（TIME_ADJUST：管理者 PIN 再認証必須・大幅変更時は理由必須）
    st.divider()
    st.markdown("**② オフライン時刻校正（TIME_ADJUST）**")
    st.caption(
        "スマートフォン等の正確な時計に合わせて日時を入力してください。"
        "実行には管理者 PIN の再認証が必要であり、変更前後時刻・差分秒数・実施者が監査ログへ記録されます。"
    )

    now_jst = datetime.now(JST)
    default_adj_date = _resolve_safe_clock_input_date(now_jst.date(), clock_status)
    d_col, h_col, m_col, s_col = st.columns([2.2, 1.0, 1.0, 1.0])
    with d_col:
        target_date = st.date_input(
            "日付",
            value=default_adj_date,
            min_value=date(2020, 1, 1),
            max_value=date(2099, 12, 31),
            key="clock_adj_date",
        )
    with h_col:
        target_hour = st.number_input("時", min_value=0, max_value=23, value=now_jst.hour, step=1, key="clock_adj_hour")
    with m_col:
        target_minute = st.number_input("分", min_value=0, max_value=59, value=now_jst.minute, step=1, key="clock_adj_min")
    with s_col:
        target_second = st.number_input("秒", min_value=0, max_value=59, value=now_jst.second, step=1, key="clock_adj_sec")

    target_dt = datetime(
        target_date.year,
        target_date.month,
        target_date.day,
        int(target_hour),
        int(target_minute),
        int(target_second),
        tzinfo=JST,
    )
    preview_delta = int(round((target_dt - now_jst).total_seconds()))
    need_reason = requires_adjust_reason(preview_delta)

    st.caption(
        f"校正プレビュー: {now_jst.isoformat(timespec='seconds')} → "
        f"{target_dt.isoformat(timespec='seconds')}（差分目安: {format_delta_human(preview_delta)}）"
    )
    if need_reason:
        st.warning(
            "⚠️ 1 分を超える巻き戻し、または 1 日を超える大幅な時刻変更です。"
            "監査証跡のため、変更理由の入力が必須となります。"
        )

    with st.form("admin_time_adjust_form", clear_on_submit=True):
        reason_label = "変更理由（必須）" if need_reason else "変更理由（任意）"
        adj_reason = st.text_input(
            reason_label,
            placeholder="例：月次点検で2分進みを補正 / CMOS電池交換後の時刻復旧",
        )
        admin_pin = st.text_input(
            "管理者 PIN 再認証（4〜6桁数字・必須）",
            type="password",
            max_chars=6,
        )
        submitted = st.form_submit_button(
            "🕒 時刻を校正して監査ログに記録する",
            type="primary" if not clock_status.ok else "secondary",
            disabled=not helper_ok,
            use_container_width=True,
        )
        if not helper_ok:
            st.caption(f"※ {helper_msg}")

    if submitted:
        res = clock_guard.adjust_system_clock(
            target_dt=target_dt,
            admin_pin=admin_pin,
            auth_store=auth_store,
            reason=adj_reason,
            **_operator_kwargs(current_user),
        )
        if res.ok:
            # OS 時刻変更直後のタイムスタンプ急変による意図しない自動ロックを防止
            st.session_state["last_activity_ts"] = time.time()
            st.session_state["settings_focus_clock"] = True
            st.session_state["clock_flash_success"] = res.message
            st.rerun()
        else:
            st.error(res.message)


def _render_bcp_backup_tab(
    logger: AuditLogger,
    auth_store: AuthStore,
    current_user: AuthUser,
    *,
    clock_blocked: bool = False,
) -> None:
    """管理者専用：故障 BCP・5 年後リプレイス用 暗号化バックアップ作成／復元（audit_and_auth_spec.md §8.5）."""
    if not has_permission(current_user.role, "manage_backup"):
        st.error("BCP バックアップおよび復元は管理者のみ実行できます。")
        return

    bcp_flash = st.session_state.pop("bcp_flash_success", None)
    if bcp_flash:
        st.success(str(bcp_flash))

    st.markdown(
        render_sensitive_export_warning(
            "バックアップ用パスフレーズ厳重保管のお願い",
            f"バックアップはパスフレーズ（{MIN_PASSPHRASE_LENGTH}文字以上）で暗号化されます。"
            "パスフレーズを紛失すると一切復元できないため、USB 媒体とは別に金庫等でオフライン保管してください。",
        ),
        unsafe_allow_html=True,
    )

    # 1. バックアップ作成
    st.markdown(f"**① まるごと暗号化バックアップを作成（USB / {USB_BACKUP_EXPORT_DIRNAME}）**")
    if clock_blocked:
        st.error("時刻異常を検知中のため、バックアップ作成は一時停止しています。")

    usb_mounts = find_usb_mounts()
    target_usb: Path | None = None
    if len(usb_mounts) == 1:
        target_usb = usb_mounts[0]
        st.caption(f"出力先：{target_usb.name or str(target_usb)} / {USB_BACKUP_EXPORT_DIRNAME}")
    elif len(usb_mounts) > 1:
        target_usb = st.selectbox(
            "出力先 USB",
            options=usb_mounts,
            format_func=lambda p: p.name or str(p),
            key="bcp_export_usb_select",
        )
    else:
        st.caption("書き込み可能な USB メモリを接続すると暗号化バックアップを書き出せます。")

    with st.form("admin_bcp_export_form", clear_on_submit=True):
        bp1, bp2 = st.columns(2)
        with bp1:
            bcp_pass1 = st.text_input(
                f"バックアップ用パスフレーズ（{MIN_PASSPHRASE_LENGTH}文字以上）",
                type="password",
            )
        with bp2:
            bcp_pass2 = st.text_input("パスフレーズ（確認）", type="password")
        bcp_pin = st.text_input("管理者 PIN 再認証（4〜6桁数字・必須）", type="password", max_chars=6)
        bcp_exp_sub = st.form_submit_button(
            f"暗号化バックアップを USB（{USB_BACKUP_EXPORT_DIRNAME}）へ作成",
            type="primary",
            disabled=clock_blocked or (target_usb is None),
            use_container_width=True,
        )

    if bcp_exp_sub and target_usb is not None:
        if bcp_pass1 != bcp_pass2:
            st.error("確認用パスフレーズが一致しません。")
        else:
            try:
                res = create_bcp_backup(
                    target_usb,
                    logger,
                    auth_store,
                    passphrase=bcp_pass1,
                    admin_pin=bcp_pin,
                    **_operator_kwargs(current_user),
                )
                if res.ok:
                    st.session_state["settings_focus_bcp"] = True
                    st.session_state["bcp_flash_success"] = (
                        f"{res.message}（監査ログ {res.audit_rows_count} 件・辞書 {res.dictionary_terms_count} 語・"
                        f"SHA-256: {res.archive_sha256[:16]}…）"
                    )
                    st.rerun()
                else:
                    st.error(res.message)
            except (PermissionError, ClockAnomalyError, OSError, sqlite3.Error, ValueError) as exc:
                st.error(str(exc))

    # 2. バックアップ検証・復元
    st.divider()
    st.markdown("**② 暗号化バックアップの検証・復元（既存 DB を自動退避して適用）**")
    if clock_blocked:
        st.error("時刻異常を検知中のため、バックアップ復元は一時停止しています（先に時刻点検・校正を完了してください）。")
    st.caption(
        "※復元先端末に既存の保持ポリシー設定（config/plan_policy.json）がある場合は上書きせず保護します。"
        "復元完了後は安全のため再ログイン画面へ戻ります。"
    )

    usb_backups = discover_usb_bcp_backups()
    if not usb_backups:
        st.caption(f"USB（{USB_BACKUP_EXPORT_DIRNAME} 等）に .cgbackup ファイルが見つかりません。")
        return

    picked_bcp = st.selectbox(
        "復元対象バックアップ（.cgbackup）",
        options=usb_backups,
        format_func=lambda p: f"{p.parent.name}/{p.name}",
        key="bcp_restore_file_select",
    )

    with st.form("admin_bcp_inspect_form", clear_on_submit=True):
        chk_pass = st.text_input("復号パスフレーズ（事前検証用）", type="password")
        if st.form_submit_button("① バックアップの整合性を事前検証（プレビュー）", use_container_width=True):
            insp = inspect_bcp_backup(picked_bcp, chk_pass)
            st.session_state["bcp_inspect_result"] = insp

    insp_cached: BcpInspectResult | None = st.session_state.get("bcp_inspect_result")
    if insp_cached is not None and insp_cached.archive_path == picked_bcp:
        if insp_cached.ok and insp_cached.counts is not None:
            policy_notice = ""
            if insp_cached.plan_policy_differs and insp_cached.backup_plan_policy and insp_cached.local_plan_policy:
                policy_notice = (
                    f"バックアップ元の保持ポリシー（{insp_cached.backup_plan_policy.get('plan', '')}）と"
                    f"この端末の固定設定（{insp_cached.local_plan_policy.plan}）が異なります。"
                    "復元時はこの端末の固定設定が維持されます。"
                )
            st.markdown(
                render_bcp_inspect_card(
                    archive_name=insp_cached.archive_path.name,
                    created_at=insp_cached.created_at,
                    created_by=f"{insp_cached.created_by_name} ({insp_cached.created_by_id})",
                    audit_rows=insp_cached.counts.get("audit_logs", 0),
                    dict_terms=insp_cached.counts.get("dictionary_terms", 0),
                    users_count=insp_cached.counts.get("users", 0),
                    archive_sha256=insp_cached.archive_sha256,
                    plan_policy_notice=policy_notice,
                ),
                unsafe_allow_html=True,
            )
        else:
            st.error(insp_cached.message)

    with st.form("admin_bcp_restore_form", clear_on_submit=True):
        rst_pass = st.text_input("復号パスフレーズ（復元実行用）", type="password")
        rst_pin = st.text_input("管理者 PIN 再認証（4〜6桁数字・必須）", type="password", max_chars=6)
        rst_confirm = st.checkbox(
            "現在のローカル DB を自動退避したうえで、このバックアップから復元することに同意します",
            value=False,
        )
        rst_sub = st.form_submit_button(
            "② バックアップから復元を実行する",
            disabled=clock_blocked,
            use_container_width=True,
        )

    if rst_sub:
        if not rst_confirm:
            st.error("復元実行の同意チェックを入れてください。")
        else:
            try:
                rst_res = restore_bcp_backup(
                    picked_bcp,
                    rst_pass,
                    admin_operator_id=current_user.operator_id,
                    admin_pin=rst_pin,
                    is_initial_setup=False,
                    operator_role=current_user.role,
                )
                if rst_res.ok:
                    _reset_runtime_after_bcp_restore(
                        notice=f"{rst_res.message} 復元後のデータで再度ログインしてください。"
                    )
                    _rerun_app()
                else:
                    st.error(rst_res.message)
            except (PermissionError, ClockAnomalyError, OSError, sqlite3.Error, ValueError) as exc:
                st.error(str(exc))


@st.dialog("⚙️ 設定", **_dialog_kwargs(_close_settings_dialog))
def show_settings_dialog(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    auth_store: AuthStore,
    clock_guard: ClockGuard,
    clock_status: ClockStatus,
    net_status: NetworkStatus,
    current_user: AuthUser,
    app_settings: AppSettings,
) -> None:
    if current_user.is_admin:
        focus_clock = bool(st.session_state.get("settings_focus_clock")) or (not clock_status.ok)
        focus_bcp = bool(st.session_state.get("settings_focus_bcp")) and (not focus_clock)
        if focus_clock:
            tab_clock, tab_dict, tab_users, tab_opt, tab_log, tab_bcp = st.tabs(
                ["時刻点検・校正", "地元辞書", "担当者管理", "詳細オプション", "監査ログ", "BCP バックアップ"]
            )
        elif focus_bcp:
            tab_bcp, tab_dict, tab_users, tab_opt, tab_log, tab_clock = st.tabs(
                ["BCP バックアップ", "地元辞書", "担当者管理", "詳細オプション", "監査ログ", "時刻点検・校正"]
            )
        else:
            tab_dict, tab_users, tab_opt, tab_log, tab_clock, tab_bcp = st.tabs(
                ["地元辞書", "担当者管理", "詳細オプション", "監査ログ", "時刻点検・校正", "BCP バックアップ"]
            )
        with tab_clock:
            _render_clock_settings_tab(clock_guard, clock_status, auth_store, current_user)
        with tab_dict:
            _render_dictionary_settings_tab(
                anonymizer,
                logger,
                current_user,
                auth_store=auth_store,
                clock_blocked=not clock_status.ok,
            )
        with tab_users:
            _render_user_management_tab(auth_store, logger, current_user)
        with tab_opt:
            _render_admin_options_tab(
                auth_store,
                logger,
                net_status,
                current_user,
                app_settings,
                clock_blocked=not clock_status.ok,
            )
        with tab_log:
            _render_audit_log_tab(logger, current_user)
        with tab_bcp:
            _render_bcp_backup_tab(
                logger,
                auth_store,
                current_user,
                clock_blocked=not clock_status.ok,
            )
    else:
        st.caption("一般担当者権限では「地元辞書」の編集のみ行えます。")
        _render_dictionary_settings_tab(
            anonymizer,
            logger,
            current_user,
            clock_blocked=not clock_status.ok,
        )


# ==============================================================================
# 認証・初期セットアップ・前担当者未保存ガード画面
# ==============================================================================
def render_initial_setup_screen(auth_store: AuthStore, logger: AuditLogger) -> None:
    with st.container(border=True):
        st.markdown(
            render_auth_hero(
                "初回セットアップ（管理者登録 / バックアップ復元）",
                "新規に管理者を登録するか、故障代替機・端末移行時は USB の暗号化バックアップから復元できます。",
            ),
            unsafe_allow_html=True,
        )
        tab_new, tab_restore = st.tabs(["新規に管理者を登録", "📦 バックアップから復元（代替機・移行）"])

        with tab_new:
            with st.form("initial_admin_setup_form"):
                admin_id = st.text_input("管理者 ID（半角英数字）", placeholder="例：admin01")
                admin_name = st.text_input("管理者氏名", placeholder="例：管理 太郎")
                c1, c2 = st.columns(2)
                with c1:
                    pin1 = st.text_input("初期 PIN（4〜6桁数字）", type="password", max_chars=6)
                with c2:
                    pin2 = st.text_input("初期 PIN（確認）", type="password", max_chars=6)
                submitted = st.form_submit_button(
                    "管理者を登録して開始する",
                    type="primary",
                    use_container_width=True,
                )

            if submitted:
                if pin1 != pin2:
                    st.error("確認用 PIN が一致しません。")
                else:
                    try:
                        admin = auth_store.create_initial_admin(admin_id, admin_name, pin1)
                        logger.log_event(
                            action="USER_ADD",
                            status="INFO",
                            note=f"target_id={admin.operator_id}; role=admin; initial_setup=1",
                            operator_id=admin.operator_id,
                            operator_name=admin.display_name,
                            operator_role=admin.role,
                        )
                        logger.log_event(
                            action="LOGIN_OK",
                            status="PASS",
                            note="initial_setup",
                            operator_id=admin.operator_id,
                            operator_name=admin.display_name,
                            operator_role=admin.role,
                        )
                        st.session_state["auth_user"] = admin
                        st.session_state["last_activity_ts"] = time.time()
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))

        with tab_restore:
            st.caption(
                "バックアップ用パスフレーズに加え、復元元バックアップ内に登録されている有効管理者の ID・PIN で本人確認を行います。"
            )
            usb_backups = discover_usb_bcp_backups()
            if not usb_backups:
                st.info(f"USB メモリ（{USB_BACKUP_EXPORT_DIRNAME} フォルダ等）を接続してください。")
                if st.button("USB を再検出", key="init_bcp_rescan_btn", use_container_width=True):
                    st.rerun()
                return

            picked_init_bcp = st.selectbox(
                "復元するバックアップ（.cgbackup）",
                options=usb_backups,
                format_func=lambda p: f"{p.parent.name}/{p.name}",
                key="init_bcp_select",
            )
            with st.form("init_bcp_inspect_form", clear_on_submit=True):
                insp_pass = st.text_input("バックアップ用パスフレーズ（事前検証）", type="password")
                if st.form_submit_button("① バックアップを検証する", use_container_width=True):
                    st.session_state["init_bcp_inspect"] = inspect_bcp_backup(picked_init_bcp, insp_pass)

            init_insp: BcpInspectResult | None = st.session_state.get("init_bcp_inspect")
            admin_options: list[tuple[str, str]] = []
            if init_insp is not None and init_insp.archive_path == picked_init_bcp:
                if init_insp.ok and init_insp.counts is not None:
                    admin_options = list(init_insp.active_admins)
                    policy_notice = ""
                    if init_insp.plan_policy_differs and init_insp.backup_plan_policy and init_insp.local_plan_policy:
                        policy_notice = (
                            f"バックアップ元（{init_insp.backup_plan_policy.get('plan', '')}）と"
                            f"この端末（{init_insp.local_plan_policy.plan}）の保持ポリシーが異なります（この端末の設定を維持します）。"
                        )
                    st.markdown(
                        render_bcp_inspect_card(
                            archive_name=init_insp.archive_path.name,
                            created_at=init_insp.created_at,
                            created_by=f"{init_insp.created_by_name} ({init_insp.created_by_id})",
                            audit_rows=init_insp.counts.get("audit_logs", 0),
                            dict_terms=init_insp.counts.get("dictionary_terms", 0),
                            users_count=init_insp.counts.get("users", 0),
                            archive_sha256=init_insp.archive_sha256,
                            plan_policy_notice=policy_notice,
                        ),
                        unsafe_allow_html=True,
                    )
                else:
                    st.error(init_insp.message)

            with st.form("init_bcp_restore_form", clear_on_submit=True):
                rst_pass = st.text_input("バックアップ用パスフレーズ", type="password")
                if admin_options:
                    rst_admin_id = st.selectbox(
                        "バックアップ内 管理者アカウント",
                        options=[aid for aid, _ in admin_options],
                        format_func=lambda aid: next(
                            f"{aname}（{aid}）" for a, aname in admin_options if a == aid
                        ),
                    )
                else:
                    rst_admin_id = st.text_input("バックアップ内 管理者 ID", placeholder="例：admin01")
                rst_admin_pin = st.text_input("バックアップ内 管理者 PIN（4〜6桁数字）", type="password", max_chars=6)
                init_rst_sub = st.form_submit_button(
                    "② バックアップから復元して開始する",
                    type="primary",
                    use_container_width=True,
                )

            if init_rst_sub:
                try:
                    res = restore_bcp_backup(
                        picked_init_bcp,
                        rst_pass,
                        admin_operator_id=rst_admin_id,
                        admin_pin=rst_admin_pin,
                        is_initial_setup=True,
                    )
                    if res.ok:
                        _reset_runtime_after_bcp_restore(
                            notice=f"{res.message} 復元された管理者アカウントでログインしてください。"
                        )
                        _rerun_app()
                    else:
                        st.error(res.message)
                except (PermissionError, ClockAnomalyError, OSError, sqlite3.Error, ValueError) as exc:
                    st.error(str(exc))


def render_login_screen(auth_store: AuthStore, logger: AuditLogger) -> None:
    notice = st.session_state.pop("auth_notice", None)
    if notice:
        st.info(notice)

    active_users = auth_store.list_active_users()
    lock_rem = auth_store.get_terminal_lock_remaining()

    with st.container(border=True):
        st.markdown(
            render_auth_hero(
                "担当者ログイン",
                "担当者を選択し、個人 PIN（4〜6桁の数字）を入力してください。",
            ),
            unsafe_allow_html=True,
        )
        if lock_rem > 0:
            st.error(f"認証に連続して失敗したため、一時的にロックされています（残り約 {lock_rem} 秒）。")

        with st.form("operator_login_form", clear_on_submit=True):
            user_map = {u.operator_id: u for u in active_users}
            selected_id = st.selectbox(
                "担当者",
                options=[u.operator_id for u in active_users],
                format_func=lambda oid: f"{user_map[oid].display_name}（{oid}）",
            )
            pin_input = st.text_input("個人 PIN（4〜6桁数字）", type="password", max_chars=6)
            submitted = st.form_submit_button("ログイン", type="primary", use_container_width=True)

        if submitted:
            res = auth_store.authenticate(selected_id, pin_input)
            if res.ok and res.user is not None:
                logger.log_event(
                    action="LOGIN_OK",
                    status="PASS",
                    note="",
                    **_operator_kwargs(res.user),
                )
                st.session_state["auth_user"] = res.user
                st.session_state["last_activity_ts"] = time.time()
                st.rerun()
            else:
                target_user = auth_store.get_user(selected_id)
                fail_status = "BLOCKED" if res.locked_remaining_seconds > 0 else "WARN"
                note_parts = [f"target_id={selected_id}"]
                if res.locked_remaining_seconds > 0:
                    note_parts.append(f"locked_sec={res.locked_remaining_seconds}")
                logger.log_event(
                    action="LOGIN_FAIL",
                    status=fail_status,
                    note="; ".join(note_parts),
                    operator_id=selected_id,
                    operator_name=target_user.display_name if target_user else selected_id,
                    operator_role=target_user.role if target_user else "unknown",
                )
                st.error(res.error)


def render_other_pending_guard_screen(
    prev_owner_id: str,
    prev_owner_name: str,
    pending_items: list[dict[str, Any]],
    logger: AuditLogger,
    current_user: AuthUser,
) -> None:
    with st.container(border=True):
        st.markdown(
            render_pending_owner_guard_card(
                prev_owner_name=prev_owner_name,
                prev_owner_id=prev_owner_id,
                pending_count=len(pending_items),
                filenames=[str(it.get("filename", "")) for it in pending_items],
            ),
            unsafe_allow_html=True,
        )
        c1, c2 = st.columns(2)
        with c1:
            if st.button(
                "キャンセルしてロックへ戻る",
                type="primary",
                use_container_width=True,
                key="guard_cancel_lock_btn",
            ):
                _logout_and_lock(
                    logger,
                    action="LOGOUT",
                    note=f"cancel_other_pending_guard; prev_owner={prev_owner_id}",
                    notice="前担当者の未保存作業を保持したままロック画面へ戻りました。",
                )
        with c2:
            if st.button(
                "前担当者の未保存作業を破棄して新規開始",
                use_container_width=True,
                key="guard_discard_start_btn",
            ):
                try:
                    discard_pending_items(
                        logger=logger,
                        reason=f"other_operator_discard:{prev_owner_id}",
                        **_operator_kwargs(current_user),
                    )
                except ClockAnomalyError as exc:
                    st.error(str(exc))
                    st.rerun()
                    return
                st.session_state["show_add_uploader"] = False
                st.rerun()


# ==============================================================================
# メイン画面（状態に応じて 1 ブロックのみ表示）
# ==============================================================================
def render_initial_screen(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
) -> None:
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
            _process_uploaded_files(uploaded, anonymizer, logger, current_user, app_settings)


def render_list_screen(
    pending_items: list[dict[str, Any]],
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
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
                        delete_usb_source=bool(app_settings.delete_usb_source),
                        **_operator_kwargs(current_user),
                    )
                    usb_label = target_usb.name or "USB"
                    st.session_state["completed_info"] = {
                        "count": summary.exported_count,
                        "dest_label": f"USB（{usb_label}）/ {USB_OUTPUT_DIRNAME}",
                        "deleted_src": summary.deleted_source_count,
                    }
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
                try:
                    files = finalize_and_collect_downloads(
                        logger,
                        local_dict_source=anonymizer.dictionary,
                        **_operator_kwargs(current_user),
                    )
                except ClockAnomalyError as exc:
                    st.error(str(exc))
                    st.rerun()
                    return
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
                try:
                    discard_pending_items(
                        logger=logger,
                        reason="operator_discard_all",
                        **_operator_kwargs(current_user),
                    )
                except ClockAnomalyError as exc:
                    st.error(str(exc))
                    st.rerun()
                    return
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
                _process_uploaded_files(more_files, anonymizer, logger, current_user, app_settings)


def render_complete_screen(info: dict[str, Any], logger: AuditLogger) -> None:
    with st.container(border=True):
        st.markdown(
            render_complete_card(
                exported_count=int(info["count"]),
                dest_label=str(info["dest_label"]),
                deleted_src=int(info.get("deleted_src", 0)),
            ),
            unsafe_allow_html=True,
        )
        if st.button(
            "🔒 終了してロック（次の人へ）",
            type="primary",
            use_container_width=True,
            key="complete_logout_btn",
        ):
            _logout_and_lock(
                logger,
                action="LOGOUT",
                note="complete_screen_lock",
                notice="作業を終了してロックしました。",
            )
        st.write("")
        if st.button("続けて別のファイルを処理する", use_container_width=True, key="next_work_btn"):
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
        c1, c2 = st.columns(2)
        with c1:
            if st.button(
                "🔒 終了してロック（次の人へ）",
                type="primary",
                use_container_width=True,
                key="dl_logout_btn",
            ):
                _logout_and_lock(
                    logger,
                    action="LOGOUT",
                    note="download_screen_lock",
                    notice="作業を終了してロックしました。",
                )
        with c2:
            if st.button("続けて別のファイルを処理する", use_container_width=True, key="next_after_dl_btn"):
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
    _run_daily_audit_maintenance(datetime.now(JST).date().isoformat())
    logger = get_logger()
    auth_store = get_auth_store()
    clock_guard = get_clock_guard()
    app_settings = auth_store.get_settings()
    net_status = check_network_status()

    # 1. ログイン済みセッションの有効性・無操作タイムアウトをサーバー側で厳格検証
    current_user: AuthUser | None = st.session_state.get("auth_user")
    if current_user is not None:
        fresh_user = auth_store.get_user(current_user.operator_id)
        if fresh_user is None or not fresh_user.is_active:
            _logout_and_lock(
                logger,
                action="LOGOUT",
                note="account_disabled",
                notice="アカウントが無効化されたためロックしました。",
            )
            return
        current_user = fresh_user
        st.session_state["auth_user"] = current_user

        last_ts = st.session_state.get("last_activity_ts")
        if last_ts is not None and is_session_idle_expired(
            float(last_ts),
            app_settings.idle_timeout_minutes,
        ):
            _logout_and_lock(
                logger,
                action="AUTO_LOCK",
                note=f"timeout_min={app_settings.idle_timeout_minutes}; trigger=request",
                notice=f"一定時間（{app_settings.idle_timeout_minutes}分）操作がなかったため、自動的にロックしました。",
            )
            return
        st.session_state["last_activity_ts"] = time.time()

    # 2. 極薄トップバー（未ログイン時は設定・ロックボタンを出さない）
    if current_user is not None:
        top_l, top_lock, top_cfg = st.columns([8.2, 1.3, 1.0], vertical_alignment="center")
        with top_l:
            st.markdown(
                render_minimal_brand(
                    is_isolated=net_status.is_isolated,
                    operator_name=current_user.display_name,
                    operator_role=current_user.role,
                ),
                unsafe_allow_html=True,
            )
        with top_lock:
            if st.button("🔒 ロック", key="header_lock_btn", use_container_width=True):
                _logout_and_lock(
                    logger,
                    action="LOGOUT",
                    note="header_lock_button",
                    notice="ロックしました。",
                )
        with top_cfg:
            if st.button("⚙️", key="open_settings_btn", help="設定", use_container_width=True):
                st.session_state["active_detail_id"] = None
                st.session_state["settings_focus_clock"] = False
                st.session_state["settings_focus_bcp"] = False
                st.session_state["show_settings"] = True
                st.rerun()
    else:
        st.markdown(render_minimal_brand(is_isolated=net_status.is_isolated), unsafe_allow_html=True)

    st.markdown('<hr class="cg-min-divider">', unsafe_allow_html=True)

    # 外部通信が有効な場合は赤文字で明確に警告を表示
    if not net_status.is_isolated:
        st.markdown(render_network_warning_banner(net_status.reasons), unsafe_allow_html=True)

    # オフライン時刻異常の自動検知（起動時・毎リクエスト時／異常時は CLOCK_ANOMALY を重複抑止記録）
    clock_status = clock_guard.evaluate(
        record_anomaly=True,
        **(_operator_kwargs(current_user) if current_user is not None else {}),
    )
    if not clock_status.ok:
        st.markdown(
            render_clock_anomaly_banner(
                anomaly_kind=clock_status.anomaly_kind,
                message=clock_status.message,
                now_iso=clock_status.now_iso,
                reference_iso=clock_status.reference_iso,
                is_admin=bool(current_user is not None and current_user.is_admin),
                can_resolve_by_time_check=clock_status.can_resolve_by_time_check,
            ),
            unsafe_allow_html=True,
        )

    # 3. 初回セットアップ / 入口認証ゲート（時刻異常時も管理者ログイン・校正のため許可）
    if not auth_store.has_any_active_admin():
        render_initial_setup_screen(auth_store, logger)
        return

    if current_user is None:
        render_login_screen(auth_store, logger)
        return

    # ログイン中のみバックグラウンド無操作タイムアウト監視を有効化
    _idle_lock_watcher(app_settings.idle_timeout_minutes)

    # 3.5 時刻異常検知中は匿名化・承認・保存処理を一時ブロック（管理者は時刻点検・校正へ誘導）
    if not clock_status.ok:
        with st.container(border=True):
            st.markdown("### 🕒 時刻確認が完了するまで業務処理を一時停止しています")
            st.write(
                "誤った日付で監査ログが記録されるのを防ぐため、ファイル投入・匿名化・保存処理を一時ブロックしています。"
            )
            if current_user.is_admin:
                if st.button(
                    "🕒 時刻点検・校正を開く",
                    type="primary",
                    use_container_width=True,
                    key="clock_block_open_settings_btn",
                ):
                    st.session_state["active_detail_id"] = None
                    st.session_state["settings_focus_clock"] = True
                    st.session_state["show_settings"] = True
                    st.rerun()
            else:
                st.info("管理者に連絡し、管理者アカウントでログインのうえ時刻を確認・校正してもらってください。")

        if st.session_state.get("show_settings"):
            show_settings_dialog(
                anonymizer,
                logger,
                auth_store,
                clock_guard,
                clock_status,
                net_status,
                current_user,
                app_settings,
            )
        return

    # 3.6 30 日定期点検リマインド（管理者ログイン時のみ控えめに表示）
    if current_user.is_admin and clock_status.reminder_due:
        rem_l, rem_r = st.columns([6.2, 2.0], vertical_alignment="center")
        with rem_l:
            st.markdown(
                render_clock_reminder_banner(
                    days_since=clock_status.days_since_last_check,
                    last_check_iso=clock_status.last_check_or_adjust_iso,
                ),
                unsafe_allow_html=True,
            )
        with rem_r:
            if st.button("🕒 時刻点検を開く", key="clock_reminder_open_btn", use_container_width=True):
                st.session_state["active_detail_id"] = None
                st.session_state["settings_focus_clock"] = True
                st.session_state["show_settings"] = True
                st.rerun()

    # 4. 前担当者の未保存作業チェック（別担当者ログイン時は必ず破棄確認ガード）
    pending_items = list_pending_reviews()
    other_owner = find_other_pending_owner(current_user.operator_id) if pending_items else None
    if other_owner is not None:
        prev_id, prev_name = other_owner
        render_other_pending_guard_screen(prev_id, prev_name, pending_items, logger, current_user)
        return

    # 5. 万一ローカル 01_RawData に未処理ファイルが残っていた場合は認証済み担当者の作業として引き継ぐ
    leftover_raw = list_raw_files()
    if leftover_raw:
        threshold = float(app_settings.score_threshold)
        for rf in leftover_raw:
            try:
                process_raw_file(
                    rf,
                    anonymizer,
                    logger,
                    score_threshold=threshold,
                    **_operator_kwargs(current_user),
                )
            except ClockAnomalyError as exc:
                st.error(str(exc))
                st.rerun()
                return
        pending_items = list_pending_reviews()

    # 取り込み時の読み取り失敗があれば簡潔に1行表示
    if "ingest_errors" in st.session_state:
        errs = st.session_state.pop("ingest_errors")
        joined = " / ".join(html.escape(e) for e in errs)
        st.markdown(f'<div class="cg-error-strip">⚠️ 読み込みできなかったファイル：{joined}</div>', unsafe_allow_html=True)

    completed_info = st.session_state.get("completed_info")
    pending_download = st.session_state.get("pending_download")

    if pending_items:
        render_list_screen(pending_items, anonymizer, logger, current_user, app_settings)
    elif completed_info:
        render_complete_screen(completed_info, logger)
    elif pending_download:
        render_download_ready_screen(pending_download, logger)
    else:
        render_initial_screen(anonymizer, logger, current_user, app_settings)

    # アクティブなモーダルを描画（Streamlit の再実行でも閉じずに編集・操作を継続可能）
    active_detail_id = st.session_state.get("active_detail_id")
    if active_detail_id:
        show_detail_dialog(active_detail_id, anonymizer, logger, current_user)
    elif st.session_state.get("show_settings"):
        show_settings_dialog(
            anonymizer,
            logger,
            auth_store,
            clock_guard,
            clock_status,
            net_status,
            current_user,
            app_settings,
        )


if __name__ == "__main__":
    main()
