"""設定モーダル：地元辞書タブ（閲覧・追加・無効化・再有効化・管理者エクスポート／安全マージ取込）."""

from __future__ import annotations

import html
import sqlite3

import pandas as pd
import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger, ClockAnomalyError
from src.auth import AuthStore, AuthUser, has_permission
from src.config import (
    DEFAULT_PATHS,
    MIN_PASSPHRASE_LENGTH,
    USB_DICT_EXPORT_DIRNAME,
    load_custom_dict_categories_feature,
)
from src.dictionary import RECHECK_EXCLUSION_MAX_LEN
from src.dict_transfer import (
    discover_usb_custom_dictionaries,
    discover_usb_dictionary_packs,
    export_dictionary_to_usb,
    import_custom_dictionary_file,
    import_signed_dictionary_pack,
)
from src.pipeline import (
    add_dictionary_category_with_audit,
    add_dictionary_term_with_audit,
    add_recheck_exclusion_with_audit,
    disable_dictionary_category_with_audit,
    disable_dictionary_term_with_audit,
    disable_recheck_exclusion_with_audit,
    enable_dictionary_category_with_audit,
    enable_dictionary_term_with_audit,
    enable_recheck_exclusion_with_audit,
)
from src.ui.helpers import (
    build_dict_category_options,
    dataframe_stretch_kwargs,
    format_dict_category_label,
    normalize_pin_input,
    operator_kwargs,
    render_chips,
    select_target_usb,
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
            format_func=lambda s: "この端末で追加した語句のみ" if s == "user_custom" else "有効なすべての語句（初期登録＋追加分）",
            key="dict_exp_scope",
        )
        exp_encrypt = st.toggle(
            "パスワードで暗号化して書き出す（.cgdict 形式）",
            value=False,
            key="dict_exp_encrypt_toggle",
        )
        target_usb = select_target_usb(
            USB_DICT_EXPORT_DIRNAME,
            key="dict_exp_usb_select",
            empty_caption="書き込み可能な USB メモリを接続してください。",
        )

        exp_nonce = int(st.session_state.get("dict_exp_form_nonce", 0))
        with st.form(f"admin_dict_export_form_{exp_nonce}", clear_on_submit=False):
            exp_pass1 = ""
            exp_pass2 = ""
            if exp_encrypt:
                ep1, ep2 = st.columns(2)
                with ep1:
                    exp_pass1 = st.text_input(
                        f"暗号化パスワード（{MIN_PASSPHRASE_LENGTH}文字以上・必須）",
                        type="password",
                        autocomplete="off",
                    )
                with ep2:
                    exp_pass2 = st.text_input("暗号化パスワード（確認・必須）", type="password", autocomplete="off")
            consent_ok = st.checkbox(
                "組織承認済みの暗号化 USB を使用し、機密情報の取り扱いに同意します",
                value=False,
            )
            reauth_pin = st.text_input(
                "管理者 PIN 再確認（4〜6桁数字・必須）",
                type="password",
                max_chars=6,
                autocomplete="off",
            )
            exp_submitted = st.form_submit_button(
                f"USB（{USB_DICT_EXPORT_DIRNAME}）へ書き出す",
                type="primary",
                disabled=clock_blocked or (target_usb is None),
            )

        if exp_submitted and target_usb is not None:
            if exp_encrypt and exp_pass1 != exp_pass2:
                st.error("確認用の暗号化パスワードが一致しません。")
            else:
                try:
                    exp_res = export_dictionary_to_usb(
                        anonymizer.dictionary,
                        target_usb,
                        logger,
                        auth_store,
                        scope=exp_scope,
                        consent_confirmed=consent_ok,
                        admin_pin=normalize_pin_input(reauth_pin),
                        encrypt=exp_encrypt,
                        passphrase=exp_pass1,
                        **operator_kwargs(current_user),
                    )
                    if exp_res.ok:
                        st.session_state["dict_exp_form_nonce"] = exp_nonce + 1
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
        st.caption("※この端末で追加登録した語句や除外設定は、一切上書き・復活させません。")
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
        if st.button("🔄 USB を再読み込み", key="dict_pack_usb_reload_btn"):
            st.rerun()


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
            custom_usb_nonce = int(st.session_state.get("dict_custom_usb_form_nonce", 0))
            with st.form(f"admin_dict_custom_usb_form_{custom_usb_nonce}", clear_on_submit=False):
                picked_custom = st.selectbox(
                    "USB 内の辞書ファイル",
                    options=usb_dict_files,
                    format_func=lambda p: f"{p.parent.name}/{p.name}",
                )
                custom_pass = st.text_input(
                    "暗号化ファイル（.cgdict）の復号パスワード（.json / .csv は空欄で可）",
                    type="password",
                    autocomplete="off",
                )
                custom_usb_sub = st.form_submit_button(
                    "選択した USB 辞書を非破壊マージ取込",
                    disabled=clock_blocked,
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
                        st.session_state["dict_custom_usb_form_nonce"] = custom_usb_nonce + 1
                        st.session_state["dict_flash_success"] = res.message
                        st.rerun()
                    else:
                        st.error(res.message)
                except (PermissionError, ClockAnomalyError, OSError, sqlite3.Error, ValueError) as exc:
                    st.error(str(exc))
        else:
            st.caption("USB 内に辞書ファイル（.json / .csv / .cgdict）は検出されませんでした。")
        if st.button("🔄 USB を再読み込み", key="dict_custom_usb_reload_btn"):
            st.rerun()

        packs = anonymizer.dictionary.list_packs()
        if packs:
            st.markdown("**取込済み辞書パック履歴**")
            p_df = pd.DataFrame(packs)
            p_cols = [
                c
                for c in ("imported_at", "pack_name", "pack_type", "version", "added_count", "skipped_count", "imported_by")
                if c in p_df.columns
            ]
            st.dataframe(p_df[p_cols], hide_index=True, **dataframe_stretch_kwargs())


def _render_custom_categories_section(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    auth_store: AuthStore,
    current_user: AuthUser,
    *,
    max_categories: int,
    clock_blocked: bool,
) -> None:
    """管理者専用（隠し機能フラグ有効時のみ表示）：辞書の種類（カテゴリ）の追加・無効化・再有効化."""
    all_custom = anonymizer.dictionary.list_custom_categories(include_inactive=True)
    active_custom = [c for c in all_custom if c.is_active]
    inactive_custom = [c for c in all_custom if not c.is_active]

    with st.expander(f"⚙️ 辞書の種類（カテゴリ）を追加・管理（追加済 {len(active_custom)} / {max_categories} 種類）"):
        st.caption(
            "標準 8 種類に加えて、この端末専用の辞書の種類を追加できます。"
            "匿名化タグ名を空欄にすると自動で番号（CUSTOM_01 等）が割り当てられます。"
        )
        cat_nonce = int(st.session_state.get("dict_cat_add_nonce", 0))
        with st.form(f"admin_dict_cat_add_form_{cat_nonce}", clear_on_submit=False):
            cc1, cc2, cc3 = st.columns([1.8, 1.3, 1.0])
            with cc1:
                cat_label_in = st.text_input(
                    "種類の名前（必須・日本語可）",
                    placeholder="例：病名・疾患名 / 物件名",
                    max_chars=30,
                    key=f"dict_cat_label_{cat_nonce}",
                )
            with cc2:
                cat_key_in = st.text_input(
                    "匿名化タグ名（任意・英大文字）",
                    placeholder="空欄で自動採番（例：LOCAL_DISEASE）",
                    max_chars=24,
                    key=f"dict_cat_key_{cat_nonce}",
                )
            with cc3:
                cat_short_in = st.text_input(
                    "短縮ラベル（任意）",
                    placeholder="例：病名",
                    max_chars=6,
                    key=f"dict_cat_short_{cat_nonce}",
                )
            add_cat_sub = st.form_submit_button(
                "種類を追加",
                type="primary",
                disabled=clock_blocked or (len(active_custom) >= max_categories),
            )

        if add_cat_sub:
            try:
                created = add_dictionary_category_with_audit(
                    anonymizer.dictionary,
                    cat_label_in,
                    logger,
                    category_key=cat_key_in,
                    short_label=cat_short_in,
                    auth_store=auth_store,
                    **operator_kwargs(current_user),
                )
                st.session_state["dict_cat_add_nonce"] = cat_nonce + 1
                st.session_state["dict_flash_success"] = (
                    f"種類を追加しました：{created.display_label}（タグ：[{created.category_key}_001]）"
                )
                st.rerun()
            except (ValueError, PermissionError, ClockAnomalyError, RuntimeError) as exc:
                st.error(str(exc))

        if active_custom:
            st.markdown("**追加済みの種類（有効）**")
            render_chips(
                [f"{c.display_label}（{c.category_key}）" for c in active_custom],
                icon="🗂️",
            )
            dis_cat = st.selectbox(
                "無効化する種類（新規追加の選択肢から外します／登録済み語句は保護されます）",
                options=[c.category_key for c in active_custom],
                format_func=lambda k: f"{anonymizer.dictionary.custom_categories[k].display_label}（{k}）",
                key="dict_cat_disable_select",
            )
            if st.button(
                "選択した種類を無効化する",
                key="dict_cat_disable_btn",
                disabled=clock_blocked,
            ):
                try:
                    changed = disable_dictionary_category_with_audit(
                        anonymizer.dictionary,
                        dis_cat,
                        logger,
                        auth_store=auth_store,
                        **operator_kwargs(current_user),
                    )
                    if changed:
                        st.session_state["dict_flash_success"] = f"種類「{dis_cat}」を無効化しました。"
                        st.rerun()
                except (ValueError, PermissionError, ClockAnomalyError, RuntimeError) as exc:
                    st.error(str(exc))

        if inactive_custom:
            st.markdown("**無効化済みの種類（元に戻せます）**")
            en_cat = st.selectbox(
                "元に戻す種類",
                options=[c.category_key for c in inactive_custom],
                format_func=lambda k: f"{anonymizer.dictionary.custom_categories[k].display_label}（{k}）",
                key="dict_cat_enable_select",
            )
            if st.button(
                "選択した種類を元に戻す（再有効化）",
                key="dict_cat_enable_btn",
                disabled=clock_blocked or (len(active_custom) >= max_categories),
            ):
                try:
                    changed = enable_dictionary_category_with_audit(
                        anonymizer.dictionary,
                        en_cat,
                        logger,
                        auth_store=auth_store,
                        **operator_kwargs(current_user),
                    )
                    if changed:
                        st.session_state["dict_flash_success"] = f"種類「{en_cat}」を元に戻しました。"
                        st.rerun()
                except (ValueError, PermissionError, ClockAnomalyError, RuntimeError) as exc:
                    st.error(str(exc))


def _render_recheck_exclusions_section(
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    auth_store: AuthStore,
    current_user: AuthUser,
    *,
    clock_blocked: bool,
) -> None:
    """管理者専用：敬称チェック誤検出の除外リスト（「要確認」を出さない語句）."""
    all_rows = anonymizer.dictionary.list_recheck_exclusions(include_inactive=True)
    active_terms = [str(r["term"]) for r in all_rows if int(r.get("is_active", 1)) == 1]
    inactive_terms = [str(r["term"]) for r in all_rows if int(r.get("is_active", 1)) == 0]

    st.divider()
    st.markdown("**管理者専用：誤検出の除外リスト（「要確認」を出さない語句）**")
    with st.expander(
        f"🛡️ 敬称チェックの誤検出を除外する（登録済 {len(active_terms)} 件）",
        expanded=False,
    ):
        st.caption(
            "「同様」「仕様」「模様」など、個人情報ではないのに敬称チェック（〜様・〜さん等）で"
            "「要確認」の赤枠が出てしまう語句を登録します。"
            "自動匿名化そのものは解除されず、確認画面の赤枠に表示された語句と完全一致する場合のみ警告を抑止します。"
        )

        excl_nonce = int(st.session_state.get("recheck_excl_add_nonce", 0))
        with st.form(f"admin_recheck_excl_add_form_{excl_nonce}", clear_on_submit=False):
            excl_term_in = st.text_input(
                "赤枠を出さない語句（必須・例：同様 / 仕様 / 模様）",
                placeholder="確認画面の赤枠に表示された語句をそのまま入力（2〜30文字）",
                max_chars=RECHECK_EXCLUSION_MAX_LEN,
                key=f"recheck_excl_add_term_{excl_nonce}",
            )
            add_excl_sub = st.form_submit_button(
                "除外リストに追加",
                disabled=clock_blocked,
            )

        if add_excl_sub:
            try:
                added = add_recheck_exclusion_with_audit(
                    anonymizer.dictionary,
                    excl_term_in,
                    logger,
                    auth_store=auth_store,
                    paths=DEFAULT_PATHS,
                    **operator_kwargs(current_user),
                )
            except (ValueError, PermissionError, ClockAnomalyError, RuntimeError) as exc:
                st.error(str(exc))
            else:
                if added:
                    st.session_state["recheck_excl_add_nonce"] = excl_nonce + 1
                    st.session_state["dict_flash_success"] = (
                        f"誤検出の除外リストに追加しました：{excl_term_in.strip()}"
                    )
                    st.rerun()
                else:
                    st.warning("すでに誤検出の除外リストへ登録されています。")

        if active_terms:
            st.markdown(f"**登録済みの除外語句（{len(active_terms)}件）**")
            render_chips(active_terms, icon="🛡️")
            dis_term = st.selectbox(
                "除外を解除する語句（再び「要確認」の対象に戻します）",
                options=active_terms,
                key="recheck_excl_disable_select",
            )
            if st.button(
                "選択した語句の除外を解除する",
                key="recheck_excl_disable_btn",
                disabled=clock_blocked,
            ):
                try:
                    changed = disable_recheck_exclusion_with_audit(
                        anonymizer.dictionary,
                        dis_term,
                        logger,
                        auth_store=auth_store,
                        paths=DEFAULT_PATHS,
                        **operator_kwargs(current_user),
                    )
                except (ValueError, PermissionError, ClockAnomalyError, RuntimeError) as exc:
                    st.error(str(exc))
                else:
                    if changed:
                        st.session_state["dict_flash_success"] = (
                            f"「{dis_term}」の誤検出除外を解除しました（下の欄からいつでも元に戻せます）。"
                        )
                        st.rerun()
                    else:
                        st.warning("対象の語句はすでに解除されています。")
        else:
            st.caption("現在、誤検出の除外リストに語句は登録されていません。")

        if inactive_terms:
            st.markdown(f"**解除済みの除外語句（元に戻せます・{len(inactive_terms)}件）**")
            en_term = st.selectbox(
                "再び除外リストへ戻す語句",
                options=inactive_terms,
                key="recheck_excl_enable_select",
            )
            if st.button(
                "選択した語句を元に戻す（再有効化）",
                key="recheck_excl_enable_btn",
                disabled=clock_blocked,
            ):
                try:
                    changed = enable_recheck_exclusion_with_audit(
                        anonymizer.dictionary,
                        en_term,
                        logger,
                        auth_store=auth_store,
                        paths=DEFAULT_PATHS,
                        **operator_kwargs(current_user),
                    )
                except (ValueError, PermissionError, ClockAnomalyError, RuntimeError) as exc:
                    st.error(str(exc))
                else:
                    if changed:
                        st.session_state["dict_flash_success"] = (
                            f"誤検出の除外リストへ戻しました：{en_term}"
                        )
                        st.rerun()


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

    categories = anonymizer.dictionary.categories
    custom_cats = anonymizer.dictionary.custom_categories
    active_custom_keys = [c.category_key for c in custom_cats.values() if c.is_active]
    inactive_custom_keys = {c.category_key for c in custom_cats.values() if not c.is_active}
    add_cat_options = build_dict_category_options(
        list(categories.keys()),
        active_custom_categories=active_custom_keys,
        inactive_custom_categories=inactive_custom_keys,
    )
    display_cat_options = build_dict_category_options(
        list(categories.keys()),
        active_custom_categories=active_custom_keys,
    )
    cat_label_fn = lambda c: format_dict_category_label(c, custom_cats)
    st.caption("ここへ登録した施設名・団体名・地域名・人名・商品名などの固有名詞は、自動的に隠されるようになります。")

    add_nonce = int(st.session_state.get("dict_add_form_nonce", 0))
    with st.form(f"add_dict_term_modal_{add_nonce}", clear_on_submit=False):
        st.markdown("**語句を追加する**")
        c1, c2 = st.columns([1.2, 1.8])
        with c1:
            new_cat = st.selectbox(
                "種類（必須）",
                options=add_cat_options,
                format_func=cat_label_fn,
                key=f"dict_add_cat_{add_nonce}",
            )
        with c2:
            new_term = st.text_input(
                "隠したい固有名詞（必須）",
                placeholder="例：〇〇小学校 / 山田太郎 / 製品A / △△推進課",
                key=f"dict_add_term_{add_nonce}",
            )
        if st.form_submit_button(
            "辞書に追加",
            type="primary",
            disabled=clock_blocked,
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
                st.session_state["dict_add_form_nonce"] = add_nonce + 1
                st.session_state["dict_flash_success"] = f"追加しました：{new_term.strip()}"
                st.rerun()
            else:
                st.warning("空欄、またはすでに登録されている語句です。")

    st.divider()
    total_terms = sum(len(terms) for terms in categories.values())
    st.markdown(f"**登録済みの語句一覧（全 {total_terms} 件）**")
    if st.session_state.pop("_pending_clear_dict_search", False):
        st.session_state["dict_search_kw"] = ""
    search_kw = st.text_input(
        "登録済み語句を検索",
        placeholder="例：市役所 / 駅（空欄ですべて表示）",
        key="dict_search_kw",
    ).strip()
    total_matched = 0
    for cat in display_cat_options:
        terms = categories.get(cat, [])
        if not terms:
            continue
        filtered = [t for t in terms if (not search_kw) or (search_kw.lower() in t.lower())]
        total_matched += len(filtered)
        cat_label = cat_label_fn(cat)
        expanded_default = bool(search_kw) and bool(filtered)
        with st.expander(f"{cat_label}（{len(filtered)}件）", expanded=expanded_default):
            if filtered:
                render_chips(filtered, icon="🏷️")
            else:
                st.caption("該当する語句はありません。")

    if search_kw and total_matched == 0:
        st.info(f"「{search_kw}」に一致する登録語句は見つかりませんでした。")
        if st.button("検索条件をクリアしてすべて表示", key="dict_clear_search_btn"):
            st.session_state["_pending_clear_dict_search"] = True
            st.rerun()

    non_empty_cats = [cat for cat in display_cat_options if categories.get(cat)]
    if non_empty_cats:
        st.divider()
        st.markdown("**語句を辞書から除外する（あとで元に戻せます）**")
        del_cat = st.selectbox(
            "除外する種類",
            options=non_empty_cats,
            format_func=cat_label_fn,
            key="dict_del_cat",
        )
        del_terms = categories.get(del_cat, [])
        del_term = st.selectbox("除外する語句", options=del_terms, key="dict_del_term")
        if st.button(
            "選択した語句を辞書から除外する",
            key="dict_del_btn",
            disabled=clock_blocked,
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
                st.session_state["dict_flash_success"] = f"「{del_term}」を辞書から除外しました（下の折りたたみからいつでも元に戻せます）。"
                st.rerun()
            else:
                st.warning("対象の語句はすでに除外されています。")

    # 無効化済み語句の再有効化（誤検出除外の見直し用）
    inactive_terms = [
        row for row in anonymizer.dictionary.list_terms(include_inactive=True) if int(row.get("is_active", 1)) == 0
    ]
    if inactive_terms:
        with st.expander(f"除外済みの語句を確認・元に戻す（{len(inactive_terms)}件）"):
            inact_options = [(str(r["category"]), str(r["term"])) for r in inactive_terms]
            picked_inact = st.selectbox(
                "元に戻す語句",
                options=inact_options,
                format_func=lambda pair: f"[{cat_label_fn(pair[0])}] {pair[1]}",
                key="dict_reenable_select",
            )
            if st.button(
                "選択した語句を元に戻す（再有効化）",
                key="dict_reenable_btn",
                disabled=clock_blocked,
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
                    st.session_state["dict_flash_success"] = f"元に戻しました：{picked_inact[1]}"
                    st.rerun()

    # 管理者専用：敬称チェック誤検出の除外リスト（「要確認」を出さない語句）
    if auth_store is not None and has_permission(current_user.role, "manage_settings"):
        _render_recheck_exclusions_section(
            anonymizer,
            logger,
            auth_store,
            current_user,
            clock_blocked=clock_blocked,
        )

    # 管理者専用：育成辞書の持ち出し・更新辞書 USB 安全マージ・他拠点辞書マージ（§8.4）
    if auth_store is not None and has_permission(current_user.role, "manage_dictionary_transfer"):
        st.divider()
        st.markdown("**管理者専用：辞書の USB 書き出し・取り込み**")
        custom_cat_enabled, custom_cat_max = load_custom_dict_categories_feature()
        if custom_cat_enabled and has_permission(current_user.role, "manage_settings"):
            _render_custom_categories_section(
                anonymizer,
                logger,
                auth_store,
                current_user,
                max_categories=custom_cat_max,
                clock_blocked=clock_blocked,
            )
        _render_dict_export_section(anonymizer, logger, auth_store, current_user, clock_blocked=clock_blocked)
        _render_dict_pack_import_section(anonymizer, logger, auth_store, current_user, clock_blocked=clock_blocked)
        _render_dict_custom_import_section(anonymizer, logger, auth_store, current_user, clock_blocked=clock_blocked)
