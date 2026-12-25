"""Step C: オフライン時刻防衛（異常検知・30日点検・時刻校正・多層ブロック・ロックアウト耐性）の単体テスト."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import (
    CLOCK_UNTRUSTED_MARKER,
    JST,
    AuditLogger,
    ClockAnomalyError,
    PlanPolicy,
)
from src.auth import AuthStore
from src.clock_guard import (
    ClockGuard,
    find_release_floor,
    format_delta_human,
    parse_release_info_built_at,
    requires_adjust_reason,
)
from src.config import DataPaths
from src.dictionary import LocalDictionary
from src.pipeline import (
    add_dictionary_term_with_audit,
    discard_pending_items,
    finalize_and_export_to_usb,
    ingest_uploaded_file,
)
from src.ui_components import (
    render_clock_anomaly_banner,
    render_clock_reminder_banner,
    render_clock_status_card,
)


def _jst(year: int, month: int, day: int, hour: int = 9, minute: int = 0, second: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=JST)


def _setup_stores(tmp_path: Path, *, enforce_clock_guard: bool = True) -> tuple[AuditLogger, AuthStore]:
    db_path = tmp_path / "DATA" / "db" / "audit.db"
    logger = AuditLogger(db_path, enforce_clock_guard=enforce_clock_guard)
    auth = AuthStore(db_path)
    t0 = _jst(2026, 12, 1, 9, 0, 0)
    auth.create_initial_admin("admin01", "管理 太郎", "1234", now=t0)
    auth.add_user("emp001", "一般 花子", "operator", "5678", actor_id="admin01", now=t0)
    return logger, auth


def test_normal_clock_and_empty_db(tmp_path: Path) -> None:
    logger, _ = _setup_stores(tmp_path)
    guard = ClockGuard(logger, local_release_info=None)

    st_empty = guard.evaluate(now=_jst(2026, 12, 1, 9, 0, 0), usb_mounts=[])
    assert st_empty.ok is True
    assert st_empty.anomaly_kind == ""
    assert st_empty.reminder_due is False

    logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="a.txt",
        operator_id="emp001",
        operator_name="一般 花子",
        operator_role="operator",
        timestamp=_jst(2026, 12, 1, 10, 0, 0),
    )
    st_ok = guard.evaluate(now=_jst(2026, 12, 1, 10, 5, 0), usb_mounts=[])
    assert st_ok.ok is True
    assert st_ok.trusted_latest == _jst(2026, 12, 1, 10, 0, 0)


def test_rollback_detection_deduplication_and_time_check_blocked(tmp_path: Path) -> None:
    logger, _ = _setup_stores(tmp_path)
    guard = ClockGuard(logger, local_release_info=None)

    logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="doc.txt",
        operator_id="emp001",
        operator_name="一般 花子",
        operator_role="operator",
        timestamp=_jst(2026, 12, 25, 14, 0, 0),
    )

    # CMOS 電池切れによる 1970 年リセット
    t_dead = _jst(1970, 1, 1, 9, 0, 0)
    st1 = guard.evaluate(now=t_dead, usb_mounts=[], record_anomaly=True)
    assert st1.ok is False
    assert st1.anomaly_kind == "rollback"
    assert st1.can_resolve_by_time_check is False

    # 連続評価しても同一エピソードの CLOCK_ANOMALY は 1 件のみ（重複抑止）
    st2 = guard.evaluate(now=t_dead + timedelta(seconds=5), usb_mounts=[], record_anomaly=True)
    assert st2.ok is False
    anomalies = logger.fetch_recent(50, action="CLOCK_ANOMALY")
    assert len(anomalies) == 1
    assert anomalies[0]["status"] == "BLOCKED"

    # 巻き戻しは TIME_CHECK では解除不可
    with pytest.raises(ValueError, match="時刻校正"):
        guard.record_time_check(
            operator_id="admin01",
            operator_name="管理 太郎",
            operator_role="admin",
            now=t_dead,
            usb_mounts=[],
        )


def test_future_jump_persists_across_login_and_resolves_by_time_check(tmp_path: Path) -> None:
    logger, _ = _setup_stores(tmp_path)
    guard = ClockGuard(logger, local_release_info=None)

    t0 = _jst(2026, 12, 1, 10, 0, 0)
    logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="doc.txt",
        operator_id="emp001",
        operator_name="一般 花子",
        operator_role="operator",
        timestamp=t0,
    )

    # ちょうど 30 日後はまだ正常（リマインドのみ対象）
    st_30d = guard.evaluate(now=t0 + timedelta(days=30), usb_mounts=[])
    assert st_30d.ok is True
    assert st_30d.reminder_due is True

    # 30 日 + 1 秒で未来飛び異常を検知
    t_jump = t0 + timedelta(days=35)
    st_jump = guard.evaluate(now=t_jump, usb_mounts=[], record_anomaly=True)
    assert st_jump.ok is False
    assert st_jump.anomaly_kind == "future_jump"
    assert st_jump.can_resolve_by_time_check is True

    # 異常中に管理者がログイン（LOGIN_OK）しても clock_untrusted=1 が付与され、異常が消えないこと
    logger.log_event(
        action="LOGIN_OK",
        status="PASS",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        timestamp=t_jump,
    )
    login_rows = logger.fetch_recent(10, action="LOGIN_OK")
    assert CLOCK_UNTRUSTED_MARKER in login_rows[0]["note"]

    st_still_jump = guard.evaluate(now=t_jump + timedelta(seconds=10), usb_mounts=[])
    assert st_still_jump.ok is False
    assert st_still_jump.anomaly_kind == "future_jump"

    # 一般担当者は TIME_CHECK 実行不可
    with pytest.raises(PermissionError):
        guard.record_time_check(
            operator_id="emp001",
            operator_name="一般 花子",
            operator_role="operator",
            now=t_jump,
            usb_mounts=[],
        )

    # 管理者が長期休業明けとして TIME_CHECK 承認 → ブロック解除＆リマインド解消
    guard.record_time_check(
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        note="年末年始の長期休業明け確認",
        now=t_jump + timedelta(seconds=20),
        usb_mounts=[],
    )
    st_after = guard.evaluate(now=t_jump + timedelta(seconds=30), usb_mounts=[])
    assert st_after.ok is True
    assert st_after.reminder_due is False
    assert st_after.last_check_or_adjust_action == "TIME_CHECK"


def test_release_info_floor_usb_and_local_copy(tmp_path: Path) -> None:
    logger, _ = _setup_stores(tmp_path)
    usb_dir = tmp_path / "usb_drive"
    (usb_dir / "UPDATE").mkdir(parents=True)
    usb_info = usb_dir / "UPDATE" / "RELEASE_INFO.txt"
    usb_info.write_text(
        "AI CleanGate Release Archive Info\n"
        "==================================\n"
        "Built At : 2026-12-25 14:17:14 +09:00\n"
        "Mode     : standard\n",
        encoding="utf-8",
    )

    local_info = tmp_path / "RELEASE_INFO.txt"
    local_info.write_text(
        "Built At : 2026-12-20 09:00:00 +09:00\n",
        encoding="utf-8",
    )

    assert parse_release_info_built_at(usb_info) == _jst(2026, 12, 25, 14, 17, 14)

    # USB とローカル両方ある場合は新しい方（USB）が優先される
    floor_both = find_release_floor(usb_mounts=[usb_dir], local_release_info=local_info)
    assert floor_both is not None
    assert floor_both.source_kind == "usb"
    assert floor_both.built_at == _jst(2026, 12, 25, 14, 17, 14)

    # USB 抜去後でもローカル控えにより初回空 DB で電池切れを検知できる（案A②）
    guard = ClockGuard(logger, local_release_info=local_info)
    st_local_fail = guard.evaluate(now=_jst(2026, 12, 19, 23, 59, 59), usb_mounts=[])
    assert st_local_fail.ok is False
    assert st_local_fail.anomaly_kind == "release_floor"
    assert st_local_fail.can_resolve_by_time_check is False

    # 作成日時以降であれば正常
    st_ok = guard.evaluate(now=_jst(2026, 12, 26, 9, 0, 0), usb_mounts=[usb_dir])
    assert st_ok.ok is True


def test_time_adjust_reauth_reason_rules_and_micro_rollback(tmp_path: Path) -> None:
    logger, auth = _setup_stores(tmp_path)
    calls: list[str] = []

    def fake_helper_ok(target_str: str) -> tuple[bool, str]:
        calls.append(target_str)
        return True, f"OK: set to {target_str}"

    local_info = tmp_path / "RELEASE_INFO.txt"
    local_info.write_text("Built At : 2026-12-01 08:00:00 +09:00\n", encoding="utf-8")

    guard = ClockGuard(logger, local_release_info=local_info, helper_executor=fake_helper_ok)

    t_fast = _jst(2026, 12, 25, 14, 5, 0)
    logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="a.txt",
        operator_id="emp001",
        operator_name="一般 花子",
        operator_role="operator",
        timestamp=t_fast,
    )

    # 1. 一般担当者は拒否
    with pytest.raises(PermissionError):
        guard.adjust_system_clock(
            target_dt=_jst(2026, 12, 25, 14, 4, 30),
            admin_pin="5678",
            auth_store=auth,
            operator_id="emp001",
            operator_name="一般 花子",
            operator_role="operator",
            now=t_fast,
            usb_mounts=[],
        )
    assert calls == []

    # 2. 管理者 PIN 再認証失敗（案A①）→ ヘルパー未実行＆LOGIN_FAIL 記録
    bad_pin = guard.adjust_system_clock(
        target_dt=_jst(2026, 12, 25, 14, 4, 30),
        admin_pin="9999",
        auth_store=auth,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        now=t_fast,
        usb_mounts=[],
    )
    assert bad_pin.ok is False
    assert bad_pin.auth_failed is True
    assert calls == []
    assert len(logger.fetch_recent(10, action="LOGIN_FAIL")) == 1

    # 3. 1 分超の巻き戻し（-120秒）は理由未入力だと拒否（案A③）
    assert requires_adjust_reason(-30) is False
    assert requires_adjust_reason(-60) is False
    assert requires_adjust_reason(-61) is True
    assert requires_adjust_reason(86400) is False
    assert requires_adjust_reason(86401) is True

    missing_reason = guard.adjust_system_clock(
        target_dt=_jst(2026, 12, 25, 14, 3, 0),
        admin_pin="1234",
        auth_store=auth,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        reason="",
        now=t_fast,
        usb_mounts=[],
    )
    assert missing_reason.ok is False
    assert "理由" in missing_reason.message
    assert calls == []

    # 4. リリース下限より過去への設定は拒否
    before_floor = guard.adjust_system_clock(
        target_dt=_jst(2026, 11, 30, 12, 0, 0),
        admin_pin="1234",
        auth_store=auth,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        reason="誤入力テスト",
        now=t_fast,
        usb_mounts=[],
    )
    assert before_floor.ok is False
    assert "配布パッケージ作成日時" in before_floor.message
    assert calls == []

    # 5. 微小戻し（-30秒）は理由なしでも成功し、直後の評価で誤ロックしないこと
    ok_micro = guard.adjust_system_clock(
        target_dt=_jst(2026, 12, 25, 14, 4, 30),
        admin_pin="1234",
        auth_store=auth,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        now=t_fast,
        usb_mounts=[],
    )
    assert ok_micro.ok is True
    assert ok_micro.delta_seconds == -30
    assert calls == ["2026-12-25 14:04:30"]

    st_after_micro = guard.evaluate(now=_jst(2026, 12, 25, 14, 4, 31), usb_mounts=[])
    assert st_after_micro.ok is True
    assert st_after_micro.trusted_latest == _jst(2026, 12, 25, 14, 4, 30)

    # 6. 大幅な戻し（-5分）も理由ありなら成功し、監査ログに before/after/delta_sec/reason が残る
    ok_reason = guard.adjust_system_clock(
        target_dt=_jst(2026, 12, 25, 13, 59, 30),
        admin_pin="1234",
        auth_store=auth,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        reason="RTC進みズレ補正",
        now=_jst(2026, 12, 25, 14, 4, 30),
        usb_mounts=[],
    )
    assert ok_reason.ok is True
    assert ok_reason.delta_seconds == -300
    adj_rows = logger.fetch_recent(5, action="TIME_ADJUST")
    assert "delta_sec=-300" in adj_rows[0]["note"]
    assert "reason=RTC進みズレ補正" in adj_rows[0]["note"]
    assert guard.evaluate(now=_jst(2026, 12, 25, 13, 59, 35), usb_mounts=[]).ok is True


def test_failed_time_adjust_does_not_clear_anomaly_and_recovery_preserves_chain(tmp_path: Path) -> None:
    logger, auth = _setup_stores(tmp_path)
    t_normal = _jst(2026, 12, 25, 14, 0, 0)
    logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="x.txt",
        operator_id="emp001",
        operator_name="一般 花子",
        operator_role="operator",
        timestamp=t_normal,
    )

    t_dead = _jst(1970, 1, 1, 9, 0, 0)
    guard_fail = ClockGuard(
        logger,
        local_release_info=None,
        helper_executor=lambda _: (False, "sudoers 未設定"),
    )
    assert guard_fail.evaluate(now=t_dead, usb_mounts=[]).ok is False

    # ヘルパー失敗時は ERROR を記録するが異常ブロックは解除されない
    res_fail = guard_fail.adjust_system_clock(
        target_dt=_jst(2026, 12, 25, 14, 30, 0),
        admin_pin="1234",
        auth_store=auth,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        reason="電池交換後復旧",
        now=t_dead,
        usb_mounts=[],
    )
    assert res_fail.ok is False
    assert guard_fail.evaluate(now=t_dead + timedelta(seconds=10), usb_mounts=[]).ok is False

    # 正常ヘルパーで復旧後、ハッシュチェーン検証 PASS かつ USB レポートに CLOCK_ANOMALY / TIME_ADJUST が計上される
    guard_ok = ClockGuard(
        logger,
        local_release_info=None,
        helper_executor=lambda _: (True, "OK"),
    )
    t_recovered = _jst(2026, 12, 25, 14, 30, 0)
    res_ok = guard_ok.adjust_system_clock(
        target_dt=t_recovered,
        admin_pin="1234",
        auth_store=auth,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        reason="電池交換後復旧",
        now=t_dead,
        usb_mounts=[],
    )
    assert res_ok.ok is True
    assert guard_ok.evaluate(now=t_recovered + timedelta(seconds=5), usb_mounts=[]).ok is True

    verify = logger.verify_chain(record_audit=False)
    assert verify.ok is True
    assert verify.tampered_ids == ()

    usb_out = tmp_path / "usb_export"
    usb_out.mkdir()
    exp = logger.export_audit_package(
        usb_out,
        operator_id="admin01",
        operator_name="管理 太郎",
        now=t_recovered + timedelta(seconds=10),
    )
    report_txt = exp.report_path.read_text(encoding="utf-8")
    assert "PASS: 改ざん検知 0 件" in report_txt
    assert "CLOCK_ANOMALY（時刻異常）件数 : 1 件" in report_txt
    assert "TIME_ADJUST（時刻校正）件数   : 2 件" in report_txt


def test_pre_write_and_pipeline_block_on_clock_anomaly(tmp_path: Path) -> None:
    db_path = tmp_path / "DATA" / "db" / "audit.db"
    paths = DataPaths(tmp_path / "DATA")
    paths.ensure_dirs()
    logger = AuditLogger(db_path, enforce_clock_guard=True)

    # 未来の信頼ログを入れて「現在の OS 時刻が巻き戻っている」状態を再現
    future_ts = datetime.now(JST) + timedelta(days=2)
    logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="prev.txt",
        operator_id="emp001",
        operator_name="一般 花子",
        operator_role="operator",
        timestamp=future_ts,
        enforce_clock_guard=False,
    )

    # 1. log_event 書込直前ガードで業務イベントを拒否
    with pytest.raises(ClockAnomalyError) as exc_info:
        logger.log_event(
            action="ANONYMIZE",
            status="PASS",
            filename="blocked.txt",
            operator_id="emp001",
            operator_name="一般 花子",
            operator_role="operator",
        )
    assert exc_info.value.anomaly_kind == "rollback"
    assert len(logger.fetch_recent(10, action="ANONYMIZE")) == 1  # blocked.txt は記録されない
    assert len(logger.fetch_recent(10, action="CLOCK_ANOMALY")) == 1

    # 2. パイプライン（投入・エクスポート・辞書編集）もファイルや DB を汚す前に拒否
    dict_db = tmp_path / "DATA" / "db" / "dictionary.db"
    local_dict = LocalDictionary(dict_db)
    anonymizer = JapaneseAnonymizer(dict_db, use_presidio=False)

    with pytest.raises(ClockAnomalyError):
        ingest_uploaded_file(
            "secret.txt",
            "山田太郎さんの相談".encode("utf-8"),
            anonymizer,
            logger,
            paths=paths,
            operator_id="emp001",
            operator_name="一般 花子",
            operator_role="operator",
        )
    assert list(paths.raw.iterdir()) == []
    assert list(paths.anonymized.iterdir()) == []

    usb_mount = tmp_path / "usb"
    usb_mount.mkdir()
    with pytest.raises(ClockAnomalyError):
        finalize_and_export_to_usb(
            usb_mount,
            logger,
            local_dict_source=local_dict,
            paths=paths,
            operator_id="emp001",
            operator_name="一般 花子",
            operator_role="operator",
        )
    assert not (usb_mount / "安全化済み").exists()

    with pytest.raises(ClockAnomalyError):
        add_dictionary_term_with_audit(
            local_dict,
            "LOCAL_FACILITY",
            "新規クリニック",
            logger,
            operator_id="emp001",
            operator_name="一般 花子",
            operator_role="operator",
        )
    assert "新規クリニック" not in local_dict.categories.get("LOCAL_FACILITY", [])


def test_auth_lockout_survives_clock_rollback_without_56_year_deadlock(tmp_path: Path) -> None:
    _, auth = _setup_stores(tmp_path)
    t_lock = _jst(2026, 12, 25, 14, 0, 0)

    # 5 回連続失敗させて 60 秒ロックアウトを発動
    for _ in range(5):
        res = auth.authenticate("admin01", "9999", now=t_lock)
    assert res.lockout_triggered is True
    assert auth.get_terminal_lock_remaining(now=t_lock + timedelta(seconds=10)) == 50

    # 通常時は 30 秒後でもロック継続
    res_still = auth.authenticate("admin01", "1234", now=t_lock + timedelta(seconds=30))
    assert res_still.ok is False
    assert res_still.locked_remaining_seconds == 30

    # CMOS 電池切れで 1970 年へ戻った場合、管理者が時刻校正のためログイン可能であること
    t_1970 = _jst(1970, 1, 1, 9, 0, 0)
    assert auth.get_terminal_lock_remaining(now=t_1970) == 0
    res_recover = auth.authenticate("admin01", "1234", now=t_1970)
    assert res_recover.ok is True
    assert res_recover.user is not None
    assert res_recover.user.operator_id == "admin01"


def test_format_delta_ui_helpers_and_packaging_integrity() -> None:
    assert format_delta_human(0) == "+0秒（+0秒）"
    assert format_delta_human(-95) == "-1分35秒（-95秒）"
    assert format_delta_human(90061) == "+1日1時間1分1秒（+90061秒）"

    banner = render_clock_anomaly_banner(
        anomaly_kind="rollback",
        message="<script>alert(1)</script>",
        now_iso="1970-01-01T09:00:00+09:00",
        reference_iso="2026-12-25T14:00:00+09:00",
        is_admin=True,
    )
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in banner
    assert "時刻点検・校正" in banner

    remind = render_clock_reminder_banner(days_since=32, last_check_iso="2026-11-20T09:00:00+09:00")
    assert "32 日経過" in remind

    card = render_clock_status_card(
        status_ok=True,
        now_iso="2026-12-25T14:00:00+09:00",
        trusted_latest_iso="2026-12-25T13:00:00+09:00",
        last_check_iso="2026-12-20T09:00:00+09:00",
        last_check_action="TIME_CHECK",
        release_floor_text="2026-12-25T14:17:14+09:00",
        helper_available=False,
        helper_message="未設置",
    )
    assert "正常（ブロックなし）" in card

    # シェルスクリプトと配布ホワイトリストの UTF-8(BOMなし) / LF / 内容検証
    root = Path(__file__).resolve().parent.parent
    for rel in (
        "scripts/cleangate-set-time.sh",
        "scripts/setup-clock-helper.sh",
        "cleangate-install.sh",
    ):
        raw_bytes = (root / rel).read_bytes()
        assert not raw_bytes.startswith(b"\xef\xbb\xbf"), f"BOM found in {rel}"
        assert b"\r\n" not in raw_bytes, f"CRLF found in {rel}"

    set_time_text = (root / "scripts/cleangate-set-time.sh").read_text(encoding="utf-8")
    assert "timedatectl set-time" in set_time_text
    assert "hwclock --systohc" in set_time_text

    setup_text = (root / "scripts/setup-clock-helper.sh").read_text(encoding="utf-8")
    assert "visudo -cf" in setup_text
    assert "/etc/sudoers.d/cleangate-time" in setup_text
    assert "/usr/local/sbin/cleangate-set-time" in setup_text

    bundle_text = (root / "scripts/cleangate-bundle.ps1").read_text(encoding="utf-8")
    assert '"scripts/cleangate-set-time.sh"' in bundle_text
    assert '"scripts/setup-clock-helper.sh"' in bundle_text
    assert '"tests/test_clock_guard.py"' in bundle_text


def test_direct_plan_7day_rotation_preserves_30day_reminder(tmp_path: Path) -> None:
    """直販プラン（7日ローテーション）で過去の TIME_CHECK が削除されても 30 日点検リマインドが発動すること."""
    logger, _ = _setup_stores(tmp_path)
    guard = ClockGuard(logger, local_release_info=None)
    direct_policy = PlanPolicy(plan="direct", audit_retention_days=7, description="直販プラン（7日間保持）")

    t0 = _jst(2026, 10, 1, 9, 0, 0)
    guard.record_time_check(
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        now=t0,
        usb_mounts=[],
    )

    # 週次で通常稼働しつつ 7 日ローテーションを複数回実行（30 日後には初回 TIME_CHECK 行自体は消滅）
    for day in (5, 10, 15, 20, 25, 30):
        t_cur = t0 + timedelta(days=day)
        logger.log_event(
            action="ANONYMIZE",
            status="PASS",
            filename=f"d{day}.txt",
            operator_id="emp001",
            operator_name="一般 花子",
            operator_role="operator",
            timestamp=t_cur,
        )
        logger.prune_expired_logs(policy=direct_policy, now=t_cur)

    # DB 本体から初回 TIME_CHECK 行はローテーション済みだが、audit_meta により 30 日リマインドが正しく発動する
    assert logger.fetch_recent(50, action="TIME_CHECK") == []
    st_day30 = guard.evaluate(now=t0 + timedelta(days=30, minutes=1), usb_mounts=[])
    assert st_day30.ok is True
    assert st_day30.reminder_due is True
    assert st_day30.days_since_last_check == 30
    assert st_day30.last_check_or_adjust == t0


def test_prune_preserves_recent_1970_incident_rows_until_subsequent_trusted_row_expires(tmp_path: Path) -> None:
    """初回電池切れ（1970年）の CLOCK_ANOMALY が翌日のローテーションで誤削除されないこと."""
    logger, auth = _setup_stores(tmp_path)
    local_info = tmp_path / "RELEASE_INFO.txt"
    local_info.write_text("Built At : 2026-12-20 09:00:00 +09:00\n", encoding="utf-8")
    guard = ClockGuard(
        logger,
        local_release_info=local_info,
        helper_executor=lambda _: (True, "OK"),
    )

    # 空 DB で 1970 年リセット検知 → 管理者ログイン → 2026-12-25 へ復旧
    t_dead = _jst(1970, 1, 1, 9, 0, 0)
    assert guard.evaluate(now=t_dead, usb_mounts=[], record_anomaly=True).ok is False
    logger.log_event(
        action="LOGIN_OK",
        status="PASS",
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        timestamp=t_dead + timedelta(seconds=5),
    )
    t_fix = _jst(2026, 12, 25, 14, 0, 0)
    res = guard.adjust_system_clock(
        target_dt=t_fix,
        admin_pin="1234",
        auth_store=auth,
        operator_id="admin01",
        operator_name="管理 太郎",
        operator_role="admin",
        reason="初回起動時のCMOS電池切れ復旧",
        now=t_dead + timedelta(seconds=10),
        usb_mounts=[],
    )
    assert res.ok is True

    # 翌日（標準 5 年プラン）にローテーションを実行しても、昨日の 1970 年インシデント行は保持される
    std_policy = PlanPolicy(plan="standard", audit_retention_days=1825, description="標準プラン（5年間保持）")
    prune_next_day = logger.prune_expired_logs(policy=std_policy, now=t_fix + timedelta(days=1))
    assert prune_next_day.pruned_count == 0
    assert len(logger.fetch_recent(20, action="CLOCK_ANOMALY")) == 1

    # 直販 7 日プランで復旧行（t_fix）自体が 8 日以上経過し、新しいログが追記された後ならまとめて正規ローテーションされる
    direct_policy = PlanPolicy(plan="direct", audit_retention_days=7, description="直販プラン（7日間保持）")
    t_later = t_fix + timedelta(days=8)
    logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="later.txt",
        operator_id="emp001",
        operator_name="一般 花子",
        operator_role="operator",
        timestamp=t_later,
    )
    prune_after_8d = logger.prune_expired_logs(policy=direct_policy, now=t_later)
    assert prune_after_8d.pruned_count == 3  # CLOCK_ANOMALY + LOGIN_OK(1970) + TIME_ADJUST(t_fix)
    assert logger.verify_chain(record_audit=False).ok is True


def test_defense_in_depth_db_role_discard_guard_and_safe_date_clamp(tmp_path: Path) -> None:
    """DB 実ロール再確認・discard_pending_items ガード・1970/2099 年時の安全な日付既定値クランプを検証."""
    from datetime import date
    from app import _resolve_safe_clock_input_date

    logger, auth = _setup_stores(tmp_path)
    calls: list[str] = []
    guard = ClockGuard(
        logger,
        local_release_info=None,
        helper_executor=lambda s: (calls.append(s) or True, "OK"),
    )

    # 呼び出し側が operator_role="admin" を偽装しても、emp001 の DB ロールが operator なので拒否される
    with pytest.raises(PermissionError):
        guard.adjust_system_clock(
            target_dt=_jst(2026, 12, 25, 14, 0, 0),
            admin_pin="5678",
            auth_store=auth,
            operator_id="emp001",
            operator_name="一般 花子",
            operator_role="admin",
            now=_jst(2026, 12, 25, 14, 0, 10),
            usb_mounts=[],
        )
    assert calls == []

    # 1970 年 / 2105 年時の日付既定値クランプ（st.date_input デッドロック防止）
    t_ref = _jst(2026, 12, 25, 14, 0, 0)
    logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="ref.txt",
        operator_id="emp001",
        operator_name="一般 花子",
        operator_role="operator",
        timestamp=t_ref,
        enforce_clock_guard=False,
    )
    st_1970 = guard.evaluate(now=_jst(1970, 1, 1, 9, 0, 0), usb_mounts=[], record_anomaly=False)
    assert _resolve_safe_clock_input_date(date(1970, 1, 1), st_1970) == date(2026, 12, 25)
    assert _resolve_safe_clock_input_date(date(2105, 5, 1), st_1970) == date(2026, 12, 25)

    # discard_pending_items も時刻異常時に一時ファイルを削除せず ClockAnomalyError で停止する
    paths = DataPaths(tmp_path / "DATA")
    paths.ensure_dirs()
    future_ts = datetime.now(JST) + timedelta(days=2)
    logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="future.txt",
        operator_id="emp001",
        operator_name="一般 花子",
        operator_role="operator",
        timestamp=future_ts,
        enforce_clock_guard=False,
    )
    meta_file = paths.processing / "item1.meta.json"
    meta_file.write_text('{"item_id":"item1","filename":"keep.txt"}', encoding="utf-8")
    with pytest.raises(ClockAnomalyError):
        discard_pending_items(
            paths,
            logger=logger,
            operator_id="emp001",
            operator_name="一般 花子",
            operator_role="operator",
        )
    assert meta_file.exists()

