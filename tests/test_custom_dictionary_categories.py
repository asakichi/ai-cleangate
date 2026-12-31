"""隠し機能フラグ（ファイル存在＋JSON フラグ true）によるカスタム辞書カテゴリ管理の検証テスト."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger
from src.auth import AuthStore
from src.config import (
    CUSTOM_DICT_CATEGORIES_DEFAULT_MAX,
    CUSTOM_DICT_CATEGORIES_FLAG_PATH,
    PROJECT_ROOT,
    load_custom_dict_categories_feature,
)
from src.dict_transfer import import_custom_dictionary_file
from src.dictionary import LocalDictionary
from src.pipeline import (
    add_dictionary_category_with_audit,
    add_dictionary_term_with_audit,
    disable_dictionary_category_with_audit,
    enable_dictionary_category_with_audit,
)
from src.ui.helpers import build_dict_category_options, format_dict_category_label
from src.ui_components import render_highlighted_original, render_legend_chips


def test_hidden_flag_double_guard_conditions(tmp_path: Path) -> None:
    """ファイル存在と JSON 内 allow_custom_dictionary_categories=true の二重条件を厳格検証."""
    flag_file = tmp_path / ".custom_dict_categories"

    # 1. ファイル未存在 → False
    assert load_custom_dict_categories_feature(flag_file) == (False, CUSTOM_DICT_CATEGORIES_DEFAULT_MAX)

    # 2. 空ファイル（0バイト）→ False
    flag_file.write_text("", encoding="utf-8")
    assert load_custom_dict_categories_feature(flag_file) == (False, CUSTOM_DICT_CATEGORIES_DEFAULT_MAX)

    # 3. JSON 破損 → False
    flag_file.write_text("{broken json", encoding="utf-8")
    assert load_custom_dict_categories_feature(flag_file) == (False, CUSTOM_DICT_CATEGORIES_DEFAULT_MAX)

    # 4. フラグが false / 文字列 "true" / 整数 1 / キー欠落 → いずれも False
    for payload in (
        {"allow_custom_dictionary_categories": False},
        {"allow_custom_dictionary_categories": "true"},
        {"allow_custom_dictionary_categories": 1},
        {"other_key": True},
        ["not", "a", "dict"],
    ):
        flag_file.write_text(json.dumps(payload), encoding="utf-8")
        assert load_custom_dict_categories_feature(flag_file) == (False, CUSTOM_DICT_CATEGORIES_DEFAULT_MAX)

    # 5. ファイル存在 ＋ boolean true → True（既定上限 12）
    flag_file.write_text(json.dumps({"allow_custom_dictionary_categories": True}), encoding="utf-8")
    assert load_custom_dict_categories_feature(flag_file) == (True, CUSTOM_DICT_CATEGORIES_DEFAULT_MAX)

    # 6. max_categories 指定時（有効範囲は採用、範囲外・bool は既定へフォールバック）
    flag_file.write_text(
        json.dumps({"allow_custom_dictionary_categories": True, "max_categories": 5}),
        encoding="utf-8",
    )
    assert load_custom_dict_categories_feature(flag_file) == (True, 5)

    flag_file.write_text(
        json.dumps({"allow_custom_dictionary_categories": True, "max_categories": True}),
        encoding="utf-8",
    )
    assert load_custom_dict_categories_feature(flag_file) == (True, CUSTOM_DICT_CATEGORIES_DEFAULT_MAX)

    # 7. 開発リポジトリでの管理状態および cleangate-install.sh のオプション制御を検証
    if (PROJECT_ROOT / ".git").exists():
        assert CUSTOM_DICT_CATEGORIES_FLAG_PATH.is_file()
        raw_cfg = CUSTOM_DICT_CATEGORIES_FLAG_PATH.read_bytes()
        assert not raw_cfg.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in raw_cfg
        assert load_custom_dict_categories_feature(CUSTOM_DICT_CATEGORIES_FLAG_PATH) == (
            True,
            CUSTOM_DICT_CATEGORIES_DEFAULT_MAX,
        )
        gitignore_text = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
        assert "config/.custom_dict_categories" not in gitignore_text

        bundle_text = (PROJECT_ROOT / "scripts" / "cleangate-bundle.ps1").read_text(encoding="utf-8-sig")
        assert '"config/.custom_dict_categories"' in bundle_text
        assert '"tests/test_custom_dictionary_categories.py"' in bundle_text

    install_sh = PROJECT_ROOT / "cleangate-install.sh"
    assert install_sh.is_file()
    raw_sh = install_sh.read_bytes()
    assert not raw_sh.startswith(b"\xef\xbb\xbf"), "cleangate-install.sh must not have UTF-8 BOM"
    assert b"\r\n" not in raw_sh, "cleangate-install.sh must use LF line endings"
    sh_text = raw_sh.decode("utf-8")
    assert 'CUSTOM_CATEGORIES_MODE="keep"' in sh_text
    assert "--with-custom-categories" in sh_text
    assert "--without-custom-categories" in sh_text
    assert "-h|--help)" in sh_text
    assert "show_usage" in sh_text
    assert "選択できるオプション:" in sh_text
    assert 'CUSTOM_CAT_DST="$APP_DIR/config/.custom_dict_categories"' in sh_text
    assert 'echo "  Custom Categories : $CUSTOM_CATEGORIES_STATUS"' in sh_text
    assert "有効化しました" in sh_text
    assert "無効化しました" in sh_text


def test_custom_categories_admin_guard_lifecycle_and_anonymize(tmp_path: Path) -> None:
    """管理者・フラグ二重ガード、自動採番・バリデーション・匿名化・ハイライト・無効化・再有効化・監査ログを検証."""
    audit_db = tmp_path / "audit.db"
    dict_db = tmp_path / "dictionary.db"
    flag_file = tmp_path / ".custom_dict_categories"

    auth_store = AuthStore(audit_db)
    auth_store.add_user("admin01", "管理 太郎", "admin", "1234", actor_id="SYSTEM")
    auth_store.add_user("emp001", "業務 花子", "operator", "5678", actor_id="admin01")
    admin_user = auth_store.get_user("admin01")
    op_user = auth_store.get_user("emp001")
    assert admin_user is not None and op_user is not None

    logger = AuditLogger(audit_db, enforce_clock_guard=False)
    anon = JapaneseAnonymizer(dict_db, use_presidio=False, seed_json_path=None)

    # フラグ未配置時は管理者でも拒否
    with pytest.raises(PermissionError):
        add_dictionary_category_with_audit(
            anon.dictionary,
            "病名・疾患名",
            logger,
            auth_store=auth_store,
            flag_path=flag_file,
            operator=admin_user.to_context(),
        )

    # フラグ有効化（上限 2 でテスト）
    flag_file.write_text(
        json.dumps({"allow_custom_dictionary_categories": True, "max_categories": 2}),
        encoding="utf-8",
    )

    # 一般ユーザーはフラグ有効でも拒否
    with pytest.raises(PermissionError):
        add_dictionary_category_with_audit(
            anon.dictionary,
            "病名・疾患名",
            logger,
            auth_store=auth_store,
            flag_path=flag_file,
            operator=op_user.to_context(),
        )

    # 管理者が明示タグ名付きで追加
    cat1 = add_dictionary_category_with_audit(
        anon.dictionary,
        "病名・疾患名",
        logger,
        category_key="local_disease",
        short_label="病名",
        auth_store=auth_store,
        flag_path=flag_file,
        operator=admin_user.to_context(),
    )
    assert cat1.category_key == "LOCAL_DISEASE"
    assert cat1.display_label == "病名・疾患名"
    assert cat1.short_label == "病名"

    # 管理者がタグ名省略で追加 → CUSTOM_01 自動採番・短ラベル先頭4文字
    cat2 = add_dictionary_category_with_audit(
        anon.dictionary,
        "契約物件名",
        logger,
        auth_store=auth_store,
        flag_path=flag_file,
        operator=admin_user.to_context(),
    )
    assert cat2.category_key == "CUSTOM_01"
    assert cat2.short_label == "契約物件"

    # 上限 2 件に達しているため 3 件目は拒否
    with pytest.raises(ValueError, match="上限"):
        add_dictionary_category_with_audit(
            anon.dictionary,
            "口座番号",
            logger,
            auth_store=auth_store,
            flag_path=flag_file,
            operator=admin_user.to_context(),
        )

    # 予約キー・重複表示名・標準カテゴリ無効化は拒否
    with pytest.raises(ValueError):
        anon.dictionary.add_custom_category("別名", category_key="PERSON", max_categories=10)
    with pytest.raises(ValueError):
        anon.dictionary.add_custom_category("病名・疾患名", max_categories=10)
    with pytest.raises(ValueError):
        disable_dictionary_category_with_audit(
            anon.dictionary,
            "LOCAL_FACILITY",
            logger,
            auth_store=auth_store,
            flag_path=flag_file,
            operator=admin_user.to_context(),
        )

    # カスタムカテゴリへ語句登録 → 匿名化・ハイライト・凡例チップに反映
    assert (
        add_dictionary_term_with_audit(
            anon.dictionary,
            "LOCAL_DISEASE",
            "特殊症候群X",
            logger,
            operator=admin_user.to_context(),
        )
        is True
    )
    res = anon.anonymize("患者は特殊症候群Xと診断された。")
    assert "[LOCAL_DISEASE_001]" in res.anonymized_text
    styles = anon.dictionary.entity_style_map()
    hl = render_highlighted_original(
        res.original_text,
        [{"start": m.start, "end": m.end, "entity_type": m.entity_type} for m in res.matches],
        extra_entity_styles=styles,
    )
    legend = render_legend_chips(res.entity_counts, extra_entity_styles=styles)
    assert "病名" in hl and cat1.bg_color in hl
    assert "病名 × 1" in legend

    # 論理無効化 → 追加選択肢から外れるがラベル表示・既存語句の匿名化は維持
    assert (
        disable_dictionary_category_with_audit(
            anon.dictionary,
            "LOCAL_DISEASE",
            logger,
            auth_store=auth_store,
            flag_path=flag_file,
            operator=admin_user.to_context(),
        )
        is True
    )
    active_keys = [c.category_key for c in anon.dictionary.list_custom_categories()]
    inactive_keys = {c.category_key for c in anon.dictionary.custom_categories.values() if not c.is_active}
    add_opts = build_dict_category_options(
        list(anon.dictionary.categories.keys()),
        active_custom_categories=active_keys,
        inactive_custom_categories=inactive_keys,
    )
    assert "LOCAL_DISEASE" not in add_opts
    assert "CUSTOM_01" in add_opts
    assert format_dict_category_label("LOCAL_DISEASE", anon.dictionary.custom_categories) == "病名・疾患名"
    assert "[LOCAL_DISEASE_001]" in anon.anonymize("特殊症候群X").anonymized_text

    # 再有効化で復活
    assert (
        enable_dictionary_category_with_audit(
            anon.dictionary,
            "LOCAL_DISEASE",
            logger,
            auth_store=auth_store,
            flag_path=flag_file,
            operator=admin_user.to_context(),
        )
        is True
    )
    assert any(c.category_key == "LOCAL_DISEASE" for c in anon.dictionary.list_custom_categories())

    # 監査ログに記録されハッシュチェーン改ざんゼロ
    verify = logger.verify_chain(record_audit=False)
    assert verify.ok is True
    actions = {row["action"] for row in logger.fetch_recent(20)}
    assert {"DICT_CATEGORY_ADD", "DICT_CATEGORY_DISABLE"}.issubset(actions)


def test_custom_categories_export_and_import_preserves_metadata(tmp_path: Path) -> None:
    """他拠点エクスポート JSON 経由でカスタムカテゴリ定義（日本語名・配色）が非破壊復元されることを検証."""
    src_db = tmp_path / "src_dict.db"
    dst_db = tmp_path / "dst_dict.db"
    audit_db = tmp_path / "audit.db"

    src_dict = LocalDictionary(src_db, seed_json_path=None)
    src_dict.add_custom_category("管理物件名", category_key="LOCAL_PROPERTY", short_label="物件", created_by="admin01")
    src_dict.add_term("LOCAL_PROPERTY", "サンライズ宝塚301", added_by="admin01")

    export_payload = src_dict.export_terms_payload(scope="user_custom")
    assert any(m["category_key"] == "LOCAL_PROPERTY" for m in export_payload["category_metadata"])

    export_file = tmp_path / "exported_dict.json"
    export_file.write_text(json.dumps(export_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    auth_store = AuthStore(audit_db)
    auth_store.add_user("admin01", "管理 太郎", "admin", "1234", actor_id="SYSTEM")
    logger = AuditLogger(audit_db, enforce_clock_guard=False)
    dst_dict = LocalDictionary(dst_db, seed_json_path=None)

    imp_res = import_custom_dictionary_file(
        dst_dict,
        export_file,
        logger,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        auth_store=auth_store,
    )
    assert imp_res.ok is True
    assert "LOCAL_PROPERTY" in dst_dict.custom_categories
    assert dst_dict.custom_categories["LOCAL_PROPERTY"].display_label == "管理物件名"
    assert dst_dict.custom_categories["LOCAL_PROPERTY"].short_label == "物件"
    assert "サンライズ宝塚301" in dst_dict.categories.get("LOCAL_PROPERTY", [])
