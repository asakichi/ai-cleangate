"""cleangate-privd 特権ヘルパーデーモン・クライアント・監査連携・USBマウントベース検証テスト."""

from __future__ import annotations

from datetime import timedelta
import importlib.util
import json
from pathlib import Path

import pytest

from src.audit_log import AuditLogger
from src.auth import AuthStore, has_permission
from src.clock_guard import ClockGuard, _default_helper_executor, is_clock_helper_available
from src.common import now_jst
from src.config import find_usb_mounts
from src.priv_helper import (
    BootkeyStatus,
    PrivResponse,
    execute_enter_maintenance,
    execute_power_action,
    execute_usb_eject,
    format_bootkey_display_label,
    request_bootkey_status,
)
from src.ui.helpers import AUDIT_ACTION_LABELS, format_audit_action_label

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PRIVD_PATH = PROJECT_ROOT / "scripts" / "kiosk" / "cleangate-privd.py"


def _load_privd_module():
    spec = importlib.util.spec_from_file_location("cleangate_privd_mod", PRIVD_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    import sys

    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_privd_dispatcher_validation_and_four_actions(tmp_path: Path) -> None:
    """cleangate-privd.py の 4 操作ディスパッチ・厳格入力検証・パストラバーサル拒否を検証する."""
    privd = _load_privd_module()
    usb_base = tmp_path / "cleangate-usb"
    usb_ok = usb_base / "DATA USB 01"
    usb_ok.mkdir(parents=True)

    # /proc/mounts 模擬ファイル（空白は 8 進エスケープ \040）
    escaped_mp = str(usb_ok.resolve()).replace(" ", r"\040")
    mounts_file = tmp_path / "mounts"
    mounts_file.write_text(f"/dev/sda1 {escaped_mp} exfat rw,noexec,nosuid,nodev 0 0\n", encoding="utf-8")

    # 保守切替ヘルパー模擬ファイル
    maint_helper = tmp_path / "cleangate-enter-maintenance"
    maint_helper.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    maint_helper.chmod(0o755)

    recorded_cmds: list[list[str]] = []

    def fake_runner(argv: list[str], timeout: float = 15.0):
        recorded_cmds.append(list(argv))
        if argv[:3] == ["lsblk", "-no", "PKNAME"]:
            return privd.CommandResult(returncode=0, stdout="sda\n")
        return privd.CommandResult(returncode=0, stdout="OK\n")

    dispatcher = privd.PrivilegedDispatcher(
        usb_mount_base=usb_base,
        clock_helper_path=tmp_path / "missing-clock-helper",
        maintenance_helper_path=maint_helper,
        mounts_file=mounts_file,
        runner=fake_runner,
        deferred_delay_sec=0.0,
    )

    # 1. 不正フレーム・サイズ超過・未知アクション拒否
    assert dispatcher.handle_raw_request(b"").response["ok"] is False
    assert dispatcher.handle_raw_request(b"x" * (privd.MAX_REQUEST_BYTES + 1)).response["ok"] is False
    assert dispatcher.handle_raw_request(b"{invalid").response["ok"] is False
    assert dispatcher.handle_raw_request(json.dumps({"action": "exec_shell"}).encode()).response["ok"] is False

    # 2. set_time: 形式・存在しない暦日時を拒否し、正常値のみ実行
    bad_date = dispatcher.handle_raw_request(
        json.dumps({"action": "set_time", "target_time": "2026-02-30 12:00:00"}).encode()
    )
    assert bad_date.response["ok"] is False

    bad_year = dispatcher.handle_raw_request(
        json.dumps({"action": "set_time", "target_time": "1999-01-01 00:00:00"}).encode()
    )
    assert bad_year.response["ok"] is False

    ok_time = dispatcher.handle_raw_request(
        json.dumps({"action": "set_time", "target_time": "2027-01-01 12:34:56"}).encode()
    )
    assert ok_time.response["ok"] is True
    assert ["timedatectl", "set-time", "2027-01-01 12:34:56"] in recorded_cmds
    assert ["hwclock", "--systohc"] in recorded_cmds

    # 3. eject_usb: パストラバーサル・ベース自身・未マウントを拒否し、正常マウントのみ実行
    recorded_cmds.clear()
    for bad_path in (
        str(usb_base),
        str(usb_base / ".." / "etc"),
        str(usb_ok / "subdir"),
        str(usb_base / "NOT_MOUNTED"),
        "relative/path",
        f"{usb_ok}\x00evil",
    ):
        res_bad = dispatcher.handle_raw_request(
            json.dumps({"action": "eject_usb", "mount_path": bad_path}).encode()
        )
        assert res_bad.response["ok"] is False, f"Must reject mount_path={bad_path!r}"
    assert recorded_cmds == []

    ok_eject = dispatcher.handle_raw_request(
        json.dumps({"action": "eject_usb", "mount_path": str(usb_ok)}).encode()
    )
    assert ok_eject.response["ok"] is True
    assert ["sync"] in recorded_cmds
    assert ["umount", str(usb_ok.resolve())] in recorded_cmds
    assert ["udisksctl", "power-off", "-b", "/dev/sda"] in recorded_cmds

    # 4. power: 不正モード拒否、poweroff / reboot は遅延実行コールバックを返す
    recorded_cmds.clear()
    bad_pwr = dispatcher.handle_raw_request(json.dumps({"action": "power", "mode": "halt"}).encode())
    assert bad_pwr.response["ok"] is False

    ok_pwr = dispatcher.handle_raw_request(json.dumps({"action": "power", "mode": "poweroff"}).encode())
    assert ok_pwr.response["ok"] is True
    assert ok_pwr.deferred_fn is not None
    assert recorded_cmds == []
    ok_pwr.deferred_fn()
    assert recorded_cmds == [["systemctl", "poweroff"]]

    # 5. enter_maintenance: 遅延実行コールバックを返す
    recorded_cmds.clear()
    ok_maint = dispatcher.handle_raw_request(json.dumps({"action": "enter_maintenance"}).encode())
    assert ok_maint.response["ok"] is True
    assert ok_maint.deferred_fn is not None
    ok_maint.deferred_fn()
    assert recorded_cmds == [[str(maint_helper)]]


def test_priv_helper_audit_reauth_and_clock_bypass(tmp_path: Path, make_jst, stores_factory) -> None:
    """USB取外し・電源制御・保守モード切替（管理者PIN再認証＆DB実ロール検証）と時刻異常時バイパスを検証."""
    logger, auth = stores_factory(tmp_path)
    admin = auth.get_user("admin01")
    emp = auth.get_user("emp001")
    assert admin is not None and emp is not None
    assert has_permission("admin", "manage_maintenance") is True
    assert has_permission("operator", "manage_maintenance") is False

    # 未来ログを仕込み、OS 時刻異常状態（rollback）下でも電源・USB取外し・保守切替がデッドロックしないことを検証
    logger.log_event(
        action="ANONYMIZE",
        status="PASS",
        filename="prev.txt",
        operator_id=emp.operator_id,
        operator_name=emp.display_name,
        operator_role=emp.role,
        timestamp=now_jst() + timedelta(days=5),
        enforce_clock_guard=False,
    )

    sent_payloads: list[dict] = []

    def fake_requester(payload: dict) -> PrivResponse:
        sent_payloads.append(payload)
        return PrivResponse(ok=True, message="OK")

    # 1. USB 安全取り外し（時刻異常中でも成功＆USB_EJECT 記録）
    r_eject = execute_usb_eject(
        Path("/run/cleangate-usb/WORK_USB"),
        logger,
        emp,
        requester=fake_requester,
    )
    assert r_eject.ok is True
    assert sent_payloads[-1]["action"] == "eject_usb"

    # 2. 電源オフ／再起動（未ログイン画面からも実行可能＆監査記録）
    r_off = execute_power_action("poweroff", logger, None, requester=fake_requester)
    r_reb = execute_power_action("reboot", logger, admin, requester=fake_requester)
    assert r_off.ok is True and r_reb.ok is True

    # 3. 保守モード切替：一般ユーザー拒否、誤PIN拒否、正常管理者PINで成功
    sent_count_before = len(sent_payloads)
    r_emp = execute_enter_maintenance(
        admin_pin="5678",
        auth_store=auth,
        logger=logger,
        current_user=emp,
        requester=fake_requester,
    )
    assert r_emp.ok is False
    assert len(sent_payloads) == sent_count_before

    r_bad_pin = execute_enter_maintenance(
        admin_pin="9999",
        auth_store=auth,
        logger=logger,
        current_user=admin,
        requester=fake_requester,
    )
    assert r_bad_pin.ok is False
    assert len(sent_payloads) == sent_count_before
    assert len(logger.fetch_recent(10, action="LOGIN_FAIL")) == 1

    r_ok_maint = execute_enter_maintenance(
        admin_pin="1234",
        auth_store=auth,
        logger=logger,
        current_user=admin,
        requester=fake_requester,
    )
    assert r_ok_maint.ok is True
    assert sent_payloads[-1] == {"action": "enter_maintenance"}

    # 全イベントが改ざん 0 件でハッシュチェーンに記録されていること
    verify = logger.verify_chain(record_audit=False)
    assert verify.ok is True and verify.tampered_ids == ()
    recorded_actions = {row["action"] for row in logger.fetch_recent(30)}
    assert {"USB_EJECT", "SYSTEM_POWEROFF", "SYSTEM_REBOOT", "MAINTENANCE_MODE_ENTER"}.issubset(recorded_actions)

    for act in ("USB_EJECT", "SYSTEM_POWEROFF", "SYSTEM_REBOOT", "MAINTENANCE_MODE_ENTER"):
        assert act in AUDIT_ACTION_LABELS
        assert format_audit_action_label(act) != act


def test_find_usb_mounts_supports_mount_base_and_preserves_root_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CLEANGATE_USB_MOUNT_BASE で複数 USB を検出し、CLEANGATE_USB_ROOT 指定時は既存互換を維持すること."""
    mount_base = tmp_path / "cleangate-usb"
    usb_a = mount_base / "USB_A"
    usb_b = mount_base / "USB_B"
    hidden_state = mount_base / ".state"
    usb_a.mkdir(parents=True)
    usb_b.mkdir(parents=True)
    hidden_state.mkdir(parents=True)

    monkeypatch.delenv("CLEANGATE_USB_ROOT", raising=False)
    monkeypatch.setenv("CLEANGATE_USB_MOUNT_BASE", str(mount_base))
    found = find_usb_mounts(require_writable=True)
    assert found == [usb_a, usb_b]

    # CLEANGATE_USB_ROOT が優先される（既存テスト互換）
    single_usb = tmp_path / "SINGLE_USB"
    single_usb.mkdir()
    monkeypatch.setenv("CLEANGATE_USB_ROOT", str(single_usb))
    assert find_usb_mounts(require_writable=True) == [single_usb]


def test_clock_guard_prefers_privd_over_sudo_when_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Linux で cleangate-privd 利用可能時は sudo -n ではなく cleangate-privd を優先呼び出しすること."""
    import src.clock_guard as cg_mod

    called: list[str] = []
    monkeypatch.setattr(cg_mod.platform, "system", lambda: "Linux")
    monkeypatch.setattr(cg_mod, "is_privd_available", lambda: True)
    monkeypatch.setattr(
        cg_mod,
        "request_set_time",
        lambda ts: (called.append(ts) or PrivResponse(ok=True, message=f"privd:{ts}")),
    )

    avail, msg = is_clock_helper_available()
    assert avail is True and "cleangate-privd" in msg

    ok, out = _default_helper_executor("2027-01-01 12:00:00")
    assert ok is True
    assert out == "privd:2027-01-01 12:00:00"
    assert called == ["2027-01-01 12:00:00"]


def test_privd_check_bootkey_status_and_client_helper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """check_bootkey_status が USBGuard block 下の sysfs シリアル照合・primary優先・revoked除外・シリアル非露出を満たすこと."""
    privd = _load_privd_module()
    ledger = tmp_path / "bootkey-slots.json"
    sysfs = tmp_path / "sysfs_usb"
    by_label = tmp_path / "by-label"
    sysfs.mkdir()
    by_label.mkdir()

    ledger.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "slots": {
                    "1": {
                        "role": "primary",
                        "status": "active",
                        "memo": "正鍵USB-1号\n制御文字テスト",
                        "usb_serial": "SER-PRIMARY-001",
                    },
                    "2": {
                        "role": "spare",
                        "status": "active",
                        "memo": "予備鍵USB-2号",
                        "usb_serial": "SER-SPARE-002",
                    },
                    "3": {
                        "role": "spare",
                        "status": "revoked",
                        "memo": "紛失鍵",
                        "usb_serial": "SER-REVOKED-003",
                    },
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    dispatcher = privd.PrivilegedDispatcher(
        bootkey_ledger_path=ledger,
        sysfs_usb_dir=sysfs,
        disk_by_label_dir=by_label,
    )

    # 1. 未接続時
    r_none = dispatcher.handle_raw_request(json.dumps({"action": "check_bootkey_status"}).encode())
    assert r_none.response["ok"] is True
    assert r_none.response["detail"]["inserted"] is False

    # 2. 失効済み (revoked) シリアルのみ接続時は未検知
    (sysfs / "3-9").mkdir()
    (sysfs / "3-9" / "serial").write_text("SER-REVOKED-003\n", encoding="utf-8")
    r_rev = dispatcher.handle_raw_request(json.dumps({"action": "check_bootkey_status"}).encode())
    assert r_rev.response["detail"]["inserted"] is False

    # 3. 予備合鍵接続時
    (sysfs / "3-2").mkdir()
    (sysfs / "3-2" / "serial").write_text("SER-SPARE-002\n", encoding="utf-8")
    r_spare = dispatcher.handle_raw_request(json.dumps({"action": "check_bootkey_status"}).encode())
    assert r_spare.response["detail"]["inserted"] is True
    assert r_spare.response["detail"]["role"] == "spare"
    assert r_spare.response["detail"]["memo"] == "予備鍵USB-2号"
    assert "SER-SPARE-002" not in json.dumps(r_spare.response, ensure_ascii=False)

    # 4. 正鍵も同時接続時は primary 優先・改行等制御文字は除去・シリアル非露出
    (sysfs / "3-1").mkdir()
    (sysfs / "3-1" / "serial").write_text("SER-PRIMARY-001\n", encoding="utf-8")
    r_pri = dispatcher.handle_raw_request(json.dumps({"action": "check_bootkey_status"}).encode())
    assert r_pri.response["detail"]["inserted"] is True
    assert r_pri.response["detail"]["role"] == "primary"
    assert "\n" not in r_pri.response["detail"]["memo"]
    assert "正鍵USB-1号" in r_pri.response["detail"]["memo"]
    assert r_pri.response["detail"]["matched_count"] == 2
    assert "SER-PRIMARY-001" not in json.dumps(r_pri.response, ensure_ascii=False)

    # 5. sysfs 抜去後、フォールバックの /dev/disk/by-label/CG_BOOTKEY でのみ検知（未一致シリアルのメモを誤流用しない）
    (sysfs / "3-1" / "serial").unlink()
    (sysfs / "3-2" / "serial").unlink()
    (by_label / "CG_BOOTKEY").write_text("mock", encoding="utf-8")
    r_fb = dispatcher.handle_raw_request(json.dumps({"action": "check_bootkey_status"}).encode())
    assert r_fb.response["detail"]["inserted"] is True
    assert r_fb.response["detail"]["role"] == "unknown"
    assert r_fb.response["detail"]["memo"] == ""

    # 単一 active スロットでシリアル記載あり・sysfs 未一致の場合も誤流用しないこと
    ledger_single = tmp_path / "single-bootkey.json"
    ledger_single.write_text(
        json.dumps({"slots": {"1": {"role": "primary", "status": "active", "memo": "正鍵A", "usb_serial": "SER-OTHER"}}}),
        encoding="utf-8",
    )
    disp_single = privd.PrivilegedDispatcher(
        bootkey_ledger_path=ledger_single,
        sysfs_usb_dir=sysfs,
        disk_by_label_dir=by_label,
    )
    r_fb_single = disp_single.handle_raw_request(json.dumps({"action": "check_bootkey_status"}).encode())
    assert r_fb_single.response["detail"]["inserted"] is True
    assert r_fb_single.response["detail"]["role"] == "unknown"
    assert r_fb_single.response["detail"]["memo"] == ""

    # 6. クライアント request_bootkey_status & 表示ラベル整形 & 非キオスク安全フォールバック
    st_pri = request_bootkey_status(
        requester=lambda p: PrivResponse(ok=True, message="ok", detail=r_pri.response["detail"])
    )
    assert st_pri.inserted is True and st_pri.available is True
    assert format_bootkey_display_label(st_pri).startswith("正鍵 USB（正鍵USB-1号")
    assert format_bootkey_display_label(BootkeyStatus(inserted=True, role="spare", memo="予備1")) == "予備合鍵 USB（予備1）"
    assert format_bootkey_display_label(BootkeyStatus(inserted=True, role="unknown", memo="")) == "起動鍵 USB"

    monkeypatch.setattr("src.priv_helper.is_privd_available", lambda socket_path=None: False)
    st_off = request_bootkey_status()
    assert st_off == BootkeyStatus(inserted=False, available=False)
