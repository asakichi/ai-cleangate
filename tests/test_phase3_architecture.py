"""Phase 3 アーキテクチャ分割・性能改善・UI/スクリプト堅牢化の回帰検証テスト."""

from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src import audit_clock, audit_log, auth, auth_service, auth_settings, bcp_backup, bcp_sqlite
from src import dictionary, dictionary_service, dictionary_trie, pipeline, priv_helper, usb_source_cleanup
from src.common import format_anonymized_tag
from src.ui import session as ui_session
from src.ui import warning_jump
from src.ui_components import MINIMAL_CSS, MINIMAL_CSS_STYLES_DIR, _safe_css_color

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_audit_log_string_timestamp_normalized_and_clock_anomaly_persisted(tmp_path: Path, make_jst) -> None:
    """文字列 timestamp が JST ISO へ正規化され、CLOCK_ANOMALY 記録後に ClockAnomalyError が送出されること."""
    db_path = tmp_path / "audit.db"
    logger = audit_log.AuditLogger(db_path, enforce_clock_guard=True)

    # UTC 文字列タイムスタンプを JST ISO (+09:00) へ正規化
    t_utc_str = "2026-12-20T01:00:00+00:00"
    logger.log_event(action="SYSTEM_BOOT", status="INFO", timestamp=t_utc_str)
    rows = logger.fetch_recent(5)
    assert rows[0]["timestamp"] == "2026-12-20T10:00:00+09:00"

    # 大きく巻き戻った時刻で書き込むと CLOCK_ANOMALY がトランザクション確定された上で例外送出される
    past_dt = make_jst(2026, 12, 10, 9, 0, 0)
    with pytest.raises(audit_log.ClockAnomalyError):
        logger.log_event(action="ANONYMIZE", status="PASS", timestamp=past_dt)

    after_rows = logger.fetch_recent(5)
    assert any(r["action"] == "CLOCK_ANOMALY" for r in after_rows)
    assert logger.verify_chain(record_audit=False).ok is True
    assert audit_log.detect_clock_anomaly is audit_clock.detect_clock_anomaly


def test_no_production_asserts_in_refactored_core_modules() -> None:
    """アプリ本体（app.py および src 配下全 Python ファイル）に実行時 assert 文が残存していないこと."""
    targets = [PROJECT_ROOT / "app.py", *sorted((PROJECT_ROOT / "src").rglob("*.py"))]
    assert len(targets) >= 40
    for path in targets:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        asserts = [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Assert)]
        assert asserts == [], f"Production assert found in {path.relative_to(PROJECT_ROOT)} at lines {asserts}"


def test_standalone_app_settings_store_initializes_schema(tmp_path: Path) -> None:
    """AppSettingsStore 単体初期化でも app_settings テーブルが作成され読み書きできること."""
    standalone = auth_settings.AppSettingsStore(tmp_path / "standalone_settings.db")
    initial = standalone.get_settings()
    assert initial.idle_timeout_minutes == 3
    updated = standalone.update_settings(idle_timeout_minutes=5, score_threshold=0.6, delete_usb_source=True, actor_id="admin01")
    assert updated.idle_timeout_minutes == 5
    assert updated.score_threshold == 0.6
    assert updated.delete_usb_source is True


def test_auth_settings_and_priv_helper_role_downgrade_returns_response(stores_factory, make_jst) -> None:
    """DB 上で管理者権限が剥奪されたユーザーが保守モード起動を試みても例外漏れせず PrivResponse(ok=False) になること."""
    logger, store = stores_factory(enforce_clock_guard=False)
    assert auth.AppSettings is auth_settings.AppSettings
    assert auth.AppSettingsStore is auth_settings.AppSettingsStore

    # admin01 で AuthUser を取得後、DB 上で operator へ降格された状況を模擬
    stale_admin = store.get_user("admin01")
    assert stale_admin is not None and stale_admin.is_admin
    with store._connect() as conn:
        conn.execute("UPDATE users SET role = 'operator' WHERE operator_id = 'admin01'")

    resp = priv_helper.execute_enter_maintenance(
        admin_pin="1234",
        auth_store=store,
        logger=logger,
        current_user=stale_admin,
        socket_path=Path("/nonexistent/privd.sock"),
    )
    assert resp.ok is False
    assert "管理者アカウント" in resp.message


def test_dictionary_partial_reload_avoids_full_trie_recompile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """除外語句・カスタム種類の変更時に全文 Trie の再コンパイルが走らないこと、および CSV 単一クエリエクスポート."""
    db_path = tmp_path / "dict.db"
    d = dictionary.LocalDictionary(db_path, seed_json_path=None)
    assert d.add_term("LOCAL_FACILITY", "中央公民館", added_by="admin01") is True

    compile_spy = MagicMock(wraps=d._compile_categories)
    monkeypatch.setattr(d, "_compile_categories", compile_spy)

    assert d.add_recheck_exclusion("同様", added_by="admin01") is True
    assert d.disable_recheck_exclusion("同様") is True
    assert d.enable_recheck_exclusion("同様") is True
    d.add_custom_category("病名・疾患名", category_key="LOCAL_DISEASE", short_label="病名", created_by="admin01")
    assert d.disable_custom_category("LOCAL_DISEASE") is True
    assert d.enable_custom_category("LOCAL_DISEASE") is True

    assert compile_spy.call_count == 0

    payload = d.export_terms_payload(scope="all_active")
    rows_direct = d.export_terms_csv_rows(scope="all_active")
    rows_from_payload = d.export_terms_csv_rows(scope="all_active", payload=payload)
    assert rows_direct == rows_from_payload
    assert len(rows_from_payload) == 1 and rows_from_payload[0]["term"] == "中央公民館"


def test_pipeline_and_bcp_facade_reexports_identity() -> None:
    """分割ファサードの再エクスポート同一性を検証."""
    assert pipeline.add_dictionary_term_with_audit is dictionary_service.add_dictionary_term_with_audit
    assert pipeline.disable_dictionary_term_with_audit is dictionary_service.disable_dictionary_term_with_audit
    assert pipeline.enable_dictionary_term_with_audit is dictionary_service.enable_dictionary_term_with_audit
    assert pipeline.add_recheck_exclusion_with_audit is dictionary_service.add_recheck_exclusion_with_audit
    assert pipeline.refresh_pending_recheck_warnings is dictionary_service.refresh_pending_recheck_warnings
    assert pipeline._index_usb_candidate_paths is usb_source_cleanup.index_usb_candidate_paths
    assert pipeline.delete_matching_usb_sources is usb_source_cleanup.delete_matching_usb_sources
    assert bcp_backup._verify_sqlite_integrity is bcp_sqlite.verify_sqlite_integrity
    assert dictionary.build_trie_regex is dictionary_trie.build_trie_regex
    assert callable(auth_service.update_app_settings_with_audit)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("#DBEAFE", "#DBEAFE"),
        ("#fff", "#fff"),
        ("#12345678", "#12345678"),
        (" #1E40AF ", "#1E40AF"),
        ("red;position:fixed", "#FALLBACK"),
        ("#123456;background:url(x)", "#FALLBACK"),
        ("expression(alert(1))", "#FALLBACK"),
        ("", "#FALLBACK"),
        ("javascript:alert(1)", "#FALLBACK"),
    ],
)
def test_safe_css_color_sanitization(raw: str, expected: str) -> None:
    """動的エンティティ配色の CSS インジェクション防御を検証."""
    assert _safe_css_color(raw, "#FALLBACK") == expected


def test_warning_jump_external_js_escaping_and_modular_css() -> None:
    """warning_jump.js 外出し・<!-- / </script> エスケープ・modular CSS インライン展開を検証."""
    assert warning_jump.WARNING_JUMP_JS_PATH.is_file()
    assert format_anonymized_tag("PERSON", 1) == "[PERSON_001]"

    target = warning_jump.WarningJumpTarget(
        index=0,
        rule_name="HONORIFIC",
        matched_text="<!--</script>様",
        message="テスト<!--コメント-->",
        anon_start=0,
        anon_end=14,
        orig_start=0,
        orig_end=14,
    )
    script_html = warning_jump.build_warning_jump_script("item-1", [target], edit_mode=False)
    assert "<script>" in script_html
    assert "__CG_WARN_JUMP_CFG__" not in script_html
    assert "</script>様" not in script_html
    assert "<\\/script>" in script_html
    assert "\\u003c!--" in script_html
    assert "MutationObserver" in script_html

    style_files = sorted(MINIMAL_CSS_STYLES_DIR.glob("*.css"))
    assert len(style_files) == 7
    assert "@import" not in MINIMAL_CSS
    assert 'button[aria-label*="password" i]:focus-visible' in MINIMAL_CSS


def test_session_exclusive_modal_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    """open_exclusive_modal / close_all_modals が排他モーダルと管理者機密キーを安全切替すること."""
    fake_state: dict[str, object] = {
        ui_session.SessionKeys.SHOW_ADMIN_DIALOG: True,
        "maint_admin_pin": "1234",
        "_verified_bcp_passphrase": "secret",
    }
    monkeypatch.setattr(ui_session.st, "session_state", fake_state)

    ui_session.open_exclusive_modal("dict")
    assert fake_state[ui_session.SessionKeys.SHOW_DICT_DIALOG] is True
    assert fake_state[ui_session.SessionKeys.SHOW_ADMIN_DIALOG] is False
    assert fake_state[ui_session.SessionKeys.SHOW_HELP] is False
    assert "maint_admin_pin" not in fake_state
    assert "_verified_bcp_passphrase" not in fake_state

    ui_session.open_exclusive_modal("admin", focus_clock=True)
    assert fake_state[ui_session.SessionKeys.SHOW_ADMIN_DIALOG] is True
    assert fake_state[ui_session.SessionKeys.SHOW_DICT_DIALOG] is False
    assert fake_state[ui_session.SessionKeys.SETTINGS_FOCUS_CLOCK] is True


def test_phase3_script_hardening_invariants() -> None:
    """Step 7 で強化した配布・キオスク・タッチパッド・ブートキー・バンドル各スクリプトの不変条件を検証."""
    install_sh = (PROJECT_ROOT / "cleangate-install.sh").read_text(encoding="utf-8")
    assert "systemctl daemon-reload" in install_sh
    assert "systemctl is-active --quiet cleangate-app.service" in install_sh
    assert "安全のため不正な --app-dir は指定できません" in install_sh

    prep_sh = (PROJECT_ROOT / "scripts" / "kiosk-prep-eval.sh").read_text(encoding="utf-8")
    assert 'elif [ -f /opt/ai-cleangate/app.py ]; then' in prep_sh
    assert "既存の /usr/sbin/policy-rc.d が存在するため上書きをスキップします" in prep_sh

    tp_sh = (PROJECT_ROOT / "scripts" / "fix-touchpad-permanently.sh").read_text(encoding="utf-8")
    assert "set -euo pipefail" in tp_sh
    assert "has_ftcs1000_device" in tp_sh

    bootkey_sh = (PROJECT_ROOT / "scripts" / "cleangate-bootkey.sh").read_text(encoding="utf-8")
    assert "os.fsync(fh.fileno())" in bootkey_sh
    assert "os.replace(tmp_path, crypttab_path)" in bootkey_sh
    assert "既存台帳" in bootkey_sh

    privd_svc = (PROJECT_ROOT / "scripts" / "kiosk" / "cleangate-privd.service").read_text(encoding="utf-8")
    assert "SystemCallArchitectures=native" in privd_svc
    assert "LockPersonality=yes" in privd_svc
    assert "RestrictRealtime=yes" in privd_svc
    assert "ProtectHome=yes" not in privd_svc
    assert "PrivateTmp=yes" not in privd_svc

    bundle_ps1 = (PROJECT_ROOT / "scripts" / "cleangate-bundle.ps1").read_text(encoding="utf-8-sig")
    assert "^[A-Za-z](:[/\\\\]?)?$" in bundle_ps1
    assert "Move-Item -LiteralPath $archiveTmp -Destination $archivePath -Force" in bundle_ps1
