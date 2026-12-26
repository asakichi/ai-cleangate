"""設定モーダル：地元辞書タブ（閲覧・追加・無効化・再有効化・管理者エクスポート／安全マージ取込）."""

from __future__ import annotations

import html
import sqlite3

import pandas as pd
import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger, ClockAnomalyError
from src.auth import AuthStore, AuthUser, has_permission
from src.config import MIN_PASSPHRASE_LENGTH, USB_DICT_EXPORT_DIRNAME
from src.dict_transfer import (
    discover_usb_custom_dictionaries,
    discover_usb_dictionary_packs,
    export_dictionary_to_usb,
    import_custom_dictionary_file,
    import_signed_dictionary_pack,
)
from src.pipeline import (
    add_dictionary_term_with_audit,
    disable_dictionary_term_with_audit,
    enable_dictionary_term_with_audit,
)
from src.ui.helpers import (
    DICT_TAB_COLUMNS,
    operator_kwargs,
    render_chips,
    sanitize_uploaded_filename,
    select_target_usb,
    stage_uploaded_payloads,
)
from src.ui_components import render_sensitive_export_warning


def _render_dict_export_section(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    auth_store: AuthStore,
    current_user: AuthUser,
    *,
    clock_blocked: bool,
) -> None:
    """管理者専用：棚卸し・拠点展開用エクスポート（USB:/辞書_出力/）."""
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
        target_usb = select_target_usb(
            USB_DICT_EXPORT_DIRNAME,
            key="dict_exp_usb_select",
            empty_caption="書き込み可能な USB メモリを接続してください。",
        )

        with st.form("admin_dict_export_form", clear_on_submit=True):
            exp_pass1 = ""
            exp_pass2 = ""
            if exp_encrypt:
                exp_pass1 = st.text_input(
                    f"暗号化パスフレーズ（{MIN_PASSPHRASE_LENGTH}文字以上）",
                    type="password",
                    autocomplete="off",
                )
                exp_pass2 = st.text_input("暗号化パスフレーズ（確認）", type="password", autocomplete="off")
            consent_ok = st.checkbox(
                "組織承認済みの暗号化 USB を使用し、機密情報の取り扱いに同意します",
                value=False,
            )
            reauth_pin = st.text_input(
                "管理者 PIN 再認証（4〜6桁数字・必須）",
                type="password",
                max_chars=6,
                autocomplete="off",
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
                        **operator_kwargs(current_user),
                    )
                    if exp_res.ok:
                        st.session_state["dict_flash_success"] = exp_res.message
                        st.rerun()
                    else:
                        st.error(exp_res.message)
                except (PermissionError, ClockAnomalyError, OSError) as exc:
                    st.error(str(exc))


def _render_dict_pack_import_section(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    auth_store: AuthStore,
    current_user: AuthUser,
    *,
    clock_blocked: bool,
) -> None:
    """管理者専用：更新辞書 USB（月額／オプション）ワンクリック安全マージ."""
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
                        **operator_kwargs(current_user),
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
            safe_pack_name = sanitize_uploaded_filename(up_pack.name, "update_pack.json")
            with stage_uploaded_payloads(
                [
                    (safe_pack_name, up_pack.getvalue()),
                    (f"{safe_pack_name}.sha256", up_sha.getvalue()),
                ],
                prefix="cleangate_pack_up_",
            ) as staged_paths:
                try:
                    imp_res = import_signed_dictionary_pack(
                        anonymizer.dictionary,
                        staged_paths[0],
                        logger,
                        auth_store=auth_store,
                        **operator_kwargs(current_user),
                    )
                    if imp_res.ok:
                        st.session_state["dict_flash_success"] = imp_res.message
                        st.rerun()
                    else:
                        st.error(imp_res.message)
                except (PermissionError, ClockAnomalyError) as exc:
                    st.error(str(exc))


def _render_dict_custom_import_section(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    auth_store: AuthStore,
    current_user: AuthUser,
    *,
    clock_blocked: bool,
) -> None:
    """管理者専用：他拠点辞書（JSON / CSV / .cgdict）マージ取込 ＆ パック履歴."""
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
                    autocomplete="off",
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
                        **operator_kwargs(current_user),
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
            safe_name = sanitize_uploaded_filename(up_custom.name, "custom_dict.json")
            with stage_uploaded_payloads(
                [(safe_name, up_custom.getvalue())],
                prefix="cleangate_custom_up_",
            ) as staged_paths:
                try:
                    res = import_custom_dictionary_file(
                        anonymizer.dictionary,
                        staged_paths[0],
                        logger,
                        auth_store=auth_store,
                        **operator_kwargs(current_user),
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


def render_dictionary_settings_tab(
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

    dict_col, _ = st.columns(DICT_TAB_COLUMNS)
    with dict_col:
        categories = anonymizer.dictionary.categories
        for cat, terms in categories.items():
            st.markdown(f"**{html.escape(cat)}**（{len(terms)}件）")
            render_chips(terms, icon="🏷️")

        st.divider()
        with st.form("add_dict_term_modal", clear_on_submit=True):
            st.markdown("**語句を追加**")
            cat_options = list(categories.keys()) or ["LOCAL_FACILITY", "LOCAL_ORG", "LOCAL_AREA"]
            new_cat = st.selectbox("カテゴリ", options=cat_options, key="dict_add_cat")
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
                        **operator_kwargs(current_user),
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
                        **operator_kwargs(current_user),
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
                            **operator_kwargs(current_user),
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
            _render_dict_export_section(anonymizer, logger, auth_store, current_user, clock_blocked=clock_blocked)
            _render_dict_pack_import_section(anonymizer, logger, auth_store, current_user, clock_blocked=clock_blocked)
            _render_dict_custom_import_section(anonymizer, logger, auth_store, current_user, clock_blocked=clock_blocked)
