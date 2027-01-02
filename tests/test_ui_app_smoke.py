"""Streamlit UI 実画面スモークテスト（streamlit.testing.v1.AppTest による隔離実行）.

src/pipeline.py 等の既定引数（DEFAULT_PATHS）を本番 DATA/ から完全に切り離すため、
独立した子プロセスへ CLEANGATE_DATA_DIR / CLEANGATE_USB_ROOT を与えて app.py を起動し、
初回管理者セットアップ → メイン作業画面 → 設定モーダル → ロック → 誤PIN拒否 → 再ログイン
の実画面遷移をブラウザ不要・完全オフラインで検証する。
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent

_APPTEST_DRIVER = r"""
import os
from pathlib import Path
import sys

project_root = Path(sys.argv[1]).resolve()
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

# インストール先端末の RELEASE_INFO.txt 時刻ズレに影響されず純粋に UI 遷移を検証する
import src.auth as _auth_mod
_auth_mod.SCRYPT_N = 1024
import src.ui.session as ui_session
ui_session.LOCAL_RELEASE_INFO_PATH = None

from streamlit.testing.v1 import AppTest
from src.audit_log import AuditLogger
from src.auth import AuthStore
from src.config import AUDIT_DB_PATH, format_app_version
from src.ui.helpers import DICT_CATEGORY_LABELS

at = AppTest.from_file(str(project_root / "app.py"), default_timeout=60)

def _click_by_label(app_test: AppTest, label: str) -> None:
    btn = next((b for b in app_test.button if b.label == label), None)
    assert btn is not None, f"Button not found: {label} (available={[b.label for b in app_test.button]})"
    btn.click()

# 1. 初回起動：初回セットアップ画面が表示され例外がないこと（必須ラベル明記）
at.run(timeout=60)
assert not at.exception, f"Initial render failed: {at.exception}"
assert at.session_state["auth_user"] is None
assert len(at.text_input) >= 4
setup_labels = [ti.label for ti in at.text_input[:4]]
assert all("必須）" in lbl for lbl in setup_labels), f"Missing required label: {setup_labels}"
assert at.button(key="open_help_btn") is not None
expected_ver = format_app_version()
assert any(expected_ver in m.value for m in at.markdown), f"Footer version missing: {expected_ver}"

# 初回管理者登録フォーム入力・送信
at.text_input[0].input("admin01")
at.text_input[1].input("管理 太郎")
at.text_input[2].input("1234")
at.text_input[3].input("1234")
_click_by_label(at, "管理者を登録して開始する")
at.run(timeout=60)
assert not at.exception, f"Initial admin submit failed: {at.exception}"

# 2. 自動ログイン後のメイン作業画面（アカウント切替ポップオーバー内ログアウト・地元辞書・管理保守ボタンが存在）
auth_user = at.session_state["auth_user"]
assert auth_user is not None and auth_user.operator_id == "admin01"
assert at.button(key="header_logout_btn") is not None
assert at.button(key="header_logout_btn").label == "ログアウト"
assert at.button(key="open_dict_btn") is not None
assert at.button(key="open_dict_btn").label == "📖 地元辞書"
assert at.button(key="open_admin_btn") is not None
assert at.button(key="open_admin_btn").label == "⚙️ 管理・保守"
assert any(expected_ver in m.value for m in at.markdown), f"Main footer version missing: {expected_ver}"

# 2.5 USB メモリ内ファイル検出時のタブ統合 UI（フォルダ絞り込み・直右隣接ボタン・複数フォルダ横断選択・番号範囲選択）
usb_root = Path(os.environ["CLEANGATE_USB_ROOT"])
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
assert usb_btn_keys.index("init_usb_reload_btn") < usb_btn_keys.index("init_usb_select_visible_btn") < usb_btn_keys.index("init_usb_import_btn")

# フォルダを「相談記録」へ絞り込むとボタン文言が「このフォルダをすべて選択（2件）」へ切り替わり、押下で 2 件選択されること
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

# 「日報」へ切り替えて追加選択しても「相談記録」の 2 件が保持され合計 3 件になり、全解除ボタンが段階表示されること
at.selectbox(key="init_usb_folder_select").select(nippo_key)
at.run(timeout=60)
assert not at.exception
assert at.button(key="init_usb_select_visible_btn").label == "このフォルダをすべて選択（1件）"
assert at.button(key="init_usb_clear_all_folders_btn") is not None
at.button(key="init_usb_select_visible_btn").click()
at.run(timeout=60)
assert not at.exception
assert "3件" in at.button(key="init_usb_import_btn").label

# 「すべての選択を解除（3件）」で全フォルダの選択が解除されて再び無効化されること
at.button(key="init_usb_clear_all_folders_btn").click()
at.run(timeout=60)
assert not at.exception
assert at.button(key="init_usb_import_btn").disabled is True

# 「すべてのフォルダ」に戻し、番号範囲 1〜2 を選択 → 2 件選択されること
at.selectbox(key="init_usb_folder_select").select("__ALL__")
at.run(timeout=60)
assert not at.exception
at.number_input(key="init_usb_range_start").set_value(1)
at.number_input(key="init_usb_range_end").set_value(2)
at.button(key="init_usb_range_select_btn").click()
at.run(timeout=60)
assert not at.exception
assert "2件" in at.button(key="init_usb_import_btn").label

# 2.6 2 ペイン確認画面の一気通貫検証（要確認 2 件＋自動チェック済 2 件を USB から取り込み）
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

# 「中身を見る」ボタン不要で自動的に最初の要確認ファイルが右ペインに開いていること
first_id = at.session_state["active_detail_id"]
assert first_id is not None and "warn_01" in str(first_id)
assert at.radio(key="pane_file_radio") is not None
assert at.radio(key="pane_file_radio").value == first_id
assert not any(b.label == "中身を見る" for b in at.button)

# 要確認ジャンプ UI（上部ナビバー・左右対応属性・クリック可能チップ）が描画されていること
md_joined = "\n".join(m.value for m in at.markdown)
assert 'data-cg-jump-bar="1"' in md_joined
assert "1 / 2" in md_joined
assert 'data-cg-pane="original"' in md_joined
assert 'data-cg-pane="anonymized"' in md_joined
assert 'data-cg-orig-warn-idx="0"' in md_joined
assert 'data-cg-orig-warn-idx="1"' in md_joined
assert 'data-cg-anon-warn-idx="0"' in md_joined
assert 'data-cg-anon-warn-idx="1"' in md_joined
assert 'data-cg-jump-chips="1"' in md_joined

# 手動修正トグル ON 中も例外なく描画され、ジャンプバーと原文側対応属性・編集スコープが維持されること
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

# 残存疑いチェック前は 2 つの確認OKボタンがいずれも無効化されていること
assert at.button(key=f"ok_next_unreviewed_{first_id}").disabled is True
assert at.button(key=f"ok_next_warn_{first_id}").disabled is True
# 下部 1 行アクションバー（要確認残存時は無効化保存ボタン・追加・やり直しが順序通り存在）
warn_footer_keys = [b.key for b in at.button]
assert at.button(key="save_to_usb_disabled_btn").disabled is True
assert warn_footer_keys.index("save_to_usb_disabled_btn") < warn_footer_keys.index("toggle_add_more") < warn_footer_keys.index("discard_all_btn")

# 誤検出確認チェックを入れると 2 ボタンとも有効化され、「次の⚠️要確認へ」で warn_02 へ自動移動すること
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
# 残りの要確認は自分だけなので「次の⚠️要確認へ」は無効、「次の未確認へ」はチェック後に有効
at.checkbox(key=f"confirm_warn_ok_{second_id}").check()
at.run(timeout=60)
assert not at.exception
assert at.button(key=f"ok_next_warn_{second_id}").disabled is True
assert at.button(key=f"ok_next_unreviewed_{second_id}").disabled is False

# 手動修正 ON → 一括マスクボタン押下でも StreamlitWidgetAlreadyInstantiatedError にならず置換完了すること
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

# 「確認OK → 次の未確認へ」で自動チェック済の未確認ファイルへ自動移動し、USB 保存が有効化されること
at.button(key=f"ok_next_unreviewed_{second_id}").click()
at.run(timeout=60)
assert not at.exception, f"Confirm-to-next-unreviewed failed: {at.exception}"
third_id = at.session_state["active_detail_id"]
assert third_id is not None and third_id not in {first_id, second_id}
assert 'data-cg-jump-bar="1"' not in "\n".join(m.value for m in at.markdown)
assert at.button(key="save_to_usb_btn") is not None
assert at.button(key="save_to_usb_btn").disabled is False
# 未確認が残っている間は右ペイン「確認OK」のみが Primary、下部保存は Secondary（1画面1主アクション）
assert at.button(key=f"ok_next_unreviewed_{third_id}").proto.type == "primary"
assert at.button(key="save_to_usb_btn").proto.type == "secondary"
assert [b.key for b in at.button if b.proto.type == "primary" and not b.disabled] == [
    f"ok_next_unreviewed_{third_id}"
]

# 残りの未確認をすべて確定すると、右ペインが Secondary へ下がり下部「USB に保存」が唯一の Primary へ昇格すること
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

# 下部 1 行アクションバーの並び順・追加とやり直し・隔離確認の3者相互排他と 1画面1Primary 維持
ok_footer_keys = [b.key for b in at.button]
assert ok_footer_keys.index("save_to_usb_btn") < ok_footer_keys.index("toggle_add_more") < ok_footer_keys.index("discard_all_btn")
at.button(key="toggle_add_more").click()
at.run(timeout=60)
assert not at.exception
assert at.session_state["show_add_uploader"] is True
assert at.session_state["confirm_discard_all"] is False
assert at.button(key="save_to_usb_btn").proto.type == "secondary"
# 「＋ ファイルを追加」展開＋ファイル選択中も addmore 側のみが唯一の有効 Primary であること
at.button(key="addmore_usb_select_visible_btn").click()
at.run(timeout=60)
assert not at.exception
assert [b.key for b in at.button if b.proto.type == "primary" and not b.disabled] == ["addmore_usb_import_btn"]
# 隔離確認を開くと追加パネルが自動閉鎖され、隔離キャンセルのみが唯一の Primary になること
at.button(key=f"ng_{last_id}").click()
at.run(timeout=60)
assert not at.exception
assert at.session_state["show_add_uploader"] is False
assert at.session_state.get(f"confirm_quarantine_{last_id}") is True
assert [b.key for b in at.button if b.proto.type == "primary" and not b.disabled] == [f"cancel_ng_{last_id}"]
# 隔離確認中に「最初からやり直す」を押すと隔離確認が自動閉鎖され、全破棄キャンセルのみが唯一の Primary になること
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

# 絞り込み「要確認のみ」→ 0 件時は「すべて表示に戻す」ボタンで安全復帰できること
at.selectbox(key="list_filter_mode").select("warn")
at.run(timeout=60)
assert not at.exception
assert at.button(key="pane_reset_filter_btn") is not None
at.button(key="pane_reset_filter_btn").click()
at.run(timeout=60)
assert not at.exception
assert at.selectbox(key="list_filter_mode").value == "all"

# USB 保存完了 → 完了画面へ遷移し「続けて別のファイルを処理する」で初期画面へ復帰すること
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

# 3. 地元辞書モーダル（配置①：管理者は日常語句＋カスタム種類＋誤検出除外）を検証
at.button(key="open_dict_btn").click()
at.run(timeout=60)
assert not at.exception, f"Dictionary dialog render failed: {at.exception}"
assert at.session_state["show_dict_dialog"] is True
assert at.session_state["show_admin_dialog"] is False
dict_cat_sb = at.selectbox(key="dict_add_cat_0")
assert dict_cat_sb is not None
assert list(dict_cat_sb.options)[:8] == list(DICT_CATEGORY_LABELS.values()), (
    f"Unexpected dict category options: {dict_cat_sb.options}"
)
# 通常（隠しフラグファイル未配置）ではカスタム種類追加 UI は管理者にも非表示であること
assert not any(ti.key == "dict_cat_label_0" for ti in at.text_input)

# 地元辞書の検索 0 件時はリセットボタンが表示され、ワンクリックで条件をクリアできること
at.text_input(key="dict_search_kw").input("存在しない検索語XYZ")
at.run(timeout=60)
assert not at.exception
assert at.button(key="dict_clear_search_btn") is not None
at.button(key="dict_clear_search_btn").click()
at.run(timeout=60)
assert not at.exception
assert at.text_input(key="dict_search_kw").value == ""

# 隠しフラグファイル（ファイル存在＋JSON フラグ true）配置時のみ管理者へ表示され、追加が即反映されること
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

# 管理者専用：誤検出の除外リスト（必須表記・誤入力保持・追加→解除→再有効化・平文非記録）を検証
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

# 3.5 管理・保守モーダル（管理者専用 6 タブ：ユーザー管理／動作設定・隔離／操作の記録／時計／バックアップ／端末保守）を検証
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
# 監査ログの絞り込み一覧に新規辞書種類操作・誤検出除外操作が含まれていること
audit_filter_sb = at.selectbox(key="audit_log_action_filter")
assert "辞書の種類を追加" in list(audit_filter_sb.options)
assert "辞書の種類を無効化" in list(audit_filter_sb.options)
assert "誤検出除外リストへ追加" in list(audit_filter_sb.options)
assert "誤検出除外リストから解除" in list(audit_filter_sb.options)
# 動作設定・隔離タブにドラッグ必須スライダーが存在せず、3段階プリセット＋セレクトボックスであること
assert len(at.slider) == 0, f"Unexpected slider widgets: {at.slider}"
idle_sb = next((sb for sb in at.selectbox if "自動ロック" in sb.label), None)
assert idle_sb is not None and "3分（既定）" in list(idle_sb.options)
assert not any("細かい数値で検出基準を指定" in cb.label for cb in at.checkbox)
# 端末保守タブに保守モード切替フォームが存在し、非キオスク稼働時は入力欄ごと無効化されていること
assert at.checkbox(key="maint_confirm_chk") is not None
assert at.checkbox(key="maint_confirm_chk").disabled is True
assert at.text_input(key="maint_admin_pin") is not None
assert at.text_input(key="maint_admin_pin").disabled is True
# キオスク稼働中（cleangate-privd 利用可能時）は保守モード切替入力欄が有効化されること
import src.ui.settings_tabs.maintenance_tab as _maint_tab_mod
_orig_maint_privd = _maint_tab_mod.is_privd_available
try:
    _maint_tab_mod.is_privd_available = lambda socket_path=None: True
    at.run(timeout=60)
    assert not at.exception
    assert at.checkbox(key="maint_confirm_chk").disabled is False
    assert at.text_input(key="maint_admin_pin").disabled is False
finally:
    _maint_tab_mod.is_privd_available = _orig_maint_privd
at.run(timeout=60)
assert not at.exception
assert at.checkbox(key="maint_confirm_chk").disabled is True
assert at.text_input(key="maint_admin_pin").disabled is True
assert any(ta.label == "確認メモ（任意）" for ta in at.text_area)
assert not any(b.key in {"clock_adj_hour_up", "clock_adj_min_up"} for b in at.button)

# 時・分・秒の数値入力（直接入力およびステップ増減）が例外なく反映されること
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

# 4. アカウント切替メニューの「ログアウト」で初期ログイン画面へ遷移すること
at.button(key="header_logout_btn").click()
at.run(timeout=60)
assert not at.exception, f"Logout transition failed: {at.exception}"
assert at.session_state["auth_user"] is None
assert at.session_state["preselected_login_user_id"] is None
assert len(at.selectbox) >= 1
assert at.selectbox[0].label == "ユーザー"
assert len(at.text_input) >= 1
assert at.text_input[0].label == "PIN（4〜6桁数字）"

# 5. 誤 PIN でのログインは拒否され、エラー表示＋未ログイン維持されること
at.text_input[0].input("9999")
_click_by_label(at, "ログイン")
at.run(timeout=60)
assert not at.exception, f"Bad PIN submit failed: {at.exception}"
assert at.session_state["auth_user"] is None
assert len(at.error) >= 1

# 6. 全角数字 PIN でも正規化されて再ログイン成功し、メイン画面へ復帰すること
at.text_input[0].input("１２３４")
_click_by_label(at, "ログイン")
at.run(timeout=60)
assert not at.exception, f"Re-login failed: {at.exception}"
re_user = at.session_state["auth_user"]
assert re_user is not None and re_user.operator_id == "admin01"
assert at.button(key="open_help_btn") is not None

# 6.5 全画面共通「❓ 困ったとき」ヘルプダイアログが開けること
at.button(key="open_help_btn").click()
at.run(timeout=60)
assert not at.exception, f"Help dialog failed: {at.exception}"
assert at.session_state["show_help"] is True
at.session_state["show_help"] = False
at.run(timeout=60)
assert not at.exception

# 7. アカウント切替メニューに区切り線がなく、ログアウトが他ユーザーより下にあること＋他ユーザー選択で切替できること
AuthStore(AUDIT_DB_PATH).add_user("emp001", "業務 花子", "operator", "5678", actor_id="admin01")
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

# 選択済みの emp001 のまま PIN のみ入力してログイン成功
at.text_input[0].input("5678")
_click_by_label(at, "ログイン")
at.run(timeout=60)
assert not at.exception, f"Operator login failed: {at.exception}"
op_user = at.session_state["auth_user"]
assert op_user is not None and op_user.operator_id == "emp001"

# 一般ユーザーでは「⚙️ 管理・保守」ボタンが非表示で「📖 地元辞書」のみ表示されること
assert not any(b.key == "open_admin_btn" for b in at.button)
assert at.button(key="open_dict_btn") is not None
# 一般ユーザーの地元辞書モーダル内切替ボタンでログアウト → 初期ログイン画面へ戻ること
at.button(key="open_dict_btn").click()
at.run(timeout=60)
assert not at.exception, f"Operator dictionary dialog failed: {at.exception}"
# 隠しフラグ有効時でも一般ユーザーにはカスタム種類管理・誤検出除外リスト UI が非表示であること
assert not any(ti.key and ti.key.startswith("dict_cat_label_") for ti in at.text_input)
assert not any(ti.key and ti.key.startswith("recheck_excl_add_term_") for ti in at.text_input)
assert at.button(key="settings_switch_account_btn") is not None
at.button(key="settings_switch_account_btn").click()
at.run(timeout=60)
assert not at.exception, f"Dictionary switch account failed: {at.exception}"
assert at.session_state["auth_user"] is None
assert at.session_state["preselected_login_user_id"] is None

# 8. 隔離 DB 上の監査ログに全操作が改ざん 0 件で記録されていること
logger = AuditLogger(AUDIT_DB_PATH, enforce_clock_guard=False)
verify = logger.verify_chain(record_audit=False)
assert verify.ok is True and verify.tampered_ids == ()
actions = {row["action"] for row in logger.fetch_recent(30)}
assert {"USER_ADD", "LOGIN_OK", "LOGOUT", "LOGIN_FAIL", "RECHECK_EXCL_ADD", "RECHECK_EXCL_DELETE"}.issubset(actions)
for row in logger.fetch_recent(30):
    if row["action"] in {"RECHECK_EXCL_ADD", "RECHECK_EXCL_DELETE"}:
        assert "同様" not in str(row.get("note", ""))
        assert "exclusions_sha256=" in str(row.get("note", ""))
print("UI_APPTEST_SMOKE_OK")
"""


def test_streamlit_app_ui_smoke_isolated_lifecycle(tmp_path: Path) -> None:
    """隔離された一時 DATA/USB 環境で app.py の実画面ライフサイクルが例外なく完走することを検証する."""
    tmp_data = tmp_path / "DATA"
    tmp_usb = tmp_path / "USB"
    tmp_usb.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["CLEANGATE_DATA_DIR"] = str(tmp_data)
    env["CLEANGATE_USB_ROOT"] = str(tmp_usb)
    env["CLEANGATE_CUSTOM_CATEGORIES_FLAG_PATH"] = str(tmp_path / ".custom_dict_categories")
    # 実機 Ubuntu（cleangate-privd 稼働中・root 実行等）でも本番ソケットへ接続せず完全隔離する
    env["CLEANGATE_PRIVD_SOCKET"] = str(tmp_path / "nonexistent-privd.sock")
    env["PYTHONUTF8"] = "1"

    proc = subprocess.run(
        [sys.executable, "-c", _APPTEST_DRIVER, str(PROJECT_ROOT)],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert proc.returncode == 0, (
        f"AppTest smoke failed (code={proc.returncode})\n"
        f"--- STDOUT ---\n{proc.stdout}\n"
        f"--- STDERR ---\n{proc.stderr}"
    )
    assert "use_container_width" not in proc.stderr, (
        f"Unexpected deprecated use_container_width warning in stderr:\n{proc.stderr}"
    )
    assert "st.components.v1.html" not in proc.stderr, (
        f"Unexpected deprecated st.components.v1.html warning in stderr:\n{proc.stderr}"
    )
    assert "UI_APPTEST_SMOKE_OK" in proc.stdout
    assert (tmp_data / "db" / "audit.db").is_file()
    assert (tmp_data / "db" / "dictionary.db").is_file()
