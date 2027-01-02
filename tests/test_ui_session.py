"""src/ui/session.py の単体テスト（セッション初期化・ドラフト保護・タイムアウト・機密破棄・フラッシュ通知）."""

from __future__ import annotations

from pathlib import Path
import time
import types
from typing import Any

import pytest

from src.auth import AppSettings
from src.config import DataPaths
from src.pipeline import load_item_draft
import src.ui.session as session_mod


def _make_fake_streamlit(
    state: dict[str, Any] | None = None,
    *,
    with_rerun_scope: bool = True,
    with_dialog_on_dismiss: bool = True,
):
    sess = {} if state is None else state
    calls: dict[str, list[Any]] = {
        "rerun": [],
        "success": [],
        "warning": [],
        "info": [],
        "error": [],
        "cache_clear": [],
    }

    if with_rerun_scope:
        def _rerun(scope: str = "app") -> None:
            calls["rerun"].append(scope)
    else:
        def _rerun() -> None:
            calls["rerun"].append("legacy")

    if with_dialog_on_dismiss:
        def _dialog(title: str, *, width: str = "small", on_dismiss=None):
            return title
    else:
        def _dialog(title: str, *, width: str = "small"):
            return title

    fake_cache = types.SimpleNamespace(clear=lambda: calls["cache_clear"].append(True))
    fake_st = types.SimpleNamespace(
        session_state=sess,
        rerun=_rerun,
        dialog=_dialog,
        cache_resource=fake_cache,
        success=lambda m: calls["success"].append(str(m)),
        warning=lambda m: calls["warning"].append(str(m)),
        info=lambda m: calls["info"].append(str(m)),
        error=lambda m: calls["error"].append(str(m)),
    )
    return fake_st, calls


def test_init_session_defaults_and_flash_lifecycle(monkeypatch: pytest.MonkeyPatch) -> None:
    """既定キー初期化とスコープ付きフラッシュ通知の 4 レベル表示・1 回消費を検証."""
    fake_st, calls = _make_fake_streamlit()
    monkeypatch.setattr(session_mod, "st", fake_st)

    session_mod.init_session_defaults()
    assert fake_st.session_state["uploader_nonce"] == 0
    assert fake_st.session_state["list_filter_mode"] == "all"
    assert fake_st.session_state["auth_user"] is None
    assert fake_st.session_state["show_admin_dialog"] is False

    # 既存値を上書きしないこと
    fake_st.session_state["uploader_nonce"] = 7
    session_mod.init_session_defaults()
    assert fake_st.session_state["uploader_nonce"] == 7

    # 4 レベル（success/warning/info/error）すべて表示後に自動消費されること
    for level in ("success", "warning", "info", "error"):
        session_mod.set_flash("scope_a", level, f"msg-{level}")
        assert session_mod.render_flash("scope_a") is True
        assert session_mod.render_flash("scope_a") is False
        assert calls[level] == [f"msg-{level}"]

    # 空スコープ・空メッセージは無視されること
    session_mod.set_flash("", "success", "ignored")
    session_mod.set_flash("scope_b", "success", "")
    assert session_mod.render_flash("scope_b") is False


def test_persist_active_detail_draft_and_close_dialogs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stores_factory,
) -> None:
    """詳細編集中のドラフト退避と各種ダイアログ閉鎖・機密破棄を検証."""
    _, auth = stores_factory(tmp_path)
    admin = auth.get_user("admin01")
    assert admin is not None

    paths = DataPaths(tmp_path / "DATA")
    paths.ensure_dirs()
    monkeypatch.setattr(
        session_mod,
        "save_item_draft",
        lambda item_id, text, op_id: __import__("src.pipeline", fromlist=["save_item_draft"]).save_item_draft(
            item_id, text, op_id, paths=paths
        ),
    )

    fake_st, _ = _make_fake_streamlit(
        {
            "auth_user": admin,
            "active_detail_id": "doc_001",
            "edit_doc_001": "手動修正中の本文",
            "list_filter_mode": "warn",
            "show_help": True,
            "show_dict_dialog": True,
            "show_admin_dialog": True,
            "settings_focus_clock": True,
            "settings_focus_bcp": True,
            "maint_admin_pin": "1234",
            "maint_confirm_chk": True,
            "_verified_bcp_passphrase": "SecretBcpPassword!",
            "_verified_bcp_path": "/usb/b.cgbackup",
            "bcp_inspect_result": object(),
            "clock_adj_hour": 15,
            "bootkey_reminder_dismissed": False,
            "bootkey_still_inserted_warn": True,
        }
    )
    monkeypatch.setattr(session_mod, "st", fake_st)

    # close_detail_dialog がドラフトを永続化しつつ選択状態をクリアすること
    session_mod.close_detail_dialog()
    assert load_item_draft("doc_001", admin.operator_id, paths=paths) == "手動修正中の本文"
    assert fake_st.session_state["active_detail_id"] is None
    assert fake_st.session_state["list_filter_mode"] == "all"

    # close_help / close_dict / close_bootkey_reminder / close_admin
    session_mod.close_help_dialog()
    assert fake_st.session_state["show_help"] is False
    session_mod.close_dict_dialog()
    assert fake_st.session_state["show_dict_dialog"] is False
    session_mod.close_bootkey_reminder_dialog()
    assert fake_st.session_state["bootkey_reminder_dismissed"] is True
    assert fake_st.session_state["bootkey_still_inserted_warn"] is False

    session_mod.close_admin_dialog()
    assert fake_st.session_state["show_admin_dialog"] is False
    assert fake_st.session_state["settings_focus_clock"] is False
    assert fake_st.session_state["settings_focus_bcp"] is False
    for secret_key in ("maint_admin_pin", "maint_confirm_chk", "_verified_bcp_passphrase", "clock_adj_hour"):
        assert secret_key not in fake_st.session_state


def test_validate_active_session_idle_timeout_disabled_user_and_refresh(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stores_factory,
) -> None:
    """validate_active_session の未ログイン・正常延長・無操作自動ロック・アカウント無効化強制ロックを検証."""
    logger, auth = stores_factory(tmp_path, enforce_clock_guard=False)
    admin = auth.get_user("admin01")
    emp = auth.get_user("emp001")
    assert admin is not None and emp is not None
    settings = AppSettings(idle_timeout_minutes=3)

    fake_st, calls = _make_fake_streamlit({"auth_user": None})
    monkeypatch.setattr(session_mod, "st", fake_st)

    # 1. 未ログイン時は (None, False)
    assert session_mod.validate_active_session(auth, logger, settings) == (None, False)

    # 2. アクティブかつ期限内なら最新ユーザーへ更新し last_activity_ts を延長
    old_ts = time.time() - 30.0
    fake_st.session_state["auth_user"] = emp
    fake_st.session_state["last_activity_ts"] = old_ts
    user_ok, locked = session_mod.validate_active_session(auth, logger, settings)
    assert locked is False and user_ok is not None and user_ok.operator_id == "emp001"
    assert fake_st.session_state["last_activity_ts"] >= old_ts

    # 3. 無操作タイムアウト超過時はドラフト退避＋AUTO_LOCK 監査記録＋セッションクリア＋再選択ID保持
    persisted: list[bool] = []
    monkeypatch.setattr(session_mod, "persist_active_detail_draft", lambda: persisted.append(True))
    fake_st.session_state["last_activity_ts"] = time.time() - 600.0
    user_exp, locked_exp = session_mod.validate_active_session(auth, logger, settings)
    assert user_exp is None and locked_exp is True
    assert persisted == [True]
    assert fake_st.session_state["auth_user"] is None
    assert fake_st.session_state["preselected_login_user_id"] == "emp001"
    assert any(r["action"] == "AUTO_LOCK" for r in logger.fetch_recent(10))
    assert calls["rerun"]

    # 4. DB 上で無効化されたアカウントは即強制ログアウト
    auth.disable_user("emp001", actor_id="admin01")
    fake_st.session_state["auth_user"] = emp
    fake_st.session_state["last_activity_ts"] = time.time()
    user_dis, locked_dis = session_mod.validate_active_session(auth, logger, settings)
    assert user_dis is None and locked_dis is True
    assert "無効化" in str(fake_st.session_state.get("auth_notice", ""))


def test_reset_runtime_after_bcp_restore_and_dialog_kwargs(monkeypatch: pytest.MonkeyPatch) -> None:
    """BCP 復元後のランタイム全キャッシュ破棄と Streamlit バージョン差吸収ヘルパーを検証."""
    fake_st, calls = _make_fake_streamlit({"auth_user": object(), "edit_x": "dirty"})
    monkeypatch.setattr(session_mod, "st", fake_st)
    session_mod.mark_anonymizer_warmed()
    assert session_mod.is_anonymizer_warmed() is True

    session_mod.reset_runtime_after_bcp_restore(notice="復元完了")
    assert session_mod.is_anonymizer_warmed() is False
    assert calls["cache_clear"] == [True]
    assert fake_st.session_state["auth_user"] is None
    assert "edit_x" not in fake_st.session_state
    assert fake_st.session_state["auth_notice"] == "復元完了"

    cb = lambda: None  # noqa: E731
    kw_new = session_mod.dialog_kwargs(cb)
    assert kw_new == {"width": "large", "on_dismiss": cb}

    fake_st_old, calls_old = _make_fake_streamlit(with_rerun_scope=False, with_dialog_on_dismiss=False)
    monkeypatch.setattr(session_mod, "st", fake_st_old)
    assert session_mod.dialog_kwargs(cb) == {"width": "large"}
    session_mod.rerun_app()
    assert calls_old["rerun"] == ["legacy"]
