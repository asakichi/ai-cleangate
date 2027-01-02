"""設定モーダル：地元辞書タブ（閲覧・追加・無効化・再有効化・管理者エクスポート／安全マージ取込）."""

from __future__ import annotations

import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger, ClockAnomalyError
from src.auth import AuthStore, AuthUser, has_permission
from src.config import load_custom_dict_categories_feature
from src.pipeline import (
    add_dictionary_term_with_audit,
    disable_dictionary_term_with_audit,
    enable_dictionary_term_with_audit,
)
from src.ui.helpers import (
    build_dict_category_options,
    format_dict_category_label,
    operator_kwargs,
    render_chips,
)
from src.ui.settings_tabs.dictionary_admin_sections import (
    _render_custom_categories_section,
    _render_dict_custom_import_section,
    _render_dict_export_section,
    _render_dict_pack_import_section,
    _render_recheck_exclusions_section,
)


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
    def _cat_label(cat: str) -> str:
        return format_dict_category_label(cat, custom_cats)

    st.caption("ここへ登録した施設名・団体名・地域名・人名・商品名などの固有名詞は、自動的に隠されるようになります。")

    add_nonce = int(st.session_state.get("dict_add_form_nonce", 0))
    with st.form(f"add_dict_term_modal_{add_nonce}", clear_on_submit=False):
        st.markdown("**語句を追加する**")
        c1, c2 = st.columns([1.2, 1.8])
        with c1:
            new_cat = st.selectbox(
                "種類（必須）",
                options=add_cat_options,
                format_func=_cat_label,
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
        cat_label = _cat_label(cat)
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
            format_func=_cat_label,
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
                format_func=lambda pair: f"[{_cat_label(pair[0])}] {pair[1]}",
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
