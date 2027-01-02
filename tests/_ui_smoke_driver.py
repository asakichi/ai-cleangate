"""隔離子プロセス内で実行する Streamlit UI スモークテストドライバー.

tests/test_ui_app_smoke.py から独立プロセスとして呼び出され、
初回セットアップ → USB ピッカー → 2 ペイン確認・要確認ジャンプ・USB 保存 →
地元辞書・管理保守モーダル → ログアウト・誤PIN拒否・切替・監査ログ検証
を一気通貫で検証する。
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import Any


def _click_by_label(app_test: Any, label: str) -> None:
    btn = next((b for b in app_test.button if b.label == label), None)
    assert btn is not None, f"Button not found: {label} (available={[b.label for b in app_test.button]})"
    btn.click()


def _phase1_setup_and_usb_picker(at: Any, expected_ver: str, usb_root: Path) -> None:
    """フェーズ 1: 初回セットアップ・自動ログイン・USB フォルダ/範囲一括選択 UI を検証."""
    at.run(timeout=60)
    assert not at.exception, f"Initial render failed: {at.exception}"
    assert at.session_state["auth_user"] is None
    assert len(at.text_input) >= 4
    setup_labels = [ti.label for ti in at.text_input[:4]]
    assert all("必須）" in lbl for lbl in setup_labels), f"Missing required label: {setup_labels}"
    assert at.button(key="open_help_btn") is not None
    assert any(expected_ver in m.value for m in at.markdown), f"Footer version missing: {expected_ver}"

    at.text_input[0].input("admin01")
    at.text_input[1].input("管理 太郎")
    at.text_input[2].input("1234")
    at.text_input[3].input("1234")
    _click_by_label(at, "管理者を登録して開始する")
    at.run(timeout=60)
    assert not at.exception, f"Initial admin submit failed: {at.exception}"

    auth_user = at.session_state["auth_user"]
    assert auth_user is not None and auth_user.operator_id == "admin01"
    assert at.button(key="header_logout_btn") is not None
    assert at.button(key="header_logout_btn").label == "ログアウト"
    assert at.button(key="open_dict_btn") is not None
    assert at.button(key="open_dict_btn").label == "📖 地元辞書"
    assert at.button(key="open_admin_btn") is not None
    assert at.button(key="open_admin_btn").label == "⚙️ 管理・保守"
    assert any(expected_ver in m.value for m in at.markdown), f"Main footer version missing: {expected_ver}"

    (usb_root / "相談記録").mkdir(parents=True, exist_ok=True)
    (usb_root / "日報").mkdir(parents=True, exist_ok=True)
    (usb_root / "相談記録" / "case_01.txt").write_text("テスト本文1です。\n", encoding="utf-8")
    (usb_root / "相談記録" / "case_02.txt").write_text("テスト本文2です。\n", encoding="utf-8")
    (usb_root / "日報" / "day_01.txt").write_text("テスト本文3です。\n", encoding="utf-8")
    at.run(timeout=60)
    assert not at.exception, f"USB picker render failed: {at.exception}"
    assert len(at.tabs) == 0
    assert at.button(key="init_usb_reload_btn") is not None
    assert at.button(key="init_usb_select_visible_btn") is not None
    assert at.button(key="init_usb_select_visible_btn").label == "すべて選択（3件）"
    assert at.button(key="init_usb_clear_visible_btn") is not None
    assert at.button(key="init_usb_range_select_btn") is not None
    assert at.button(key="init_usb_import_btn") is not None
    assert at.button(key="init_usb_import_btn").disabled is True
    usb_btn_keys = [b.key for b in at.button]
    assert (
        usb_btn_keys.index("init_usb_reload_btn")
        < usb_btn_keys.index("init_usb_select_visible_btn")
        < usb_btn_keys.index("init_usb_import_btn")
    )

    folder_sb = at.selectbox(key="init_usb_folder_select")
    soudan_key = next(opt for opt in folder_sb.options if "相談記録" in str(opt))
    nippo_key = next(opt for opt in folder_sb.options if "日報" in str(opt))
    folder_sb.select(soudan_key)
    at.run(timeout=60)
    assert not at.exception
    assert at.button(key="init_usb_select_visible_btn").label == "このフォルダをすべて選択（2件）"

    at.button(key="init_usb_select_visible_btn").click()
    at.run(timeout=60)
    assert not at.exception, f"USB folder bulk select failed: {at.exception}"
    assert at.button(key="init_usb_import_btn").disabled is False
    assert "2件" in at.button(key="init_usb_import_btn").label

    at.selectbox(key="init_usb_folder_select").select(nippo_key)
    at.run(timeout=60)
    assert not at.exception
    assert at.button(key="init_usb_select_visible_btn").label == "このフォルダをすべて選択（1件）"
    assert at.button(key="init_usb_clear_all_folders_btn") is not None
    at.button(key="init_usb_select_visible_btn").click()
    at.run(timeout=60)
    assert not at.exception
    assert "3件" in at.button(key="init_usb_import_btn").label

    at.button(key="init_usb_clear_all_folders_btn").click()
    at.run(timeout=60)
    assert not at.exception
    assert at.button(key="init_usb_import_btn").disabled is True

    at.selectbox(key="init_usb_folder_select").select("__ALL__")
    at.run(timeout=60)
    assert not at.exception
    at.number_input(key="init_usb_range_start").set_value(1)
    at.number_input(key="init_usb_range_end").set_value(2)
    at.button(key="init_usb_range_select_btn").click()
    at.run(timeout=60)
    assert not at.exception
    assert "2件" in at.button(key="init_usb_import_btn").label


def _phase2_two_pane_review_and_export(at: Any, usb_root: Path) -> None:
    """フェーズ 2: 2 ペイン確認画面・要確認ジャンプ・一括マスク・3者排他確認・USB 保存完了を検証."""
    (usb_root / "相談記録" / "warn_01.txt").write_text(
        "冒頭テスト\n\n担当者様へ連絡しました。\n\n別件で事務員様とも確認しました。\n",
        encoding="utf-8",
    )
    (usb_root / "相談記録" / "warn_02.txt").write_text("保護者様と面談しました。\n", encoding="utf-8")
    at.button(key="init_usb_reload_btn").click()
    at.run(timeout=60)
    assert not at.exception
    at.button(key="init_usb_select_visible_btn").click()
    at.run(timeout=60)
    assert not at.exception
    at.button(key="init_usb_import_btn").click()
    at.run(timeout=60)
    assert not at.exception, f"2-pane review screen render failed: {at.exception}"

    first_id = at.session_state["active_detail_id"]
    assert first_id is not None and "warn_01" in str(first_id)
    assert at.radio(key="pane_file_radio") is not None
    assert at.radio(key="pane_file_radio").value == first_id
    assert not any(b.label == "中身を見る" for b in at.button)

    md_joined = "\n".join(m.value for m in at.markdown)
    for marker in (
        'data-cg-jump-bar="1"',
        "1 / 2",
        'data-cg-pane="original"',
        'data-cg-pane="anonymized"',
        'data-cg-orig-warn-idx="0"',
        'data-cg-orig-warn-idx="1"',
        'data-cg-anon-warn-idx="0"',
        'data-cg-anon-warn-idx="1"',
        'data-cg-jump-chips="1"',
    ):
        assert marker in md_joined, f"Missing jump marker: {marker}"

    at.toggle(key=f"toggle_edit_{first_id}").set_value(True)
    at.run(timeout=60)
    assert not at.exception, f"Edit mode with warning jump failed: {at.exception}"
    md_edit_joined = "\n".join(m.value for m in at.markdown)
    assert 'data-cg-jump-bar="1"' in md_edit_joined
    assert 'class="cg-anon-editor-scope"' in md_edit_joined
    assert 'data-cg-orig-warn-idx="0"' in md_edit_joined
    at.toggle(key=f"toggle_edit_{first_id}").set_value(False)
    at.run(timeout=60)
    assert not at.exception

    assert at.button(key=f"ok_next_unreviewed_{first_id}").disabled is True
    assert at.button(key=f"ok_next_warn_{first_id}").disabled is True
    warn_footer_keys = [b.key for b in at.button]
    assert at.button(key="save_to_usb_disabled_btn").disabled is True
    assert (
        warn_footer_keys.index("save_to_usb_disabled_btn")
        < warn_footer_keys.index("toggle_add_more")
        < warn_footer_keys.index("discard_all_btn")
    )

    at.checkbox(key=f"confirm_warn_ok_{first_id}").check()
    at.run(timeout=60)
    assert not at.exception
    assert at.button(key=f"ok_next_unreviewed_{first_id}").disabled is False
    assert at.button(key=f"ok_next_warn_{first_id}").disabled is False
    at.button(key=f"ok_next_warn_{first_id}").click()
    at.run(timeout=60)
    assert not at.exception, f"Confirm-to-next-warn failed: {at.exception}"

    second_id = at.session_state["active_detail_id"]
    assert second_id is not None and "warn_02" in str(second_id)
    assert at.radio(key="pane_file_radio").value == second_id
    at.checkbox(key=f"confirm_warn_ok_{second_id}").check()
    at.run(timeout=60)
    assert not at.exception
    assert at.button(key=f"ok_next_warn_{second_id}").disabled is True
    assert at.button(key=f"ok_next_unreviewed_{second_id}").disabled is False

    at.toggle(key=f"toggle_edit_{second_id}").set_value(True)
    at.run(timeout=60)
    assert not at.exception
    assert at.button(key=f"bulk_mask_btn_{second_id}") is not None
    at.button(key=f"bulk_mask_btn_{second_id}").click()
    at.run(timeout=60)
    assert not at.exception, f"Bulk mask click crashed: {at.exception}"
    masked_val = at.text_area(key=f"edit_{second_id}").value
    assert "[マスク済]" in masked_val and "保護者様" not in masked_val
    assert 'data-cg-jump-bar="1"' not in "\n".join(m.value for m in at.markdown)
    assert at.button(key=f"ok_next_unreviewed_{second_id}").disabled is False
    assert at.button(key=f"ok_next_unreviewed_{second_id}").proto.type == "primary"

    at.button(key=f"ok_next_unreviewed_{second_id}").click()
    at.run(timeout=60)
    assert not at.exception, f"Confirm-to-next-unreviewed failed: {at.exception}"
    third_id = at.session_state["active_detail_id"]
    assert third_id is not None and third_id not in {first_id, second_id}
    assert 'data-cg-jump-bar="1"' not in "\n".join(m.value for m in at.markdown)
    assert at.button(key="save_to_usb_btn") is not None
    assert at.button(key="save_to_usb_btn").disabled is False
    assert at.button(key=f"ok_next_unreviewed_{third_id}").proto.type == "primary"
    assert at.button(key="save_to_usb_btn").proto.type == "secondary"
    assert [b.key for b in at.button if b.proto.type == "primary" and not b.disabled] == [
        f"ok_next_unreviewed_{third_id}"
    ]

    for _ in range(10):
        cur_id = at.session_state["active_detail_id"]
        ok_btn = at.button(key=f"ok_next_unreviewed_{cur_id}")
        if ok_btn.proto.type != "primary":
            break
        ok_btn.click()
        at.run(timeout=60)
        assert not at.exception
    last_id = at.session_state["active_detail_id"]
    assert at.button(key=f"ok_next_unreviewed_{last_id}").proto.type == "secondary"
    assert at.button(key="save_to_usb_btn").proto.type == "primary"
    assert [b.key for b in at.button if b.proto.type == "primary" and not b.disabled] == ["save_to_usb_btn"]

    ok_footer_keys = [b.key for b in at.button]
    assert (
        ok_footer_keys.index("save_to_usb_btn")
        < ok_footer_keys.index("toggle_add_more")
        < ok_footer_keys.index("discard_all_btn")
    )
    at.button(key="toggle_add_more").click()
    at.run(timeout=60)
    assert not at.exception
    assert at.session_state["show_add_uploader"] is True
    assert at.session_state["confirm_discard_all"] is False
    assert at.button(key="save_to_usb_btn").proto.type == "secondary"

    at.button(key="addmore_usb_select_visible_btn").click()
    at.run(timeout=60)
    assert not at.exception
    assert [b.key for b in at.button if b.proto.type == "primary" and not b.disabled] == ["addmore_usb_import_btn"]

    at.button(key=f"ng_{last_id}").click()
    at.run(timeout=60)
    assert not at.exception
    assert at.session_state["show_add_uploader"] is False
    assert at.session_state.get(f"confirm_quarantine_{last_id}") is True
    assert [b.key for b in at.button if b.proto.type == "primary" and not b.disabled] == [f"cancel_ng_{last_id}"]

    at.button(key="discard_all_btn").click()
    at.run(timeout=60)
    assert not at.exception
    assert at.session_state["confirm_discard_all"] is True
    assert at.session_state["show_add_uploader"] is False
    assert not at.session_state.get(f"confirm_quarantine_{last_id}", False)
    assert at.button(key="discard_all_btn").disabled is True
    assert at.button(key="cancel_discard_all_btn") is not None
    assert at.button(key="save_to_usb_btn").proto.type == "secondary"
    assert [b.key for b in at.button if b.proto.type == "primary" and not b.disabled] == ["cancel_discard_all_btn"]
    at.button(key="cancel_discard_all_btn").click()
    at.run(timeout=60)
    assert not at.exception
    assert at.session_state["confirm_discard_all"] is False
    assert at.button(key="discard_all_btn").disabled is False
    assert at.button(key="save_to_usb_btn").proto.type == "primary"

    at.selectbox(key="list_filter_mode").select("warn")
    at.run(timeout=60)
    assert not at.exception
    assert at.button(key="pane_reset_filter_btn") is not None
    at.button(key="pane_reset_filter_btn").click()
    at.run(timeout=60)
    assert not at.exception
    assert at.selectbox(key="list_filter_mode").value == "all"

    at.button(key="save_to_usb_btn").click()
    at.run(timeout=60)
    assert not at.exception, f"USB save from 2-pane screen failed: {at.exception}"
    assert at.button(key="next_work_btn") is not None
    at.button(key="next_work_btn").click()
    at.run(timeout=60)
    assert not at.exception

    for p in list((usb_root / "相談記録").glob("*.txt")) + list((usb_root / "日報").glob("*.txt")):
        p.unlink()
    (usb_root / "相談記録").rmdir()
    (usb_root / "日報").rmdir()
    for out_f in (usb_root / "安全化済み").glob("*"):
        out_f.unlink()
    if (usb_root / "安全化済み").is_dir():
        (usb_root / "安全化済み").rmdir()
    at.run(timeout=60)
    assert not at.exception


def _phase3_dictionary_and_admin_dialogs(at: Any, dict_category_labels: dict[str, str]) -> None:
    """フェーズ 3: 地元辞書モーダル・隠しカスタム種類・誤検出除外・管理保守 6 タブを検証."""
    at.button(key="open_dict_btn").click()
    at.run(timeout=60)
    assert not at.exception, f"Dictionary dialog render failed: {at.exception}"
    assert at.session_state["show_dict_dialog"] is True
    assert at.session_state["show_admin_dialog"] is False
    dict_cat_sb = at.selectbox(key="dict_add_cat_0")
    assert dict_cat_sb is not None
    assert list(dict_cat_sb.options)[:8] == list(dict_category_labels.values()), (
        f"Unexpected dict category options: {dict_cat_sb.options}"
    )
    assert not any(ti.key == "dict_cat_label_0" for ti in at.text_input)

    at.text_input(key="dict_search_kw").input("存在しない検索語XYZ")
    at.run(timeout=60)
    assert not at.exception
    assert at.button(key="dict_clear_search_btn") is not None
    at.button(key="dict_clear_search_btn").click()
    at.run(timeout=60)
    assert not at.exception
    assert at.text_input(key="dict_search_kw").value == ""

    custom_flag_path = Path(os.environ["CLEANGATE_CUSTOM_CATEGORIES_FLAG_PATH"])
    custom_flag_path.write_text('{"allow_custom_dictionary_categories": true}\n', encoding="utf-8")
    at.run(timeout=60)
    assert not at.exception
    assert any(ti.key == "dict_cat_label_0" for ti in at.text_input)
    at.text_input(key="dict_cat_label_0").input("病名・疾患名")
    at.text_input(key="dict_cat_key_0").input("LOCAL_DISEASE")
    _click_by_label(at, "種類を追加")
    at.run(timeout=60)
    assert not at.exception
    assert "病名・疾患名" in list(at.selectbox(key="dict_add_cat_0").options)

    excl_input = at.text_input(key="recheck_excl_add_term_0")
    assert excl_input is not None and "必須" in excl_input.label
    excl_input.input("お客様")
    _click_by_label(at, "除外リストに追加")
    at.run(timeout=60)
    assert not at.exception
    assert any("客様" in e.value for e in at.error)
    assert at.text_input(key="recheck_excl_add_term_0").value == "お客様"

    at.text_input(key="recheck_excl_add_term_0").input("同様")
    _click_by_label(at, "除外リストに追加")
    at.run(timeout=60)
    assert not at.exception
    assert at.text_input(key="recheck_excl_add_term_1") is not None
    assert "同様" in list(at.selectbox(key="recheck_excl_disable_select").options)

    at.button(key="recheck_excl_disable_btn").click()
    at.run(timeout=60)
    assert not at.exception
    assert "同様" in list(at.selectbox(key="recheck_excl_enable_select").options)

    at.button(key="recheck_excl_enable_btn").click()
    at.run(timeout=60)
    assert not at.exception
    assert "同様" in list(at.selectbox(key="recheck_excl_disable_select").options)

    at.button(key="open_admin_btn").click()
    at.run(timeout=60)
    assert not at.exception, f"Admin dialog render failed: {at.exception}"
    assert at.session_state["show_admin_dialog"] is True
    assert at.session_state["show_dict_dialog"] is False
    assert [t.label for t in at.tabs] == [
        "ユーザー管理",
        "動作設定・隔離",
        "操作の記録（監査ログ）",
        "時計の点検・合わせ",
        "バックアップと復元",
        "端末保守",
    ]
    audit_filter_sb = at.selectbox(key="audit_log_action_filter")
    for expected_action in (
        "辞書の種類を追加",
        "辞書の種類を無効化",
        "誤検出除外リストへ追加",
        "誤検出除外リストから解除",
    ):
        assert expected_action in list(audit_filter_sb.options)
    assert len(at.slider) == 0, f"Unexpected slider widgets: {at.slider}"
    idle_sb = next((sb for sb in at.selectbox if "自動ロック" in sb.label), None)
    assert idle_sb is not None and "3分（既定）" in list(idle_sb.options)
    assert not any("細かい数値で検出基準を指定" in cb.label for cb in at.checkbox)

    assert at.checkbox(key="maint_confirm_chk") is not None
    assert at.checkbox(key="maint_confirm_chk").disabled is True
    assert at.text_input(key="maint_admin_pin") is not None
    assert at.text_input(key="maint_admin_pin").disabled is True

    import src.ui.settings_tabs.maintenance_tab as maint_tab_mod

    orig_maint_privd = maint_tab_mod.is_privd_available
    try:
        maint_tab_mod.is_privd_available = lambda socket_path=None: True
        at.run(timeout=60)
        assert not at.exception
        assert at.checkbox(key="maint_confirm_chk").disabled is False
        assert at.text_input(key="maint_admin_pin").disabled is False
    finally:
        maint_tab_mod.is_privd_available = orig_maint_privd
    at.run(timeout=60)
    assert not at.exception
    assert at.checkbox(key="maint_confirm_chk").disabled is True
    assert at.text_input(key="maint_admin_pin").disabled is True
    assert any(ta.label == "確認メモ（任意）" for ta in at.text_area)
    assert not any(b.key in {"clock_adj_hour_up", "clock_adj_min_up"} for b in at.button)

    at.number_input(key="clock_adj_hour").set_value(23)
    at.number_input(key="clock_adj_min").set_value(59)
    at.number_input(key="clock_adj_sec").set_value(30)
    at.run(timeout=60)
    assert not at.exception
    assert at.session_state["clock_adj_hour"] == 23
    assert at.session_state["clock_adj_min"] == 59
    assert at.session_state["clock_adj_sec"] == 30
    at.number_input(key="clock_adj_hour").decrement()
    at.number_input(key="clock_adj_min").decrement()
    at.run(timeout=60)
    assert not at.exception
    assert at.session_state["clock_adj_hour"] == 22
    assert at.session_state["clock_adj_min"] == 58


def _phase4_auth_switch_and_audit(at: Any, audit_db_path: Path) -> None:
    """フェーズ 4: ログアウト・誤PIN拒否・全角PIN再ログイン・一般担当者権限分離・監査チェーン検証."""
    from src.audit_log import AuditLogger
    from src.auth import AuthStore

    at.button(key="header_logout_btn").click()
    at.run(timeout=60)
    assert not at.exception, f"Logout transition failed: {at.exception}"
    assert at.session_state["auth_user"] is None
    assert at.session_state["preselected_login_user_id"] is None
    assert len(at.selectbox) >= 1 and at.selectbox[0].label == "ユーザー"
    assert len(at.text_input) >= 1 and at.text_input[0].label == "PIN（4〜6桁数字）"

    at.text_input[0].input("9999")
    _click_by_label(at, "ログイン")
    at.run(timeout=60)
    assert not at.exception, f"Bad PIN submit failed: {at.exception}"
    assert at.session_state["auth_user"] is None
    assert len(at.error) >= 1

    at.text_input[0].input("１２３４")
    _click_by_label(at, "ログイン")
    at.run(timeout=60)
    assert not at.exception, f"Re-login failed: {at.exception}"
    re_user = at.session_state["auth_user"]
    assert re_user is not None and re_user.operator_id == "admin01"
    assert at.button(key="open_help_btn") is not None

    at.button(key="open_help_btn").click()
    at.run(timeout=60)
    assert not at.exception, f"Help dialog failed: {at.exception}"
    assert at.session_state["show_help"] is True
    at.session_state["show_help"] = False
    at.run(timeout=60)
    assert not at.exception

    AuthStore(audit_db_path).add_user("emp001", "業務 花子", "operator", "5678", actor_id="admin01")
    at.run(timeout=60)
    assert not at.exception
    assert at.button(key="switch_user_btn_emp001") is not None
    assert not any(m.value.strip() == "---" for m in at.markdown)
    btn_keys = [b.key for b in at.button]
    assert btn_keys.index("switch_user_btn_emp001") < btn_keys.index("header_logout_btn")
    at.button(key="switch_user_btn_emp001").click()
    at.run(timeout=60)
    assert not at.exception, f"Switch user menu failed: {at.exception}"
    assert at.session_state["auth_user"] is None
    assert at.session_state["preselected_login_user_id"] == "emp001"
    assert at.selectbox[0].value == "emp001"

    at.text_input[0].input("5678")
    _click_by_label(at, "ログイン")
    at.run(timeout=60)
    assert not at.exception, f"Operator login failed: {at.exception}"
    op_user = at.session_state["auth_user"]
    assert op_user is not None and op_user.operator_id == "emp001"

    assert not any(b.key == "open_admin_btn" for b in at.button)
    assert at.button(key="open_dict_btn") is not None
    at.button(key="open_dict_btn").click()
    at.run(timeout=60)
    assert not at.exception, f"Operator dictionary dialog failed: {at.exception}"
    assert not any(ti.key and ti.key.startswith("dict_cat_label_") for ti in at.text_input)
    assert not any(ti.key and ti.key.startswith("recheck_excl_add_term_") for ti in at.text_input)
    assert at.button(key="settings_switch_account_btn") is not None
    at.button(key="settings_switch_account_btn").click()
    at.run(timeout=60)
    assert not at.exception, f"Dictionary switch account failed: {at.exception}"
    assert at.session_state["auth_user"] is None
    assert at.session_state["preselected_login_user_id"] is None

    logger = AuditLogger(audit_db_path, enforce_clock_guard=False)
    verify = logger.verify_chain(record_audit=False)
    assert verify.ok is True and verify.tampered_ids == ()
    actions = {row["action"] for row in logger.fetch_recent(30)}
    assert {
        "USER_ADD",
        "LOGIN_OK",
        "LOGOUT",
        "LOGIN_FAIL",
        "RECHECK_EXCL_ADD",
        "RECHECK_EXCL_DELETE",
    }.issubset(actions)
    for row in logger.fetch_recent(30):
        if row["action"] in {"RECHECK_EXCL_ADD", "RECHECK_EXCL_DELETE"}:
            assert "同様" not in str(row.get("note", ""))
            assert "exclusions_sha256=" in str(row.get("note", ""))


def main() -> None:
    project_root = Path(sys.argv[1]).resolve()
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    import src.auth as auth_mod

    auth_mod.SCRYPT_N = 1024
    import src.ui.session as ui_session

    ui_session.LOCAL_RELEASE_INFO_PATH = None

    from streamlit.testing.v1 import AppTest

    from src.config import AUDIT_DB_PATH, format_app_version
    from src.ui.helpers import DICT_CATEGORY_LABELS

    at = AppTest.from_file(str(project_root / "app.py"), default_timeout=60)
    expected_ver = format_app_version()
    usb_root = Path(os.environ["CLEANGATE_USB_ROOT"])

    _phase1_setup_and_usb_picker(at, expected_ver, usb_root)
    _phase2_two_pane_review_and_export(at, usb_root)
    _phase3_dictionary_and_admin_dialogs(at, DICT_CATEGORY_LABELS)
    _phase4_auth_switch_and_audit(at, AUDIT_DB_PATH)
    print("UI_APPTEST_SMOKE_OK")


if __name__ == "__main__":
    main()
