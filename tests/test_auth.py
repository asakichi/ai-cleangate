"""Step A 認証・担当者管理・無操作自動ロック・別担当者破棄ガード・権限分離テスト."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3

import pytest

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger
from src.auth import (
    LOCKOUT_SECONDS,
    MAX_FAILED_ATTEMPTS,
    AuthStore,
    has_permission,
    hash_pin,
    is_session_idle_expired,
    validate_pin,
    verify_pin_hash,
)
from src.config import LOCAL_DICT_PATH, DataPaths
from src.dictionary import LocalDictionary
from src.pipeline import (
    add_dictionary_term_with_audit,
    disable_dictionary_term_with_audit,
    discard_pending_items,
    find_other_pending_owner,
    ingest_uploaded_file,
    list_pending_reviews,
)
from src.common import JST
from src.ui_components import (
    render_auth_hero,
    render_minimal_brand,
    render_operator_pill,
    render_pending_owner_guard_card,
    render_role_comparison_html,
)


def test_initial_admin_setup_and_pin_hashing(tmp_path: Path) -> None:
    """初期管理者作成・重複セットアップ拒否・PIN形式検証・ソルト付きハッシュ非平文保存."""
    db_path = tmp_path / "DATA" / "db" / "audit.db"
    store = AuthStore(db_path)

    assert store.has_any_active_admin() is False

    # 不正な PIN・予約 ID は拒否される
    for bad_pin in ("123", "1234567", "abcd", "12a4", "１２３４", ""):
        with pytest.raises(ValueError):
            validate_pin(bad_pin)
    with pytest.raises(ValueError):
        store.create_initial_admin("SYSTEM", "予約名", "1234")

    # 初期管理者作成
    admin = store.create_initial_admin("admin01", "管理 太郎", "2468")
    assert admin.operator_id == "admin01"
    assert admin.role == "admin"
    assert admin.is_admin is True
    assert store.has_any_active_admin() is True

    # 2 回目の初期セットアップは拒否
    with pytest.raises(ValueError):
        store.create_initial_admin("admin02", "別管理者", "1357")

    # 同じ PIN でもユーザーごとにソルト・ハッシュが異なり、平文 PIN が DB に残らない
    op = store.add_user("emp001", "担当 花子", "operator", "2468", actor_id="admin01")
    assert op.role == "operator"
    assert op.is_admin is False

    with closing(sqlite3.connect(str(db_path))) as conn:
        rows = conn.execute("SELECT operator_id, pin_salt, pin_hash FROM users ORDER BY operator_id").fetchall()
    assert len(rows) == 2
    assert rows[0][1] != rows[1][1]
    assert rows[0][2] != rows[1][2]
    for _, salt, phash in rows:
        assert "2468" not in salt
        assert "2468" not in phash
        assert verify_pin_hash("2468", salt, phash) is True
        assert verify_pin_hash("9999", salt, phash) is False

    # hash_pin 直接検証
    s1, h1 = hash_pin("012345")
    assert verify_pin_hash("012345", s1, h1) is True
    assert verify_pin_hash("012346", s1, h1) is False


def test_user_and_terminal_lockout_five_failures_60_seconds(tmp_path: Path) -> None:
    """同一担当者・端末全体それぞれの連続 5 回失敗 ➔ 60 秒ロック ➔ 解除後復帰を検証."""
    db_path = tmp_path / "audit.db"
    store = AuthStore(db_path)
    t0 = datetime(2026, 12, 25, 10, 0, 0, tzinfo=JST)

    store.create_initial_admin("admin01", "管理 太郎", "1111", now=t0)
    store.add_user("emp001", "担当 A", "operator", "2222", actor_id="admin01", now=t0)
    store.add_user("emp002", "担当 B", "operator", "3333", actor_id="admin01", now=t0)

    # 1. 同一ユーザーで 4 回失敗はまだロックされない
    for i in range(MAX_FAILED_ATTEMPTS - 1):
        res = store.authenticate("emp001", "9999", now=t0 + timedelta(seconds=i))
        assert res.ok is False
        assert res.locked_remaining_seconds == 0
        assert res.lockout_triggered is False

    # 5 回目で 60 秒ロック発動
    t_lock = t0 + timedelta(seconds=10)
    res5 = store.authenticate("emp001", "9999", now=t_lock)
    assert res5.ok is False
    assert res5.lockout_triggered is True
    assert res5.locked_remaining_seconds == LOCKOUT_SECONDS

    # 59 秒後は正しい PIN でもロック拒否
    res_still = store.authenticate("emp001", "2222", now=t_lock + timedelta(seconds=59))
    assert res_still.ok is False
    assert res_still.locked_remaining_seconds >= 1

    # 61 秒後は正しい PIN で認証成功し、失敗回数が 0 へリセット
    res_ok = store.authenticate("emp001", "2222", now=t_lock + timedelta(seconds=61))
    assert res_ok.ok is True
    assert res_ok.user is not None
    assert res_ok.user.failed_attempts == 0

    # 2. 別ユーザーを跨いで端末全体で合計 5 回失敗しても 60 秒ロック発動
    t2 = t_lock + timedelta(minutes=5)
    for idx, uid in enumerate(("emp001", "emp002", "admin01", "emp001")):
        r = store.authenticate(uid, "0000", now=t2 + timedelta(seconds=idx))
        assert r.ok is False
        assert r.lockout_triggered is False

    r_term_lock = store.authenticate("emp002", "0000", now=t2 + timedelta(seconds=10))
    assert r_term_lock.ok is False
    assert r_term_lock.lockout_triggered is True
    assert r_term_lock.locked_remaining_seconds == LOCKOUT_SECONDS
    assert store.get_terminal_lock_remaining(now=t2 + timedelta(seconds=20)) == 50

    # 端末ロック中は別ユーザー（admin01）の正しい PIN でもブロック
    r_blocked_other = store.authenticate("admin01", "1111", now=t2 + timedelta(seconds=30))
    assert r_blocked_other.ok is False
    assert r_blocked_other.locked_remaining_seconds > 0

    # 60 秒経過後は再認証成功（verify_pin も同一ルールで動作）
    r_after = store.verify_pin("admin01", "1111", now=t2 + timedelta(seconds=71))
    assert r_after.ok is True


def test_logical_disable_last_admin_guard_and_pin_reset(tmp_path: Path) -> None:
    """担当者論理無効化・最後の有効管理者保護・自己無効化保護・PIN リセットを検証."""
    store = AuthStore(tmp_path / "audit.db")
    store.create_initial_admin("admin01", "管理 一郎", "1234")
    store.add_user("emp001", "一般 太郎", "operator", "5678", actor_id="admin01")

    # 自分自身は無効化できない
    with pytest.raises(ValueError):
        store.disable_user("admin01", actor_id="admin01")

    # システム経由でも最後の有効管理者は無効化できない
    with pytest.raises(ValueError):
        store.disable_user("admin01", actor_id="SYSTEM")

    # 2 人目の管理者を追加すれば 1 人目の管理者は無効化可能（論理無効化でレコード自体は保持）
    store.add_user("admin02", "管理 二郎", "admin", "4321", actor_id="admin01")
    disabled_admin = store.disable_user("admin01", actor_id="admin02")
    assert disabled_admin.is_active is False
    assert store.get_user("admin01") is not None
    assert "admin01" not in [u.operator_id for u in store.list_active_users()]
    assert "admin01" in [u.operator_id for u in store.list_all_users()]

    # 無効化されたユーザーは正しい PIN でもログイン不可・PIN リセット不可
    assert store.authenticate("admin01", "1234").ok is False
    with pytest.raises(ValueError):
        store.reset_pin("admin01", "9999", actor_id="admin02")

    # 残る 1 名の管理者 admin02 は無効化不可
    with pytest.raises(ValueError):
        store.disable_user("admin02", actor_id="SYSTEM")

    # PIN リセットで新 PIN 認証成功・旧 PIN 拒否・失敗回数クリア
    store.authenticate("emp001", "0000")
    store.authenticate("emp001", "0000")
    reset_u = store.reset_pin("emp001", "8888", actor_id="admin02")
    assert reset_u.failed_attempts == 0
    assert store.authenticate("emp001", "5678").ok is False
    assert store.authenticate("emp001", "8888").ok is True


def test_settings_persistence_idle_timeout_and_role_permissions(tmp_path: Path) -> None:
    """管理者設定永続化・無操作タイムアウト判定・ロール別権限マトリクスを検証."""
    db_path = tmp_path / "audit.db"
    store = AuthStore(db_path)

    # 既定値（3 分 / 0.5 / False）
    s0 = store.get_settings()
    assert s0.idle_timeout_minutes == 3
    assert s0.score_threshold == 0.5
    assert s0.delete_usb_source is False

    # 範囲外は拒否
    with pytest.raises(ValueError):
        store.update_settings(idle_timeout_minutes=0)
    with pytest.raises(ValueError):
        store.update_settings(idle_timeout_minutes=11)
    with pytest.raises(ValueError):
        store.update_settings(score_threshold=0.05)

    # 正常更新 ➔ 新規インスタンスで永続化確認
    store.update_settings(
        idle_timeout_minutes=5,
        score_threshold=0.35,
        delete_usb_source=True,
        actor_id="admin01",
    )
    reloaded = AuthStore(db_path).get_settings()
    assert reloaded.idle_timeout_minutes == 5
    assert reloaded.score_threshold == 0.35
    assert reloaded.delete_usb_source is True

    # 無操作タイムアウト境界値テスト
    assert is_session_idle_expired(1000.0, 3, now_ts=1179.9) is False
    assert is_session_idle_expired(1000.0, 3, now_ts=1180.0) is True
    assert is_session_idle_expired(1000.0, 10, now_ts=1599.0) is False
    assert is_session_idle_expired(1000.0, 10, now_ts=1600.0) is True

    # ロール別権限分離（audit_and_auth_spec.md §3）
    assert has_permission("operator", "anonymize") is True
    assert has_permission("operator", "edit_dictionary") is True
    assert has_permission("operator", "manage_users") is False
    assert has_permission("operator", "manage_settings") is False
    assert has_permission("operator", "view_audit_logs") is False

    assert has_permission("admin", "edit_dictionary") is True
    assert has_permission("admin", "manage_users") is True
    assert has_permission("admin", "manage_settings") is True
    assert has_permission("admin", "view_audit_logs") is True

    # 監査ログの削除・編集はいかなるロールにも一切許可しない
    for role in ("operator", "admin", "system", ""):
        assert has_permission(role, "delete_audit_logs") is False
        assert has_permission(role, "edit_audit_logs") is False


def test_other_operator_pending_guard_and_discard_audit_log(tmp_path: Path) -> None:
    """自動ロック後に別担当者がログインした際の未保存作業検出・破棄ログ記録を検証."""
    paths = DataPaths(tmp_path / "LOCAL_DATA")
    paths.ensure_dirs()
    assert paths.audit_db == paths.db_dir / "audit.db"

    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    logger = AuditLogger(paths.audit_db)

    # emp001 がファイルを投入して確認待ち状態のまま自動ロック
    out = ingest_uploaded_file(
        "相談票.txt",
        "相談者: 佐藤さん 電話: 090-1234-5678".encode("utf-8"),
        engine,
        logger,
        paths=paths,
        operator_id="emp001",
        operator_name="山田 太郎",
        operator_role="operator",
    )
    assert out.success

    # 同一担当者 emp001 が再ログインした場合はそのまま再開可能
    assert find_other_pending_owner("emp001", paths) is None

    # 別担当者 emp002 がログインした場合は前担当者（emp001）を検出してブロック
    other = find_other_pending_owner("emp002", paths)
    assert other == ("emp001", "山田 太郎")

    # 別担当者が明示破棄を選択 ➔ ファイル消去＋DISCARD監査ログ記録
    discarded = discard_pending_items(
        paths,
        logger=logger,
        operator_id="emp002",
        operator_name="鈴木 花子",
        operator_role="operator",
        reason="other_operator_discard:emp001",
    )
    assert discarded == 1
    assert list_pending_reviews(paths) == []

    logs = logger.fetch_recent(10)
    discard_logs = [row for row in logs if row["action"] == "DISCARD"]
    assert len(discard_logs) == 1
    assert discard_logs[0]["operator_id"] == "emp002"
    assert discard_logs[0]["operator_name"] == "鈴木 花子"
    assert "prev_owner=emp001" in discard_logs[0]["note"]
    assert "相談票.txt" in discard_logs[0]["filename"]

    # ANONYMIZE ログにも投入担当者が記録されていること
    anon_logs = [row for row in logs if row["action"] == "ANONYMIZE"]
    assert len(anon_logs) == 1
    assert anon_logs[0]["operator_id"] == "emp001"
    assert anon_logs[0]["operator_name"] == "山田 太郎"


def test_auth_ui_components_xss_escape_and_no_jargon() -> None:
    """認証・ガード UI コンポーネントの XSS エスケープと禁止用語非露出を検証."""
    brand_html = render_minimal_brand(
        is_isolated=True,
        operator_name="<管理太郎>",
        operator_role="admin",
    )
    assert "&lt;管理太郎&gt;" in brand_html
    assert "<管理太郎>" not in brand_html
    assert "管理者" in brand_html
    assert "エアギャップ" not in brand_html

    op_brand_html = render_minimal_brand(
        is_isolated=True,
        operator_name="<一般花子>",
        operator_role="operator",
    )
    assert "&lt;一般花子&gt;" in op_brand_html
    assert "<一般花子>" not in op_brand_html
    assert "一般ユーザー" in op_brand_html
    assert "cg-role-tag-operator" in op_brand_html
    assert "エアギャップ" not in op_brand_html

    role_table_html = render_role_comparison_html(highlight_role="operator")
    assert "一般ユーザー" in role_table_html
    assert "管理者" in role_table_html
    assert "cg-role-col-active" in role_table_html
    assert "監査ログの削除・編集は管理者を含め誰にも許可されていません" in role_table_html
    assert "エアギャップ" not in role_table_html

    pill_html = render_operator_pill("<一般花子>", "operator")
    assert "&lt;一般花子&gt;" in pill_html
    assert "一般ユーザー" in pill_html
    assert "cg-role-tag-operator" in pill_html
    assert render_operator_pill("", "admin") == ""

    hero_html = render_auth_hero("担当者ログイン<1>", "PIN入力")
    assert "&lt;1&gt;" in hero_html
    assert "エアギャップ" not in hero_html

    guard_html = render_pending_owner_guard_card(
        prev_owner_name="<前担当>",
        prev_owner_id="emp001",
        pending_count=2,
        filenames=["<secret>.txt", "memo.docx"],
    )
    assert "&lt;前担当&gt;" in guard_html
    assert "&lt;secret&gt;.txt" in guard_html
    assert "エアギャップ" not in guard_html


def test_dictionary_add_and_delete_audit_log_never_stores_plaintext_term(tmp_path: Path) -> None:
    """辞書追加・削除（DICT_ADD / DICT_DELETE）が語句本文を平文保存せずカテゴリとハッシュのみ記録することを検証."""
    paths = DataPaths(tmp_path / "LOCAL_DATA")
    paths.ensure_dirs()
    dictionary = LocalDictionary(paths.dictionary_db, seed_json_path=LOCAL_DICT_PATH)
    logger = AuditLogger(paths.audit_db)

    secret_term = "極秘職員_宝塚太郎"
    before_sha = dictionary.dictionary_sha256

    # 語句追加 ➔ DICT_ADD 記録（操作者・カテゴリ・件数・変更後ハッシュあり／語句本文なし）
    assert (
        add_dictionary_term_with_audit(
            dictionary,
            "LOCAL_ORG",
            secret_term,
            logger,
            operator_id="emp001",
            operator_name="山田 太郎",
            operator_role="operator",
        )
        is True
    )
    after_add_sha = dictionary.dictionary_sha256
    assert after_add_sha != before_sha

    # 重複追加は False となり、余分な監査ログも増えない
    assert (
        add_dictionary_term_with_audit(
            dictionary,
            "LOCAL_ORG",
            secret_term,
            logger,
            operator_id="emp001",
            operator_name="山田 太郎",
            operator_role="operator",
        )
        is False
    )

    # 語句削除（論理無効化）➔ DICT_DELETE 記録（ハッシュ復帰・語句本文なし）
    assert (
        disable_dictionary_term_with_audit(
            dictionary,
            "LOCAL_ORG",
            secret_term,
            logger,
            operator_id="emp001",
            operator_name="山田 太郎",
            operator_role="operator",
        )
        is True
    )
    after_del_sha = dictionary.dictionary_sha256
    assert after_del_sha == before_sha

    logs = logger.fetch_recent(10)
    dict_logs = [row for row in logs if row["action"] in {"DICT_ADD", "DICT_DELETE"}]
    assert [row["action"] for row in dict_logs] == ["DICT_DELETE", "DICT_ADD"]

    for row in dict_logs:
        assert row["operator_id"] == "emp001"
        assert row["operator_name"] == "山田 太郎"
        assert row["operator_role"] == "operator"
        assert "category=LOCAL_ORG" in row["note"]
        assert "count=1" in row["note"]
        assert "dictionary_sha256=" in row["note"]
        for val in row.values():
            assert secret_term not in str(val)

    add_row = next(r for r in dict_logs if r["action"] == "DICT_ADD")
    del_row = next(r for r in dict_logs if r["action"] == "DICT_DELETE")
    assert after_add_sha in add_row["note"]
    assert after_del_sha in del_row["note"]
