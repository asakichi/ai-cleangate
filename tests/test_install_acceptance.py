"""インストール健全性・実 Presidio+spaCy NER・異常系ローダー・全機能 E2E 総合受入テスト.

cleangate-install.sh [5/5] の自動テストから呼び出され、稼働中の ~/ai-cleangate/DATA/
および config/ には一切触れず、一時ディレクトリ（tmp_path）のみで全機能を網羅検証する。
"""

from __future__ import annotations

from datetime import timedelta
import ast
import importlib
import json
import os
from pathlib import Path
import platform
import re
import shutil

import pytest

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger
from src.auth import AuthStore
from src.bcp_backup import create_bcp_backup, inspect_bcp_backup, restore_bcp_backup
from src.clock_guard import ClockGuard
from src.common import compute_file_sha256, now_jst
from src.config import (
    LOCAL_DICT_PATH,
    USB_ERROR_DIRNAME,
    USB_OUTPUT_DIRNAME,
    DataPaths,
)
from src.dict_transfer import export_dictionary_to_usb, import_custom_dictionary_file
from src.dictionary import LocalDictionary
from src.loaders import DocumentLoadError, extract_text_with_info
from src.pipeline import (
    export_quarantined_to_usb_root,
    finalize_and_export_to_usb,
    list_pending_reviews,
    process_raw_file,
    quarantine_item,
    save_item_review,
)
from src.rechecker import recheck_anonymized_text

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = Path(__file__).resolve().parent / "sample_data"


@pytest.fixture(scope="module")
def real_presidio_anonymizer(tmp_path_factory: pytest.TempPathFactory) -> JapaneseAnonymizer:
    """Presidio + spaCy(ja_core_news_md) 実エンジンをモジュール内で 1 回だけ初期化する."""
    db_path = tmp_path_factory.mktemp("real_ner_dict") / "dictionary.db"
    return JapaneseAnonymizer(db_path, use_presidio=True, seed_json_path=LOCAL_DICT_PATH)


def test_install_required_packages_assets_and_ui_modules() -> None:
    """必須依存ライブラリ・spaCy日本語モデル・配布資産・UI全モジュールの健全性を検証する."""
    # 1. 必須 Python ライブラリ全 import
    for mod_name in (
        "streamlit",
        "presidio_analyzer",
        "spacy",
        "openpyxl",
        "docx",
        "pypdf",
        "cryptography",
        "pandas",
    ):
        assert importlib.import_module(mod_name) is not None

    # 2. spaCy 日本語モデル ja_core_news_md の導入確認
    import spacy

    assert spacy.util.is_package("ja_core_news_md"), (
        "spaCy 日本語モデル ja_core_news_md が未インストールです。"
    )

    # 3. 必須配布資産の存在・非空・JSON 妥当性
    required_files = (
        "app.py",
        "pyproject.toml",
        "requirements.txt",
        ".streamlit/config.toml",
        "src/ui/minimal.css",
        "src/ui/styles/00_tokens.css",
        "src/ui/styles/10_base_layout.css",
        "src/ui/styles/20_chrome_nav.css",
        "src/ui/styles/30_highlight_cards.css",
        "src/ui/styles/40_controls_surfaces.css",
        "src/ui/styles/50_workspace_usb.css",
        "src/ui/styles/90_a11y.css",
        "src/ui/assets/warning_jump.js",
        "assets/brand/cleangate-mark.svg",
        "assets/brand/cleangate-app-icon-green.svg",
        "assets/brand/cleangate-app-icon-green-128.png",
        "assets/brand/cleangate-app-icon-green-256.png",
        "config/local_dictionary.json",
        "config/plan_policy.json",
        "cleangate-install.sh",
        "scripts/cleangate-airgap.sh",
        "scripts/cleangate-set-time.sh",
        "scripts/setup-clock-helper.sh",
        "scripts/setup-firefox-policy.sh",
        "scripts/launch-cleangate-ui.sh",
        "scripts/cleangate-power-menu.sh",
        "scripts/install-desktop-shortcuts.sh",
    )
    for rel in required_files:
        p = PROJECT_ROOT / rel
        assert p.is_file() and p.stat().st_size > 0, f"必須配布ファイル欠損または空: {rel}"

    dict_seed = json.loads((PROJECT_ROOT / "config/local_dictionary.json").read_text(encoding="utf-8"))
    assert isinstance(dict_seed, dict) and len(dict_seed) >= 1
    policy_cfg = json.loads((PROJECT_ROOT / "config/plan_policy.json").read_text(encoding="utf-8"))
    assert isinstance(policy_cfg, dict) and "plan" in policy_cfg

    # 4. Linux 環境ではシェルスクリプト実行権限が付与されていること
    if platform.system().lower() == "linux":
        for sh_path in [PROJECT_ROOT / "cleangate-install.sh", *sorted((PROJECT_ROOT / "scripts").glob("*.sh"))]:
            assert os.access(sh_path, os.X_OK), f"実行権限なし: {sh_path.relative_to(PROJECT_ROOT)}"

    # 5. src/ui 配下の全モジュールが構文・依存エラーなく import 可能であること
    ui_root = PROJECT_ROOT / "src" / "ui"
    ui_py_files = sorted(ui_root.rglob("*.py"))
    assert len(ui_py_files) >= 12
    for py_file in ui_py_files:
        rel_parts = py_file.relative_to(PROJECT_ROOT).with_suffix("").parts
        mod_path = ".".join(rel_parts[:-1]) if rel_parts[-1] == "__init__" else ".".join(rel_parts)
        assert importlib.import_module(mod_path) is not None

    # 6. 開発リポジトリ時は cleangate-bundle.ps1 に本受入テスト・Firefox ポリシー設定が含まれること
    bundle_path = PROJECT_ROOT / "scripts" / "cleangate-bundle.ps1"
    if bundle_path.is_file() or (PROJECT_ROOT / ".git").exists():
        bundle_text = bundle_path.read_text(encoding="utf-8")
        assert '"tests/test_install_acceptance.py"' in bundle_text
        assert '"tests/test_ui_app_smoke.py"' in bundle_text
        assert '"scripts/setup-firefox-policy.sh"' in bundle_text
        assert '"assets/brand/cleangate-mark.svg"' in bundle_text
        assert '"assets/brand/cleangate-app-icon-green.svg"' in bundle_text
        assert '"assets/brand/cleangate-app-icon-green-128.png"' in bundle_text
        assert '"assets/brand/cleangate-app-icon-green-256.png"' in bundle_text

    # 7. Firefox ポリシー設定スクリプトの JSON 妥当性・ロック無効化設定・改行コード確認
    ff_script_path = PROJECT_ROOT / "scripts" / "setup-firefox-policy.sh"
    ff_raw = ff_script_path.read_bytes()
    assert not ff_raw.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" not in ff_raw
    ff_text = ff_raw.decode("utf-8")
    m_policy = re.search(r"cat > \"\$TMP_POLICY\" << 'EOF'\n(.*?)\nEOF", ff_text, flags=re.S)
    assert m_policy is not None, "setup-firefox-policy.sh 内にポリシー JSON ブロックがありません。"
    policy_doc = json.loads(m_policy.group(1))
    policies = policy_doc["policies"]
    assert policies["PasswordManagerEnabled"] is False
    assert policies["OfferToSaveLogins"] is False
    assert policies["DisableFormHistory"] is True
    prefs = policies["Preferences"]
    for pref_key in (
        "signon.generation.enabled",
        "signon.rememberSignons",
        "signon.autofillForms",
        "browser.formfill.enable",
    ):
        assert prefs[pref_key]["Value"] is False
        assert prefs[pref_key]["Status"] == "locked"

    # 8. UI 全パスワード入力欄（st.text_input(..., type="password")）に autocomplete="off" が明示されていること
    pw_inputs_checked = 0
    reauth_helper_calls = 0
    for py_file in ui_py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name) and node.func.id == "admin_pin_reauth_input":
                reauth_helper_calls += 1
                continue
            if not (isinstance(node.func, ast.Attribute) and node.func.attr == "text_input"):
                continue
            kw_map = {kw.arg: kw.value for kw in node.keywords if kw.arg is not None}
            type_node = kw_map.get("type")
            if isinstance(type_node, ast.Constant) and type_node.value == "password":
                pw_inputs_checked += 1
                ac_node = kw_map.get("autocomplete")
                assert isinstance(ac_node, ast.Constant) and ac_node.value == "off", (
                    f"{py_file.relative_to(PROJECT_ROOT)}:{node.lineno} のパスワード入力欄に autocomplete='off' がありません"
                )
    assert pw_inputs_checked >= 15
    assert pw_inputs_checked + reauth_helper_calls >= 20


def test_install_real_presidio_spacy_ner_anonymization(
    real_presidio_anonymizer: JapaneseAnonymizer,
) -> None:
    """use_presidio=True で実 Presidio+spaCy NER がフォールバックせず動作することを検証する."""
    assert real_presidio_anonymizer.engine_mode == "presidio+spacy(ja_core_news_md)+regex+dict", (
        f"Presidio+spaCy がフォールバックしました: engine_mode={real_presidio_anonymizer.engine_mode}"
    )

    # 地元辞書に未登録の一般日本語人名＋正規表現＋実登録済み地元辞書語句＋NER対象外独自語句の 3 層複合テスト
    registered_terms = [
        term
        for terms in real_presidio_anonymizer.dictionary.categories.values()
        for term in terms
        if term.strip()
    ]
    assert registered_terms, "config/local_dictionary.json に有効な語句が登録されていません。"
    local_term = registered_terms[0]

    # 顧客環境で local_dictionary.json がカスタムされていても確実に local_dict ソース発動を検証できるよう一時 DB へ独自語句を追加
    custom_local_term = "CG独自拠点99"
    real_presidio_anonymizer.dictionary.add_term("LOCAL_FACILITY", custom_local_term, added_by="test_suite")

    sample_text = (
        "相談者：高橋健太（連絡先：090-9876-5432、メール：k.takahashi@example.jp）\n"
        "住所：〒100-0001 東京都千代田区千代田1-1\n"
        f"連携機関：{local_term}および{custom_local_term}へ共有しました。\n"
    )
    res = real_presidio_anonymizer.anonymize(sample_text)

    assert res.engine_mode == "presidio+spacy(ja_core_news_md)+regex+dict"
    assert "高橋健太" not in res.anonymized_text
    assert "090-9876-5432" not in res.anonymized_text
    assert "k.takahashi@example.jp" not in res.anonymized_text
    assert "100-0001" not in res.anonymized_text
    assert local_term not in res.anonymized_text
    assert custom_local_term not in res.anonymized_text
    detected_sources = {m.source for m in res.matches}
    assert {"presidio", "regex", "local_dict"}.issubset(detected_sources), (
        f"3 層検出ソース不足: detected_sources={detected_sources}"
    )

    warnings = recheck_anonymized_text(res.anonymized_text, real_presidio_anonymizer.dictionary)
    assert warnings == []


def test_loader_edge_cases_and_corrupted_files_handled_safely(tmp_path: Path) -> None:
    """空ファイル・未対応拡張子・不正文字コード・破損バイナリに対する安全エラー処理を検証する."""
    # 1. 空 TXT（クラッシュせず空文字として正常抽出）
    empty_txt = tmp_path / "empty.txt"
    empty_txt.write_bytes(b"")
    empty_doc = extract_text_with_info(empty_txt)
    assert empty_doc.text == ""
    assert empty_doc.source_newline == "なし"

    # 2. UTF-8 BOM + CRLF CSV の正規化
    bom_csv = tmp_path / "bom_crlf.csv"
    bom_csv.write_bytes(b"\xef\xbb\xbf" + "氏名,電話\r\n山田太郎,090-1111-2222\r\n".encode("utf-8"))
    csv_doc = extract_text_with_info(bom_csv)
    assert "\r" not in csv_doc.text
    assert "山田太郎\t090-1111-2222" in csv_doc.text
    assert csv_doc.encoding_converted is True
    assert csv_doc.newline_converted is True

    # 3. 未対応拡張子
    unsupported = tmp_path / "payload.bin"
    unsupported.write_bytes(b"\x00\x01\x02")
    with pytest.raises(DocumentLoadError, match="未対応"):
        extract_text_with_info(unsupported)

    # 4. UTF-8/CP932 いずれでも復号できないバイト列（.txt 偽装）
    bad_enc = tmp_path / "invalid_encoding.txt"
    bad_enc.write_bytes(b"\x81\x00\xff\xfe\xfd\x80")
    with pytest.raises(DocumentLoadError, match="文字コード"):
        extract_text_with_info(bad_enc)

    # 5. 破損 XLSX / DOCX / PDF は黙殺せず例外送出
    for broken_name in ("broken.xlsx", "broken.docx", "broken.pdf"):
        broken_file = tmp_path / broken_name
        broken_file.write_bytes(b"NOT_A_VALID_ARCHIVE_OR_PDF_HEADER")
        with pytest.raises(Exception):
            extract_text_with_info(broken_file)


def test_full_e2e_acceptance_workflow_with_real_engine(tmp_path: Path) -> None:
    """初回セットアップ→認証→5形式匿名化(実NER)→修正/隔離/USB出力→監査→辞書移管→BCP復元を通し検証."""
    t0 = now_jst() - timedelta(minutes=5)
    paths = DataPaths(tmp_path / "DATA")
    paths.ensure_dirs()
    policy_path = tmp_path / "plan_policy.json"
    policy_path.write_text(
        json.dumps({"plan": "standard", "audit_retention_days": 1825, "description": "標準プラン"}),
        encoding="utf-8",
    )
    usb = tmp_path / "USB"
    usb.mkdir()

    # 1. 初回管理者登録・一般担当者追加・ログイン・時刻防衛チェック
    auth = AuthStore(paths.audit_db)
    admin = auth.create_initial_admin("admin01", "管理 太郎", "1234", now=t0)
    emp = auth.add_user("emp001", "業務 花子", "operator", "5678", actor_id=admin.operator_id, now=t0)
    login_res = auth.authenticate(emp.operator_id, "5678", now=t0 + timedelta(seconds=10))
    assert login_res.ok is True and login_res.user is not None

    logger = AuditLogger(paths.audit_db, policy_path=policy_path, enforce_clock_guard=True)
    logger.log_event(
        action="LOGIN_OK",
        status="PASS",
        operator_id=emp.operator_id,
        operator_name=emp.display_name,
        operator_role=emp.role,
        timestamp=t0 + timedelta(seconds=10),
    )
    guard = ClockGuard(logger, local_release_info=None)
    assert guard.evaluate(now=t0 + timedelta(seconds=20), usb_mounts=[], record_anomaly=False).ok is True

    # 端末専有の辞書 DB を使う実 Presidio+spaCy エンジン
    term_anonymizer = JapaneseAnonymizer(paths.dictionary_db, use_presidio=True, seed_json_path=LOCAL_DICT_PATH)
    assert term_anonymizer.engine_mode == "presidio+spacy(ja_core_news_md)+regex+dict"

    # 2. 5 形式サンプル一括投入（TXT / CSV / XLSX / DOCX / PDF）
    sample_files = [
        SAMPLE_DIR / "sample_01_consultation.txt",
        SAMPLE_DIR / "sample_02_report.csv",
        SAMPLE_DIR / "sample_03_interview.xlsx",
        SAMPLE_DIR / "sample_04_record.docx",
        SAMPLE_DIR / "sample_05_notice.pdf",
    ]
    for src_sample in sample_files:
        staged_raw = paths.raw / src_sample.name
        shutil.copy2(src_sample, staged_raw)
        outcome = process_raw_file(
            staged_raw,
            term_anonymizer,
            logger,
            paths=paths,
            operator_id=emp.operator_id,
            operator_name=emp.display_name,
            operator_role=emp.role,
        )
        assert outcome.success is True, f"{src_sample.name}: {outcome.error_message}"

    pending = list_pending_reviews(paths=paths)
    assert len(pending) == 5
    for item in pending:
        assert len(str(item["anonymized_text"]).strip()) > 0

    # 3. 1 件を手動修正＋確認保存、1 件を隔離、残り 4 件を USB 出力
    first_id = str(pending[0]["item_id"])
    edited_text = str(pending[0]["anonymized_text"]) + "\n[確認済メモ]\n"
    save_item_review(
        first_id,
        edited_text,
        local_dict_source=term_anonymizer.dictionary,
        paths=paths,
    )
    refreshed_first = next(it for it in list_pending_reviews(paths=paths) if it["item_id"] == first_id)
    assert refreshed_first["manual_edited"] is True
    assert refreshed_first["reviewed"] is True

    quarantine_id = str(pending[-1]["item_id"])
    quarantine_item(
        quarantine_id,
        "E2E隔離テスト",
        logger,
        paths=paths,
        operator_id=emp.operator_id,
        operator_name=emp.display_name,
        operator_role=emp.role,
    )

    export_summary = finalize_and_export_to_usb(
        usb,
        logger,
        local_dict_source=term_anonymizer.dictionary,
        paths=paths,
        operator_id=emp.operator_id,
        operator_name=emp.display_name,
        operator_role=emp.role,
    )
    assert export_summary.exported_count == 4
    out_dir = usb / USB_OUTPUT_DIRNAME
    assert out_dir.is_dir()
    actual_output_hashes: set[str] = set()
    for out_name in export_summary.exported_names:
        out_path = out_dir / out_name
        raw_bytes = out_path.read_bytes()
        assert not raw_bytes.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in raw_bytes
        file_hash = compute_file_sha256(out_path)
        assert len(file_hash) == 64
        actual_output_hashes.add(file_hash)

    export_rows = logger.fetch_recent(20, action="APPROVE_EXPORT")
    assert len(export_rows) == 4
    logged_output_hashes = {str(row["output_sha256"]) for row in export_rows}
    assert actual_output_hashes == logged_output_hashes

    q_count, q_dir = export_quarantined_to_usb_root(usb, paths=paths)
    assert q_count >= 1
    assert q_dir == usb / USB_ERROR_DIRNAME and q_dir.is_dir()

    # 4. 監査ログのハッシュチェーン全件検証＆提出用 CSV・レポート出力
    verify = logger.verify_chain(record_audit=True)
    assert verify.ok is True and verify.tampered_ids == ()
    audit_pkg = logger.export_audit_package(
        usb,
        operator_id=admin.operator_id,
        operator_name=admin.display_name,
        operator_role=admin.role,
    )
    assert audit_pkg.csv_path.is_file()
    assert audit_pkg.report_path.is_file()
    assert audit_pkg.verification.ok is True

    # 5. 地元辞書育成 → 暗号化エクスポート → 別拠点辞書へのマージ取込
    term_anonymizer.dictionary.add_term("LOCAL_ORG", "受入テスト協同組合", added_by=admin.operator_id)
    dict_pass = "Dict-Transfer-Pass-2026!"
    dict_exp = export_dictionary_to_usb(
        term_anonymizer.dictionary,
        usb,
        logger,
        auth,
        scope="user_custom",
        consent_confirmed=True,
        encrypt=True,
        passphrase=dict_pass,
        admin_pin="1234",
        operator_id=admin.operator_id,
        operator_name=admin.display_name,
        operator_role=admin.role,
    )
    assert dict_exp.ok is True and dict_exp.archive_path is not None

    other_paths = DataPaths(tmp_path / "OTHER_SITE")
    other_paths.ensure_dirs()
    other_dict = LocalDictionary(other_paths.dictionary_db, seed_json_path=LOCAL_DICT_PATH)
    other_logger = AuditLogger(other_paths.audit_db, policy_path=policy_path, enforce_clock_guard=False)
    dict_imp = import_custom_dictionary_file(
        other_dict,
        dict_exp.archive_path,
        other_logger,
        passphrase=dict_pass,
        operator_id=admin.operator_id,
        operator_name=admin.display_name,
        operator_role=admin.role,
    )
    assert dict_imp.ok is True
    assert "受入テスト協同組合" in other_dict.categories["LOCAL_ORG"]

    # 6. BCP まるごと暗号化バックアップ → 事前検証 → 代替機へ初期セットアップ復元
    bcp_pass = "Bcp-Acceptance-Key-2026!"
    bcp_exp = create_bcp_backup(
        usb,
        logger,
        auth,
        passphrase=bcp_pass,
        admin_pin="1234",
        operator_id=admin.operator_id,
        operator_name=admin.display_name,
        operator_role=admin.role,
        paths=paths,
        plan_policy_path=policy_path,
        local_dict_path=LOCAL_DICT_PATH,
    )
    assert bcp_exp.ok is True and bcp_exp.archive_path is not None

    insp = inspect_bcp_backup(bcp_exp.archive_path, bcp_pass, local_plan_policy_path=policy_path)
    assert insp.ok is True
    assert insp.verification is not None and insp.verification.ok is True

    rep_paths = DataPaths(tmp_path / "REPLACEMENT_PC")
    rep_policy = tmp_path / "replacement_policy.json"
    rst = restore_bcp_backup(
        bcp_exp.archive_path,
        bcp_pass,
        admin_operator_id=admin.operator_id,
        admin_pin="1234",
        is_initial_setup=True,
        paths=rep_paths,
        plan_policy_path=rep_policy,
        local_dict_path=tmp_path / "rep_local_dict.json",
        local_release_info=None,
    )
    assert rst.ok is True
    assert rst.post_verification is not None and rst.post_verification.ok is True
    assert "受入テスト協同組合" in LocalDictionary(rep_paths.dictionary_db, seed_json_path=None).categories["LOCAL_ORG"]
    assert AuditLogger(rep_paths.audit_db, policy_path=rep_policy, enforce_clock_guard=False).verify_chain(
        record_audit=False
    ).ok is True
