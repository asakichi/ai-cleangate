"""起動鍵 USB（LUKS 自動復号・フォールバック・UDISKS_IGNORE=1）および自動ログイン・自動起動スクリプト検証テスト."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BOOTKEY_SH = PROJECT_ROOT / "scripts" / "cleangate-bootkey.sh"
KIOSK_SH = PROJECT_ROOT / "scripts" / "setup-kiosk-autologin.sh"
LAUNCH_SH = PROJECT_ROOT / "scripts" / "launch-cleangate-ui.sh"
POWER_SH = PROJECT_ROOT / "scripts" / "cleangate-power-menu.sh"
INSTALL_SH = PROJECT_ROOT / "cleangate-install.sh"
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
    """WSL スタブ (system32\\bash.exe) を避けて、実際に bash -n 可能な bash 実行ファイルを返す."""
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


def test_bootkey_and_kiosk_scripts_encoding_lf_and_bash_syntax() -> None:
    """対象シェルスクリプトがすべて UTF-8(BOMなし)・LF 改行であり、bash -n 構文検証を通過すること."""
    targets = [BOOTKEY_SH, KIOSK_SH, LAUNCH_SH, POWER_SH, INSTALL_SH]
    for path in targets:
        assert path.is_file(), f"Missing script: {path}"
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM detected: {path}"
        assert b"\r\n" not in raw, f"CRLF detected: {path}"
        text = raw.decode("utf-8")
        assert text.startswith("#!/usr/bin/env bash\n")

    # ユーザー向け電源メニューに禁止用語が混入していないこと
    power_text = POWER_SH.read_text(encoding="utf-8")
    assert "エアギャップ" not in power_text
    assert "起動鍵 USB" in power_text

    # 配布ホワイトリストへの同梱（開発リポジトリのみ検証）
    if BUNDLE_PS1.is_file():
        bundle_text = BUNDLE_PS1.read_text(encoding="utf-8-sig")
        assert '"scripts/cleangate-bootkey.sh"' in bundle_text
        assert '"scripts/setup-kiosk-autologin.sh"' in bundle_text
        assert '"tests/test_bootkey_and_kiosk_scripts.py"' in bundle_text

    bash_exe = _find_usable_bash()
    if bash_exe:
        for path in targets:
            proc = subprocess.run(
                [bash_exe, "-n", str(path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            assert proc.returncode == 0, f"bash -n failed for {path}: {proc.stderr}"


def test_bootkey_script_safety_invariants_and_dual_backend_support() -> None:
    """スロット 0 永久保護・UDISKS_IGNORE=1・dracut/initramfs-tools 両対応・ロールバック機構が揃っていること."""
    text = BOOTKEY_SH.read_text(encoding="utf-8")

    # スロット 0 永久保護と復号テスト
    assert "assert_slot0_enabled" in text
    assert "cryptsetup open --test-passphrase --key-file" in text
    assert 'if [ "$slot" -eq 0 ]' in text
    assert "cryptsetup luksKillSlot" in text

    # udev 非表示化
    assert 'ENV{ID_FS_LABEL}=="${BOOTKEY_LABEL}", ENV{UDISKS_IGNORE}="1"' in text
    assert "/etc/udev/rules.d/99-cleangate-bootkey.rules" in text

    # dracut (Ubuntu 26.04 標準想定：有効カーネル限定再生成) と initramfs-tools (フォールバック keyscript) の両対応
    assert "/etc/dracut.conf.d/90-cleangate-bootkey.conf" in text
    assert "usb_storage" in text and "uas" in text and "ext4" in text
    assert "dracut --force --regenerate-all" not in text
    assert "list_valid_dracut_kernels" in text
    assert 'dracut --force "/boot/initrd.img-${kver}" "$kver"' in text
    assert "CRYPTTAB_TRIED" in text
    assert "/lib/cryptsetup/askpass" in text
    assert "update-initramfs -u -k all" in text

    # 初期バックアップの標準出力汚染防止（案内は >&2）、ロールバック、sync、--new-key-slot 自動判定
    assert "/etc/cleangate/backups/crypttab.orig" in text
    assert '初期バックアップを保存しました: $CRYPTTAB_ORIG_BACKUP" >&2' in text
    assert "rollback_crypttab_and_initramfs" in text
    assert "rebuild_initramfs_or_rollback" in text
    assert "cmd_sync()" in text
    assert "--new-key-slot" in text
    assert "OK(builtin)" in text
    assert "正鍵USB-1号" in text


def test_bootkey_embedded_python_luks_slots_usb_filter_crypttab_and_ledger(tmp_path: Path) -> None:
    """cleangate-bootkey.sh の埋め込み Python ロジック（スロット解析・USB安全フィルタ・crypttab書換・台帳）を実実行検証."""
    text = BOOTKEY_SH.read_text(encoding="utf-8")

    # 1. LUKS2 / LUKS1 アクティブスロット解析
    parse_code = _extract_python_heredoc(text, "get_active_luks_slots")
    luks2_sample = """LUKS header information
Version:       	2
Keyslots:
  0: luks2
	Key:        512 bits
  2: luks2
	Key:        512 bits
Tokens:
"""
    p1 = subprocess.run([sys.executable, "-c", parse_code, luks2_sample], capture_output=True, text=True, check=True)
    assert p1.stdout.strip() == "0 2"

    luks1_sample = "Key Slot 0: ENABLED\nKey Slot 1: DISABLED\nKey Slot 3: ENABLED\n"
    p2 = subprocess.run([sys.executable, "-c", parse_code, luks1_sample], capture_output=True, text=True, check=True)
    assert p2.stdout.strip() == "0 3"

    # 2. 空きスロット自動選択 ＆ スロット 0 拒否
    pick_code = _extract_python_heredoc(text, "pick_free_slot")
    p_pri = subprocess.run([sys.executable, "-c", pick_code, "0", "primary", ""], capture_output=True, text=True, check=True)
    assert p_pri.stdout.strip() == "1"
    p_spr = subprocess.run([sys.executable, "-c", pick_code, "0 1", "spare", ""], capture_output=True, text=True, check=True)
    assert p_spr.stdout.strip() == "2"
    p_bad0 = subprocess.run([sys.executable, "-c", pick_code, "0", "primary", "0"], capture_output=True, text=True)
    assert p_bad0.returncode != 0

    # 3. 安全 USB 候補抽出（内蔵 NVMe・LUKS 親・ルートマウントを含むディスクを完全除外し USB リムーバブルのみ抽出）
    usb_filter_code = _extract_python_heredoc(text, "list_safe_usb_candidates")
    fake_lsblk = json.dumps(
        {
            "blockdevices": [
                {
                    "name": "nvme0n1",
                    "path": "/dev/nvme0n1",
                    "type": "disk",
                    "tran": "nvme",
                    "rm": False,
                    "size": 512 * 1024**3,
                    "vendor": "INTEL",
                    "model": "SSD",
                    "serial": "NVME1",
                    "children": [
                        {"name": "nvme0n1p1", "path": "/dev/nvme0n1p1", "type": "part", "mountpoints": ["/boot/efi"]},
                        {"name": "nvme0n1p3", "path": "/dev/nvme0n1p3", "type": "part", "mountpoints": [None]},
                    ],
                },
                {
                    "name": "sda",
                    "path": "/dev/sda",
                    "type": "disk",
                    "tran": "usb",
                    "rm": True,
                    "size": 16 * 1024**3,
                    "vendor": "SanDisk",
                    "model": "Ultra",
                    "serial": "USB001",
                    "children": [
                        {"name": "sda1", "path": "/dev/sda1", "type": "part", "mountpoints": ["/run/media/cleangate/MYUSB"]}
                    ],
                },
                {
                    "name": "sdb",
                    "path": "/dev/sdb",
                    "type": "disk",
                    "tran": "usb",
                    "rm": False,
                    "size": 1000 * 1024**3,
                    "vendor": "WD",
                    "model": "ExternalHDD",
                    "serial": "HDD001",
                    "children": [],
                },
            ]
        }
    )
    p_usb = subprocess.run(
        [sys.executable, "-c", usb_filter_code, fake_lsblk, "/dev/nvme0n1p3"],
        capture_output=True,
        text=True,
        check=True,
    )
    rows = [line for line in p_usb.stdout.splitlines() if line.strip()]
    assert len(rows) == 1
    assert rows[0].startswith("/dev/sda\t16.0GB\tSanDisk\tUltra\tUSB001")

    # 4. crypttab 書換（dracut モードおよび initramfs-tools モードの冪等性）
    crypttab_code = _extract_python_heredoc(text, "update_crypttab_for_backend")
    ctab = tmp_path / "crypttab"
    ctab.write_text("# comment\ndm_crypt-0 UUID=abcd-1234 none luks,discard\n", encoding="utf-8")

    subprocess.run(
        [
            sys.executable,
            "-c",
            crypttab_code,
            str(ctab),
            "dm_crypt-0",
            "dracut",
            "CG_BOOTKEY",
            "cleangate.key",
            "8",
            "/usr/local/sbin/cleangate-cryptkey",
        ],
        check=True,
    )
    out_dracut = ctab.read_text(encoding="utf-8")
    assert "# comment\n" in out_dracut
    assert "dm_crypt-0 UUID=abcd-1234 /cleangate.key:LABEL=CG_BOOTKEY luks,discard,keyfile-timeout=8s\n" in out_dracut

    subprocess.run(
        [
            sys.executable,
            "-c",
            crypttab_code,
            str(ctab),
            "dm_crypt-0",
            "initramfs-tools",
            "CG_BOOTKEY",
            "cleangate.key",
            "8",
            "/usr/local/sbin/cleangate-cryptkey",
        ],
        check=True,
    )
    out_initramfs = ctab.read_text(encoding="utf-8")
    assert (
        "dm_crypt-0 UUID=abcd-1234 LABEL=CG_BOOTKEY:/cleangate.key:8 "
        "luks,discard,keyscript=/usr/local/sbin/cleangate-cryptkey,tries=4\n"
    ) in out_initramfs
    assert "keyfile-timeout=" not in out_initramfs

    # 5. 管理台帳の enroll / revoke 記録（鍵本体を保存しないこと）
    ledger_code = _extract_python_heredoc(text, "record_ledger_entry")
    ledger_file = tmp_path / "bootkey-slots.json"
    subprocess.run(
        [
            sys.executable,
            "-c",
            ledger_code,
            str(ledger_file),
            "enroll",
            "1",
            "primary",
            "赤USB",
            "SanDisk",
            "Ultra",
            "USB001",
            "/dev/nvme0n1p3",
        ],
        check=True,
    )
    subprocess.run(
        [sys.executable, "-c", ledger_code, str(ledger_file), "revoke", "1", "", "", "", "", "", "/dev/nvme0n1p3"],
        check=True,
    )
    ledger_data = json.loads(ledger_file.read_text(encoding="utf-8"))
    assert ledger_data["slots"]["1"]["role"] == "primary"
    assert ledger_data["slots"]["1"]["status"] == "revoked"
    assert ledger_data["slots"]["1"]["revoked_at"] != ""
    assert "key_bytes" not in json.dumps(ledger_data)

    # 6. dracut 対象カーネル抽出（旧カーネル残骸 7.0.0-30-generic を自動スキップし稼働カーネルを先頭化）
    kver_code = _extract_python_heredoc(text, "list_valid_dracut_kernels")
    fake_boot = tmp_path / "boot"
    fake_mods = tmp_path / "modules"
    fake_boot.mkdir()
    fake_mods.mkdir()
    (fake_mods / "7.0.0-30-generic").mkdir()  # 残骸：vmlinuz・modules.dep ともに不在
    (fake_mods / "7.0.0-48-generic").mkdir()
    (fake_mods / "7.0.0-48-generic" / "modules.dep").write_text("", encoding="utf-8")
    (fake_boot / "vmlinuz-7.0.0-48-generic").write_bytes(b"fake")
    (fake_mods / "7.0.0-56-generic").mkdir()
    (fake_mods / "7.0.0-56-generic" / "modules.dep").write_text("", encoding="utf-8")
    (fake_boot / "vmlinuz-7.0.0-56-generic").write_bytes(b"fake")

    p_kver = subprocess.run(
        [sys.executable, "-c", kver_code, str(fake_boot), str(fake_mods), "7.0.0-56-generic"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    assert p_kver.stdout.splitlines() == ["7.0.0-56-generic", "7.0.0-48-generic"]
    assert "7.0.0-30-generic" in p_kver.stderr

    # 7. 接続中 CG_BOOTKEY USB のメタデータ抽出（sync 台帳補完用・読み取り専用）
    usb_meta_code = _extract_python_heredoc(text, "detect_connected_bootkey_usb_meta")
    fake_lsblk_bootkey = json.dumps(
        {
            "blockdevices": [
                {
                    "name": "sda",
                    "path": "/dev/sda",
                    "type": "disk",
                    "label": None,
                    "vendor": "KIOXIA",
                    "model": "TransMemory",
                    "serial": "KIOX1234",
                    "children": [
                        {
                            "name": "sda1",
                            "path": "/dev/sda1",
                            "type": "part",
                            "label": "CG_BOOTKEY",
                            "vendor": None,
                            "model": None,
                            "serial": None,
                        }
                    ],
                }
            ]
        }
    )
    p_meta = subprocess.run(
        [sys.executable, "-c", usb_meta_code, fake_lsblk_bootkey, "CG_BOOTKEY"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert p_meta.stdout.strip() == "KIOXIA\tTransMemory\tKIOX1234"


def test_kiosk_autologin_gdm_conf_and_autostart_invariants(tmp_path: Path) -> None:
    """setup-kiosk-autologin.sh の GDM3 custom.conf 更新・解除および autostart/dconf 設定を検証."""
    text = KIOSK_SH.read_text(encoding="utf-8")
    assert "X-GNOME-Autostart-Delay=3" in text
    assert "--autostart" in text
    assert "lock-enabled=false" in text
    assert "ubuntu-lock-on-suspend=false" in text
    assert "--keep-os-lock" in text

    gdm_code = _extract_python_heredoc(text, "update_gdm_conf")
    gdm_file = tmp_path / "custom.conf"
    gdm_file.write_text(
        "[daemon]\n#AutomaticLoginEnable = true\n#AutomaticLogin = user1\nWaylandEnable=true\n\n[security]\n",
        encoding="utf-8",
    )

    subprocess.run([sys.executable, "-c", gdm_code, str(gdm_file), "enable", "cleangate"], check=True)
    enabled_txt = gdm_file.read_text(encoding="utf-8")
    assert "AutomaticLoginEnable=true\n" in enabled_txt
    assert "AutomaticLogin=cleangate\n" in enabled_txt
    assert "WaylandEnable=true\n" in enabled_txt
    assert "[security]\n" in enabled_txt

    subprocess.run([sys.executable, "-c", gdm_code, str(gdm_file), "disable", "cleangate"], check=True)
    disabled_txt = gdm_file.read_text(encoding="utf-8")
    assert "AutomaticLoginEnable=false\n" in disabled_txt
    assert "AutomaticLogin=cleangate" not in disabled_txt
