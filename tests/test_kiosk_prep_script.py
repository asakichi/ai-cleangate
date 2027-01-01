"""キオスク端末化 評価機事前準備・環境収集スクリプト (scripts/kiosk-prep-eval.sh) 検証テスト."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PREP_SH = PROJECT_ROOT / "scripts" / "kiosk-prep-eval.sh"
BUNDLE_PS1 = PROJECT_ROOT / "scripts" / "cleangate-bundle.ps1"


def _extract_python_heredoc(sh_text: str, func_name: str) -> str:
    """シェルスクリプト内の指定関数に含まれる python3 ヒアドキュメント (PYEOF) を抽出する."""
    m_func = re.search(rf"^{re.escape(func_name)}\(\)\s*\{{", sh_text, flags=re.MULTILINE)
    assert m_func is not None, f"Function not found: {func_name}"
    tail = sh_text[m_func.end() :]
    m_py = re.search(r"<<\s*'PYEOF'\n(.*?)\nPYEOF\b", tail, flags=re.DOTALL)
    assert m_py is not None, f"PYEOF heredoc not found in {func_name}"
    return m_py.group(1)


def _find_usable_bash() -> str | None:
    """WSL スタブを避けて bash -n 実行可能な bash を返す."""
    candidates: list[str] = []
    if sys.platform == "win32":
        for p in (
            Path(r"C:\Program Files\Git\bin\bash.exe"),
            Path(r"C:\Program Files\Git\usr\bin\bash.exe"),
            Path(r"C:\Program Files (x86)\Git\bin\bash.exe"),
        ):
            if p.is_file():
                candidates.append(str(p))
    found = shutil.which("bash")
    if found and "system32" not in found.lower():
        candidates.append(found)

    for exe in candidates:
        try:
            probe = subprocess.run([exe, "-c", "exit 0"], capture_output=True, timeout=10)
            if probe.returncode == 0:
                return exe
        except OSError:
            continue
    return None


def test_kiosk_prep_script_encoding_lf_bundle_and_bash_syntax() -> None:
    """scripts/kiosk-prep-eval.sh が UTF-8(BOMなし)・LF・bash -n 合格かつ配布対象に含まれること."""
    assert PREP_SH.is_file(), f"Missing script: {PREP_SH}"
    raw = PREP_SH.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "UTF-8 BOM detected in kiosk-prep-eval.sh"
    assert b"\r\n" not in raw, "CRLF detected in kiosk-prep-eval.sh"
    text = raw.decode("utf-8")
    assert text.startswith("#!/usr/bin/env bash\n")

    if BUNDLE_PS1.is_file():
        ps_raw = BUNDLE_PS1.read_bytes()
        assert ps_raw.startswith(b"\xef\xbb\xbf"), "cleangate-bundle.ps1 must keep UTF-8 BOM"
        bundle_text = ps_raw.decode("utf-8-sig")
        assert '"scripts/kiosk-prep-eval.sh"' in bundle_text
        assert '"tests/test_kiosk_prep_script.py"' in bundle_text

    bash_exe = _find_usable_bash()
    if bash_exe:
        proc = subprocess.run(
            [bash_exe, "-n", str(PREP_SH)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        assert proc.returncode == 0, f"bash -n failed: {proc.stderr}"

        help_proc = subprocess.run(
            [bash_exe, str(PREP_SH), "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        assert help_proc.returncode == 0
        for sub in ("prepare-online", "install", "lockdown", "auto", "collect"):
            assert sub in help_proc.stdout


def test_kiosk_prep_script_safety_invariants() -> None:
    """USBGuard ロックアウト防止・失敗伝播・Chrome 検証・未エスケープバッククォート不在を確認する."""
    text = PREP_SH.read_text(encoding="utf-8")

    # 5 サブコマンドと基本設定
    for sub in ("prepare-online", "install", "lockdown", "auto", "collect"):
        assert f"{sub})" in text or f"{sub}|" in text
    assert 'BOOTKEY_LABEL="CG_BOOTKEY"' in text
    assert "SUDO_USER" in text
    assert "KIOSK_PREP_REPORT" in text
    assert "kiosk_prep_latest.md" in text
    assert "sync\n" in text

    # USBGuard ロックアウト防止：policy-rc.d 抑止＋trap 後始末＋disable＋authorized_default/authorized 復元
    assert "install_temp_usbguard_policy_rc_d" in text
    assert "trap cleanup_temp_policy_rc_d EXIT" in text
    assert "/usr/sbin/policy-rc.d" in text
    assert "exit 101" in text
    assert "systemctl disable --now usbguard.service" in text
    assert "/sys/bus/usb/devices/usb*/authorized_default" in text
    assert "/sys/bus/usb/devices/*/authorized" in text

    # 失敗伝播と APT/Chrome 安全性
    assert 'return "$rc"' in text
    assert 'return "$step_rc"' in text
    assert "DPkg::Lock::Timeout=120" in text
    assert 'deb_path="$(readlink -f "$explicit_chrome_deb")"' in text
    assert 'local deb_tmp="${deb_path}.tmp"' in text
    assert '[ "$dl_rc" -eq 0 ] && [ -s "$deb_tmp" ]' in text
    assert "apt_has_install_candidate" in text

    # exFAT 安全コピー（cp -p 禁止）と EOF 安全化
    assert "cp -p " not in text
    assert '|| wait_ans="s"' in text
    assert '|| pick="1"' in text

    # 機密ファイル本体の出力禁止 ＆ 二重引用符内での未エスケープバッククォートコマンド置換防止
    assert "/etc/shadow" not in text
    assert "cat /etc/sudoers" not in text
    assert "cat /etc/grub.d/40_custom" not in text
    assert '"`/etc/sudoers`"' not in text
    assert '鍵・`/etc/sudoers` 本文' not in text or "'- 本レポートはパスワード・PIN・LUKS 鍵・`/etc/sudoers` 本文・業務ファイル本文を含まない構成で出力しています。'" in text
    # ダブルクォート行での意図しない `/...` バッククォート置換がないこと
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.lstrip()
        if stripped.startswith("#"):
            continue
        assert "`/etc/" not in line or stripped.startswith("'"), (
            f"Unescaped backtick command substitution risk at line {lineno}: {line}"
        )


def test_kiosk_prep_run_and_record_propagates_exit_code(tmp_path: Path) -> None:
    """run_and_record が非 0 終了コードを正しく返却し、record_probe のみ継続すること."""
    bash_exe = _find_usable_bash()
    if not bash_exe:
        return

    text = PREP_SH.read_text(encoding="utf-8")
    m_fn = re.search(r"run_and_record\(\)\s*\{.*?\n\}\n\n# 調査専用ラッパー.*?\nrecord_probe\(\)\s*\{.*?\n\}", text, flags=re.S)
    assert m_fn is not None

    report = tmp_path / "r.md"
    report.write_text("", encoding="utf-8")
    driver = (
        "set -euo pipefail\n"
        + m_fn.group(0)
        + f'\nREPORT="{report.as_posix()}"\n'
        + 'rc=0; run_and_record "$REPORT" "fail_case" "exit 42" || rc=$?\n'
        + 'echo "PROPAGATED_RC=$rc"\n'
        + 'record_probe "$REPORT" "probe_case" "exit 7"\n'
        + 'echo "PROBE_CONTINUED=1"\n'
    )
    proc = subprocess.run([bash_exe, "-c", driver], capture_output=True, text=True, encoding="utf-8", check=True)
    assert "PROPAGATED_RC=42" in proc.stdout
    assert "PROBE_CONTINUED=1" in proc.stdout
    rep_text = report.read_text(encoding="utf-8")
    assert "- Exit Code: `42`" in rep_text
    assert "- Exit Code: `7`" in rep_text


def test_kiosk_prep_embedded_python_helpers(tmp_path: Path) -> None:
    """USB 安全検出・sysfs USB 構造解析・APT 候補フィルタの埋め込み Python を実実行検証する."""
    text = PREP_SH.read_text(encoding="utf-8")

    # 1. detect_writable_usb_mounts: CG_BOOTKEY（ディレクトリ名が別名 CG_BOOTKEY1 の場合も含む）およびルートを除外
    detect_code = _extract_python_heredoc(text, "detect_writable_usb_mounts")
    data_usb = tmp_path / "DATA_USB"
    bootkey_usb_same_name = tmp_path / "CG_BOOTKEY"
    bootkey_usb_diff_name = tmp_path / "CG_BOOTKEY1"
    data_usb.mkdir()
    bootkey_usb_same_name.mkdir()
    bootkey_usb_diff_name.mkdir()

    fake_lsblk = json.dumps(
        {
            "blockdevices": [
                {
                    "name": "nvme0n1",
                    "type": "disk",
                    "tran": "nvme",
                    "rm": False,
                    "children": [
                        {"name": "nvme0n1p2", "type": "part", "label": "ROOT", "mountpoints": ["/"]},
                    ],
                },
                {
                    "name": "sda",
                    "type": "disk",
                    "tran": "usb",
                    "rm": True,
                    "children": [
                        {
                            "name": "sda1",
                            "type": "part",
                            "label": "CG_BOOTKEY",
                            "mountpoints": [str(bootkey_usb_same_name), str(bootkey_usb_diff_name)],
                        }
                    ],
                },
                {
                    "name": "sdb",
                    "type": "disk",
                    "tran": "usb",
                    "rm": True,
                    "children": [
                        {
                            "name": "sdb1",
                            "type": "part",
                            "label": "DATA_USB",
                            "mountpoints": [str(data_usb)],
                        }
                    ],
                },
            ]
        }
    )
    p_usb = subprocess.run(
        [sys.executable, "-c", detect_code, "nonexistent_test_user", "CG_BOOTKEY", fake_lsblk],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    detected = [line.strip() for line in p_usb.stdout.splitlines() if line.strip()]
    assert detected == [str(data_usb)]
    assert str(bootkey_usb_same_name) not in detected
    assert str(bootkey_usb_diff_name) not in detected

    # 2. inspect_sysfs_usb_devices: シリアル品質判定（OK / EMPTY / WEAK_OR_FIXED）とインターフェース抽出
    sysfs_code = _extract_python_heredoc(text, "inspect_sysfs_usb_devices")
    fake_sysfs = tmp_path / "sys_usb"
    fake_sysfs.mkdir()

    def _mk_dev(name: str, vid: str, pid: str, serial: str, mfg: str, prod: str, ifaces: list[tuple[str, str, str]]) -> None:
        d = fake_sysfs / name
        d.mkdir()
        (d / "idVendor").write_text(vid + "\n", encoding="utf-8")
        (d / "idProduct").write_text(pid + "\n", encoding="utf-8")
        if serial:
            (d / "serial").write_text(serial + "\n", encoding="utf-8")
        (d / "manufacturer").write_text(mfg + "\n", encoding="utf-8")
        (d / "product").write_text(prod + "\n", encoding="utf-8")
        (d / "bDeviceClass").write_text("00\n", encoding="utf-8")
        # Linux 実機の /sys/bus/usb/devices/<dev>/<dev>:1.N と同等の直下サブディレクトリ構造（Windows 互換名）
        for idx, (c, sc, pr) in enumerate(ifaces):
            id_dir = d / f"iface_1_{idx}"
            id_dir.mkdir()
            (id_dir / "bInterfaceClass").write_text(c + "\n", encoding="utf-8")
            (id_dir / "bInterfaceSubClass").write_text(sc + "\n", encoding="utf-8")
            (id_dir / "bInterfaceProtocol").write_text(pr + "\n", encoding="utf-8")

    _mk_dev("1-1", "0781", "5583", "A1B2C3D4E5", "SanDisk", "UltraFit", [("08", "06", "50")])
    _mk_dev("1-2", "1234", "5678", "00000000", "Generic", "CheapStick", [("08", "06", "50"), ("03", "01", "01")])
    _mk_dev("1-3", "046d", "c52b", "", "Logitech", "Receiver", [("03", "01", "02")])

    p_sys = subprocess.run(
        [sys.executable, "-c", sysfs_code, str(fake_sysfs)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    out = p_sys.stdout
    assert "0781:5583" in out and "serial=A1B2C3D4E5 [OK]" in out and "ifaces=08:06:50" in out
    assert "1234:5678" in out and "serial=00000000 [WEAK_OR_FIXED]" in out and "03:01:01,08:06:50" in out
    assert "046d:c52b" in out and "serial=(none) [EMPTY]" in out and "ifaces=03:01:02" in out

    # 3. filter_available_apt_packages: 存在・不在パッケージの分離
    apt_code = _extract_python_heredoc(text, "filter_available_apt_packages")
    p_apt = subprocess.run(
        [
            sys.executable,
            "-c",
            apt_code,
            "gnome-kiosk\nusbguard\nnftables\n",
            "gnome-kiosk",
            "gnome-kiosk-script-session",
            "usbguard",
            "nftables",
            "lynis",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    lines = dict(line.split(":", 1) for line in p_apt.stdout.splitlines() if ":" in line)
    assert lines["FOUND"] == "gnome-kiosk usbguard nftables"
    assert lines["MISSING"] == "gnome-kiosk-script-session lynis"
