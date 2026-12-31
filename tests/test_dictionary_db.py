"""育成辞書 SQLite (DATA/db/dictionary.db) コア機能のユニット・統合テスト."""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

import pytest

from src.anonymizer import JapaneseAnonymizer
from src.config import LOCAL_DICT_PATH, DataPaths
from src.dictionary import (
    LocalDictionary,
    build_flat_regex,
    build_trie_regex,
    compute_normalized_dictionary_sha256,
    compute_normalized_recheck_exclusions_sha256,
    validate_recheck_exclusion_term,
)
from src.rechecker import recheck_anonymized_text


def test_sqlite_initial_seed_migration_is_idempotent_and_non_destructive(tmp_path: Path) -> None:
    """初回起動時の local_dictionary.json 自動シード移行と再起動後の冪等性・元 JSON 非破壊を検証."""
    seed_json = tmp_path / "seed.json"
    seed_payload = {
        "description": "初期テスト辞書",
        "categories": {
            "LOCAL_FACILITY": ["宝塚市役所", "逆瀬川駅", "逆瀬川駅"],
            "LOCAL_AREA": ["宝塚市", "仁川"],
        },
    }
    seed_text = json.dumps(seed_payload, ensure_ascii=False, indent=2)
    seed_json.write_text(seed_text, encoding="utf-8")

    paths = DataPaths(tmp_path / "DATA")
    paths.ensure_dirs()
    assert paths.db_dir.is_dir()

    ld = LocalDictionary(paths.dictionary_db, seed_json_path=seed_json)
    assert ld.is_sqlite is True
    assert paths.dictionary_db.is_file()
    assert set(ld.categories["LOCAL_FACILITY"]) == {"宝塚市役所", "逆瀬川駅"}
    assert set(ld.categories["LOCAL_AREA"]) == {"宝塚市", "仁川"}

    # 全語句が vendor_master / initial_seed / SYSTEM として登録されていること
    terms = ld.list_terms(include_inactive=True)
    assert len(terms) == 4
    assert all(t["source"] == "vendor_master" for t in terms)
    assert all(t["pack_id"] == "initial_seed" for t in terms)
    assert all(t["added_by"] == "SYSTEM" for t in terms)

    # initial_seed パック履歴が記録されていること
    packs = ld.list_packs()
    assert len(packs) == 1
    assert packs[0]["pack_id"] == "initial_seed"
    assert packs[0]["added_count"] == 4
    assert packs[0]["skipped_count"] == 1

    # 元のシード JSON は一切変更・削除されていないこと
    assert seed_json.read_text(encoding="utf-8") == seed_text

    # 全語句を論理無効化した後に再オープンしても、initial_seed が再シード復活しないこと
    for t in terms:
        assert ld.disable_term(t["category"], t["term"], operator_id="admin01") is True
    reopened = LocalDictionary(paths.dictionary_db, seed_json_path=seed_json)
    assert reopened.categories == {}
    assert len(reopened.list_terms(include_inactive=True)) == 4


def test_normalized_dictionary_sha256_invariants(tmp_path: Path) -> None:
    """VACUUM・note編集・無効行追加でハッシュ不変、有効語句変更で変化、JSON/SQLite一致を検証."""
    seed_json = tmp_path / "seed.json"
    seed_json.write_text(
        json.dumps(
            {
                "description": "hash test",
                "categories": {
                    "LOCAL_AREA": ["宝塚市", "伊丹市"],
                    "LOCAL_FACILITY": ["逆瀬川駅"],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    ld_json = LocalDictionary(seed_json)
    ld_db = LocalDictionary(tmp_path / "dictionary.db", seed_json_path=seed_json)

    # JSON モードと SQLite モードで有効語句集合が同じなら完全に同一の SHA-256
    assert ld_db.dictionary_sha256 == ld_json.dictionary_sha256
    assert len(ld_db.dictionary_sha256) == 64

    base_hash = ld_db.dictionary_sha256

    # note の更新や VACUUM を実行してもハッシュは変わらない
    with closing(sqlite3.connect(str(ld_db.path))) as conn:
        conn.execute("UPDATE dictionary_terms SET note = '運用メモ追記' WHERE term = '宝塚市'")
        conn.commit()
        conn.execute("VACUUM")
    ld_db.reload()
    assert ld_db.dictionary_sha256 == base_hash

    # 無効行を追加してもハッシュは変わらない
    assert ld_db.add_term("LOCAL_ORG", "テスト団体", added_by="op01") is True
    added_hash = ld_db.dictionary_sha256
    assert added_hash != base_hash

    assert ld_db.disable_term("LOCAL_ORG", "テスト団体", operator_id="op01") is True
    assert ld_db.dictionary_sha256 == base_hash

    # 再有効化で元ハッシュへ決定論的に一致
    assert ld_db.enable_term("LOCAL_ORG", "テスト団体", operator_id="op01") is True
    assert ld_db.dictionary_sha256 == added_hash

    # 直接算出関数との一致確認
    expected = compute_normalized_dictionary_sha256(
        [("LOCAL_AREA", "伊丹市"), ("LOCAL_AREA", "宝塚市"), ("LOCAL_FACILITY", "逆瀬川駅"), ("LOCAL_ORG", "テスト団体")]
    )
    assert ld_db.dictionary_sha256 == expected


def test_add_disable_reenable_preserves_source(tmp_path: Path) -> None:
    """マスタ語句の論理無効化 ➔ 再追加による再有効化時に source='vendor_master' が維持されること."""
    db_path = tmp_path / "dictionary.db"
    ld = LocalDictionary(db_path, seed_json_path=LOCAL_DICT_PATH)

    assert "宝塚市役所" in ld.categories["LOCAL_FACILITY"]
    assert ld.disable_term("LOCAL_FACILITY", "宝塚市役所", operator_id="op01") is True
    assert "宝塚市役所" not in ld.categories.get("LOCAL_FACILITY", [])
    assert ld.compiled_patterns()["LOCAL_FACILITY"].search("宝塚市役所へ行く") is None

    # 再追加で再有効化（source='vendor_master' は維持）
    assert ld.add_term("LOCAL_FACILITY", "宝塚市役所", added_by="op02", note="再有効化") is True
    assert "宝塚市役所" in ld.categories["LOCAL_FACILITY"]
    row = [r for r in ld.list_terms() if r["term"] == "宝塚市役所"][0]
    assert row["source"] == "vendor_master"
    assert row["pack_id"] == "initial_seed"
    assert row["note"] == "再有効化"

    # 重複追加は False
    assert ld.add_term("LOCAL_FACILITY", "宝塚市役所", added_by="op02") is False
    assert ld.add_term("LOCAL_FACILITY", "   ", added_by="op02") is False


def test_update_pack_import_is_non_destructive_and_verifies_sha256(tmp_path: Path) -> None:
    """更新辞書パック取込時、顧客育成語句と論理無効化語句を100%保護し、改ざんパックを拒否すること."""
    db_path = tmp_path / "dictionary.db"
    ld = LocalDictionary(db_path, seed_json_path=LOCAL_DICT_PATH)

    # 顧客育成語句を追加 & 既存マスタ語句を1件無効化（誤検出除外設定）
    assert ld.add_term("LOCAL_ORG", "独自取引先株式会社", added_by="op01") is True
    assert ld.disable_term("LOCAL_AREA", "山本", operator_id="op01") is True

    pack_payload = {
        "pack_id": "master_202612",
        "pack_name": "2026年12月 月次更新辞書",
        "pack_type": "vendor_master",
        "version": "2026.12",
        "categories": {
            "LOCAL_ORG": ["独自取引先株式会社", "兵庫県立病院機構"],  # 前者は user_custom、後者は新規
            "LOCAL_AREA": ["山本", "中山観音"],  # 前者は is_active=0（復活禁止）、後者は新規
            "LOCAL_FACILITY": ["宝塚市役所"],  # 既存アクティブ
        },
    }
    pack_file = tmp_path / "master_202612.json"
    raw = json.dumps(pack_payload, ensure_ascii=False, indent=2).encode("utf-8")
    pack_file.write_bytes(raw)
    sha_hex = hashlib.sha256(raw).hexdigest()
    sha_file = tmp_path / "master_202612.json.sha256"
    sha_file.write_text(f"{sha_hex}  master_202612.json\n", encoding="utf-8")

    # 正常取込
    res = ld.import_dictionary_pack(pack_file, imported_by="admin01")
    assert res.pack_id == "master_202612"
    assert res.added_count == 2
    assert res.skipped_count == 3
    assert res.file_sha256 == sha_hex

    # 顧客育成語句の source='user_custom' が上書きされていないこと
    custom_row = [r for r in ld.list_terms(include_inactive=True) if r["term"] == "独自取引先株式会社"][0]
    assert custom_row["source"] == "user_custom"
    assert custom_row["added_by"] == "op01"

    # 無効化済み「山本」が復活していないこと
    disabled_row = [r for r in ld.list_terms(include_inactive=True) if r["term"] == "山本"][0]
    assert disabled_row["is_active"] == 0
    assert "山本" not in ld.categories.get("LOCAL_AREA", [])

    # 新規語句が有効化されていること
    assert "兵庫県立病院機構" in ld.categories["LOCAL_ORG"]
    assert "中山観音" in ld.categories["LOCAL_AREA"]

    # .sha256 改ざん時は例外で拒否されること
    sha_file.write_text("0" * 64 + "  master_202612.json\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        ld.import_dictionary_pack(pack_file, imported_by="admin01")


def test_custom_import_and_export_roundtrip(tmp_path: Path) -> None:
    """他拠点展開エクスポート（user_custom / all_active）と非破壊マージインポートの往復を検証."""
    db_src = LocalDictionary(tmp_path / "src_dict.db", seed_json_path=LOCAL_DICT_PATH)
    assert db_src.add_term("LOCAL_FACILITY", "〇〇診療所", added_by="admin_a") is True
    assert db_src.add_term("LOCAL_ORG", "地域福祉法人テスト", added_by="admin_a") is True

    custom_payload = db_src.export_terms_payload(scope="user_custom")
    assert custom_payload["term_count"] == 2
    assert custom_payload["categories"] == {
        "LOCAL_FACILITY": ["〇〇診療所"],
        "LOCAL_ORG": ["地域福祉法人テスト"],
    }
    csv_rows = db_src.export_terms_csv_rows(scope="user_custom")
    assert len(csv_rows) == 2
    assert set(csv_rows[0].keys()) == {"category", "term", "source", "is_active", "added_by", "updated_at"}

    # 別拠点 DB へ非破壊マージ
    db_dst = LocalDictionary(tmp_path / "dst_dict.db", seed_json_path=LOCAL_DICT_PATH)
    assert db_dst.add_term("LOCAL_FACILITY", "〇〇診療所", added_by="admin_b") is True  # 既に登録済み
    import_res = db_dst.import_custom_terms(custom_payload["categories"], imported_by="admin_b")
    assert import_res.added_count == 1
    assert import_res.skipped_count == 1
    assert "地域福祉法人テスト" in db_dst.categories["LOCAL_ORG"]


def test_trie_regex_matches_flat_regex_including_metacharacters_and_prefixes() -> None:
    """Trie 最適化正規表現が接頭辞包含・正規表現メタ文字を含め従来方式と完全一致することを検証."""
    terms = [
        "宝塚",
        "宝塚市",
        "宝塚市役所",
        "宝塚NPOセンター",
        "A+B(テスト)",
        "C.D[1]-E^F$G\\H",
        "あ",
        "あい",
        "あう",
        "あえ",
        "あお",
    ]
    flat = build_flat_regex(terms)
    trie = build_trie_regex(terms)

    sample = (
        "ここは宝塚市役所と宝塚市と宝塚と宝塚NPOセンター。"
        "記号語句: A+B(テスト) / C.D[1]-E^F$G\\H / あい・あう・あ・あお。"
    )
    flat_spans = [(m.start(), m.end(), m.group(0)) for m in flat.finditer(sample)]
    trie_spans = [(m.start(), m.end(), m.group(0)) for m in trie.finditer(sample)]
    assert trie_spans == flat_spans
    assert [s[2] for s in trie_spans] == [
        "宝塚市役所",
        "宝塚市",
        "宝塚",
        "宝塚NPOセンター",
        "A+B(テスト)",
        "C.D[1]-E^F$G\\H",
        "あい",
        "あう",
        "あ",
        "あお",
    ]


def test_anonymizer_and_rechecker_with_sqlite_dictionary(tmp_path: Path) -> None:
    """JapaneseAnonymizer / recheck_anonymized_text が SQLite 辞書で一貫動作することを検証."""
    db_path = tmp_path / "dictionary.db"
    engine = JapaneseAnonymizer(db_path, use_presidio=False, seed_json_path=LOCAL_DICT_PATH)
    assert engine.dictionary.is_sqlite is True
    assert len(engine.dictionary_sha256) == 64

    engine.dictionary.add_term("LOCAL_FACILITY", "さくら介護センター", added_by="op01")
    res = engine.anonymize("さくら介護センター（宝塚市役所近く）へ連絡: 090-1234-5678")
    assert "さくら介護センター" not in res.anonymized_text
    assert "宝塚市役所" not in res.anonymized_text
    assert recheck_anonymized_text(res.anonymized_text, engine.dictionary) == []

    # 論理無効化した語句は検出対象から即座に外れること
    engine.dictionary.disable_term("LOCAL_FACILITY", "さくら介護センター", operator_id="op01")
    res2 = engine.anonymize("さくら介護センターへ連絡")
    assert "さくら介護センター" in res2.anonymized_text


def test_recheck_exclusions_crud_validation_and_sha256_isolation(tmp_path: Path) -> None:
    """敬称チェック誤検出の除外リストの永続化・バリデーション・既存 dictionary_sha256 不変性を検証."""
    db_path = tmp_path / "dictionary.db"
    ld = LocalDictionary(db_path, seed_json_path=LOCAL_DICT_PATH)
    base_dict_sha = ld.dictionary_sha256
    empty_excl_sha = compute_normalized_recheck_exclusions_sha256(())
    assert ld.recheck_exclusion_terms == frozenset()
    assert ld.recheck_exclusions_sha256 == empty_excl_sha

    # 1. 不正語句のバリデーション拒否（1文字・制御文字・メール・数字記号・非敬称・先頭ひらがな含む語）
    for invalid in ("", "   ", "様", "氏", "同\n様", "test@example.jp", "090-1234-5678", "123456789012", "宝塚市役所"):
        with pytest.raises(ValueError):
            validate_recheck_exclusion_term(invalid)
    with pytest.raises(ValueError, match="客様"):
        validate_recheck_exclusion_term("お客様")
    with pytest.raises(ValueError, match="担当者様"):
        validate_recheck_exclusion_term("ご担当者様")

    # 2. 正常追加・重複拒否・論理無効化・再有効化（dictionary_sha256 は一切変化しないこと）
    assert ld.add_recheck_exclusion(" 同様 ", added_by="admin01") is True
    assert ld.add_recheck_exclusion("同様", added_by="admin01") is False
    assert ld.recheck_exclusion_terms == frozenset({"同様"})
    assert ld.dictionary_sha256 == base_dict_sha
    added_excl_sha = ld.recheck_exclusions_sha256
    assert added_excl_sha == compute_normalized_recheck_exclusions_sha256(["同様"])
    assert added_excl_sha != empty_excl_sha

    # 再オープン後も永続保持されること
    reopened = LocalDictionary(db_path, seed_json_path=LOCAL_DICT_PATH)
    assert reopened.recheck_exclusion_terms == frozenset({"同様"})
    assert reopened.recheck_exclusions_sha256 == added_excl_sha

    # 論理無効化 → アクティブ集合から外れ、include_inactive=True でのみ残存
    assert ld.disable_recheck_exclusion("同様", operator_id="admin01") is True
    assert ld.disable_recheck_exclusion("同様", operator_id="admin01") is False
    assert ld.recheck_exclusion_terms == frozenset()
    assert ld.recheck_exclusions_sha256 == empty_excl_sha
    assert ld.dictionary_sha256 == base_dict_sha
    all_rows = ld.list_recheck_exclusions(include_inactive=True)
    assert len(all_rows) == 1 and all_rows[0]["term"] == "同様" and all_rows[0]["is_active"] == 0

    # enable_recheck_exclusion および add_recheck_exclusion の双方で再有効化できること
    assert ld.enable_recheck_exclusion("同様", operator_id="admin01") is True
    assert ld.enable_recheck_exclusion("同様", operator_id="admin01") is False
    assert ld.recheck_exclusion_terms == frozenset({"同様"})
    assert ld.recheck_exclusions_sha256 == added_excl_sha

    assert ld.disable_recheck_exclusion("同様", operator_id="admin01") is True
    assert ld.add_recheck_exclusion("同様", added_by="admin02", note="再登録") is True
    row = ld.list_recheck_exclusions()[0]
    assert row["added_by"] == "admin02" and row["note"] == "再登録"

    # 3. JSON 互換モードでは読み取り空集合・書き込みは RuntimeError で安全保護
    ld_json = LocalDictionary(LOCAL_DICT_PATH)
    assert ld_json.recheck_exclusion_terms == frozenset()
    assert ld_json.list_recheck_exclusions() == []
    with pytest.raises(RuntimeError):
        ld_json.add_recheck_exclusion("同様")
