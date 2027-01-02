"""キオスク自動化スクリプト群（scripts/kiosk/*・cleangate-airgap.sh・cleangate-install.sh）検証テスト."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import subprocess
import sys

from tests._script_test_helpers import (
    extract_all_python_heredocs as _extract_all_python_heredocs,
    extract_all_python_inline_snippets as _extract_all_python_inline_snippets,
    extract_python_heredoc as _extract_python_heredoc,
    find_usable_bash as _find_usable_bash,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
KIOSK_DIR = PROJECT_ROOT / "scripts" / "kiosk"
BUNDLE_PS1 = PROJECT_ROOT / "scripts" / "cleangate-bundle.ps1"

KIOSK_SHELL_SCRIPTS = [
    KIOSK_DIR / "lib-kiosk.sh",
    KIOSK_DIR / "setup-kiosk-accounts.sh",
    KIOSK_DIR / "setup-grub-lock.sh",
    KIOSK_DIR / "cleangate-usbguard.sh",
    KIOSK_DIR / "setup-usbguard.sh",
    KIOSK_DIR / "setup-os-hardening.sh",
    KIOSK_DIR / "setup-usb-automount.sh",
    KIOSK_DIR / "cleangate-usb.sh",
    KIOSK_DIR / "test-kiosk-ime.sh",
    KIOSK_DIR / "setup-chrome-policy.sh",
    KIOSK_DIR / "setup-gnome-kiosk.sh",
    KIOSK_DIR / "setup-kiosk-services.sh",
    KIOSK_DIR / "audit-kiosk.sh",
    KIOSK_DIR / "cleanup-legacy-eval.sh",
    KIOSK_DIR / "setup-kiosk-all.sh",
    PROJECT_ROOT / "scripts" / "cleangate-airgap.sh",
    PROJECT_ROOT / "cleangate-install.sh",
]

KIOSK_UNIT_FILES = [
    KIOSK_DIR / "cleangate-privd.service",
    KIOSK_DIR / "cleangate-app.service",
]

KIOSK_PY_FILES = [
    KIOSK_DIR / "cleangate-privd.py",
]


def test_kiosk_scripts_encoding_lf_syntax_embedded_python_ast_and_bundle_whitelist() -> None:
    """全キオスク関連ファイルが UTF-8(BOMなし)・LF・bash -n・全埋込 Python ast.parse・配布リストに整合すること."""
    for path in KIOSK_SHELL_SCRIPTS + KIOSK_UNIT_FILES + KIOSK_PY_FILES:
        assert path.is_file(), f"Missing file: {path}"
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM detected: {path}"
        assert b"\r\n" not in raw, f"CRLF detected: {path}"

    total_embedded_py = 0
    total_inline_py = 0
    for sh_path in KIOSK_SHELL_SCRIPTS:
        text = sh_path.read_text(encoding="utf-8")
        assert text.startswith("#!/usr/bin/env bash\n"), f"Missing bash shebang: {sh_path}"
        for idx, py_block in enumerate(_extract_all_python_heredocs(text), start=1):
            ast.parse(py_block, filename=f"{sh_path.name}#heredoc{idx}")
            total_embedded_py += 1
        for idx, py_inline in enumerate(_extract_all_python_inline_snippets(text), start=1):
            ast.parse(py_inline, filename=f"{sh_path.name}#inline{idx}")
            total_inline_py += 1
    assert total_embedded_py >= 15
    assert total_inline_py >= 4

    for py_path in KIOSK_PY_FILES:
        ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))

    bash_exe = _find_usable_bash()
    if bash_exe:
        for sh_path in KIOSK_SHELL_SCRIPTS:
            proc = subprocess.run(
                [bash_exe, "-n", str(sh_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            assert proc.returncode == 0, f"bash -n failed for {sh_path}: {proc.stderr}"

        # --help が非 root・Linux 以外でも安全に 0 終了すること
        for sh_path in KIOSK_SHELL_SCRIPTS:
            if sh_path.name == "cleangate-airgap.sh":
                continue
            proc_help = subprocess.run(
                [bash_exe, str(sh_path), "--help"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            assert proc_help.returncode == 0, f"--help failed for {sh_path}: {proc_help.stderr}"

    if BUNDLE_PS1.is_file():
        bundle_text = BUNDLE_PS1.read_text(encoding="utf-8-sig")
        for p in KIOSK_SHELL_SCRIPTS + KIOSK_UNIT_FILES + KIOSK_PY_FILES:
            rel = p.relative_to(PROJECT_ROOT).as_posix()
            assert f'"{rel}"' in bundle_text, f"Missing from bundle whitelist: {rel}"
        assert '"tests/test_priv_helper.py"' in bundle_text
        assert '"tests/test_kiosk_scripts.py"' in bundle_text


def test_chrome_policy_systemd_units_and_hardening_invariants() -> None:
    """Chrome ポリシー・systemd ユニット（Mount NS 共有・XDG_CACHE_HOME）・dconf・automount の不変条件を検証."""
    chrome_sh = (KIOSK_DIR / "setup-chrome-policy.sh").read_text(encoding="utf-8")
    m_json = re.search(r"cat <<'EOF'\n(\{.*?\})\nEOF", chrome_sh, flags=re.DOTALL)
    assert m_json is not None
    policy = json.loads(m_json.group(1))

    assert policy["DeveloperToolsAvailability"] == 2
    assert policy["DownloadRestrictions"] == 3
    assert policy["PrintingEnabled"] is False
    assert policy["AllowFileSelectionDialogs"] is False
    assert policy["PasswordManagerEnabled"] is False
    assert policy["SavingBrowserHistoryDisabled"] is True
    assert policy["VideoCaptureAllowed"] is False
    assert policy["AudioCaptureAllowed"] is False
    assert policy["DefaultWebUsbGuardSetting"] == 2
    assert policy["DefaultWebBluetoothGuardSetting"] == 2
    assert "*" in policy["URLBlocklist"]
    assert "chrome://*" in policy["URLBlocklist"]
    assert "file://*" in policy["URLBlocklist"]
    assert "http://127.0.0.1:8501" in policy["URLAllowlist"]
    assert "ws://127.0.0.1:8501" in policy["URLAllowlist"]

    app_unit = (KIOSK_DIR / "cleangate-app.service").read_text(encoding="utf-8")
    for directive in (
        "User=streamlit-svc",
        "Group=streamlit-svc",
        "WorkingDirectory=/opt/ai-cleangate",
        "Environment=HOME=/var/lib/cleangate",
        "Environment=XDG_CACHE_HOME=/tmp",
        "Environment=XDG_CONFIG_HOME=/tmp",
        "Environment=CLEANGATE_DATA_DIR=/var/lib/cleangate/DATA",
        "Environment=CLEANGATE_USB_MOUNT_BASE=/run/cleangate-usb",
        "Environment=CLEANGATE_PRIVD_SOCKET=/run/cleangate-privd/control.sock",
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "ReadOnlyPaths=/opt/ai-cleangate",
        "ReadWritePaths=/var/lib/cleangate/DATA -/run/cleangate-usb",
        "ProtectHome=yes",
        "PrivateTmp=yes",
        "SystemCallFilter=@system-service",
        "SystemCallErrorNumber=EPERM",
        "MemoryDenyWriteExecute=yes",
        "MemoryMax=6G",
        "CPUQuota=85%",
        "TasksMax=256",
    ):
        assert directive in app_unit, f"Missing directive in cleangate-app.service: {directive}"
    assert "ProcSubset=pid" not in app_unit

    # cleangate-privd.service: ホスト Mount Namespace を共有するため ProtectHome / PrivateTmp を含めない
    privd_unit = (KIOSK_DIR / "cleangate-privd.service").read_text(encoding="utf-8")
    assert "RuntimeDirectory=cleangate-privd" in privd_unit
    assert "Group=streamlit-svc" in privd_unit
    assert "RestrictAddressFamilies=AF_UNIX AF_NETLINK" in privd_unit
    assert "ProtectHome=yes" not in privd_unit
    assert "PrivateTmp=yes" not in privd_unit

    # setup-usb-automount.sh: /run/cleangate-usb が 0750 root:streamlit-svc かつ ext4 自動マウント廃止、status は findmnt -R 非依存
    usb_sh = (KIOSK_DIR / "setup-usb-automount.sh").read_text(encoding="utf-8")
    assert "d ${MOUNT_BASE} 0750 root ${SVC_USER} -" in usb_sh
    assert "mount -t ext4" not in usb_sh
    assert 'findmnt -R "$MOUNT_BASE"' not in usb_sh
    assert "index($1, base) == 1" in usb_sh

    # setup-gnome-kiosk.sh: ロックダウン済み GNOME Shell 50 (cleangate-kiosk) + 専用 dconf ロック + Wayland/GTK3 IME
    gnome_sh = (KIOSK_DIR / "setup-gnome-kiosk.sh").read_text(encoding="utf-8")
    assert 'KIOSK_SESSION="cleangate-kiosk"' in gnome_sh
    assert "/usr/local/libexec/cleangate-kiosk" in gnome_sh
    assert "/usr/share/wayland-sessions/cleangate-kiosk.desktop" in gnome_sh or 'KIOSK_DESKTOP_FILE="$WAYLAND_SESSIONS_DIR/cleangate-kiosk.desktop"' in gnome_sh
    assert 'KIOSK_SESSION_FILE="$GNOME_SESSIONS_DIR/cleangate-kiosk.session"' in gnome_sh
    assert "[GNOME Session]" in gnome_sh
    assert 'KIOSK_MODE_FILE="$GNOME_MODES_DIR/cleangate-kiosk.json"' in gnome_sh
    assert 'KIOSK_TARGET_DROPIN_DIR="$SYSTEMD_USER_DIR/gnome-session@cleangate-kiosk.target.d"' in gnome_sh
    assert 'KIOSK_SHELL_DROPIN_DIR="$SYSTEMD_USER_DIR/org.gnome.Shell@cleangate-kiosk.service.d"' in gnome_sh
    assert 'KIOSK_APP_UNIT="$SYSTEMD_USER_DIR/cleangate-kiosk-app.service"' in gnome_sh
    assert 'DCONF_ENV_GEN="$USER_ENV_GEN_DIR/90-cleangate-kiosk-dconf.sh"' in gnome_sh
    assert 'KIOSK_DCONF_PROFILE="/etc/dconf/profile/cleangate-kiosk"' in gnome_sh
    assert "Requires=org.gnome.Shell@cleangate-kiosk.service" in gnome_sh
    assert "Environment=DCONF_PROFILE=cleangate-kiosk" in gnome_sh
    assert "Wants=cleangate-kiosk-app.service" in gnome_sh
    assert "After=gnome-session-initialized.target" in gnome_sh
    assert "ConditionUser=${KIOSK_USER}" in gnome_sh
    assert "ConditionPathExists=!${MAINT_MARKER}" in gnome_sh
    assert "ExecStart=${SESSION_SCRIPT}" in gnome_sh
    assert "Restart=on-failure" in gnome_sh
    assert 'export DCONF_PROFILE="cleangate-kiosk"' in gnome_sh
    assert "systemctl --user set-environment DCONF_PROFILE=cleangate-kiosk" in gnome_sh
    assert "dbus-update-activation-environment --systemd DCONF_PROFILE=cleangate-kiosk" in gnome_sh
    assert "exec /usr/bin/gnome-session --session=cleangate-kiosk" in gnome_sh
    assert "DesktopNames=cleangate-kiosk;GNOME" in gnome_sh
    assert 'if [ "\\$(/usr/bin/id -un 2>/dev/null || true)" = "${KIOSK_USER}" ]; then' in gnome_sh
    # lib-kiosk.sh 共通ライブラリの安全な配列展開・USB検出不変条件
    lib_sh = (KIOSK_DIR / "lib-kiosk.sh").read_text(encoding="utf-8")
    assert '_KIOSK_TMP_PATHS[@]+"${_KIOSK_TMP_PATHS[@]}"' in lib_sh
    assert 'mountpoint -q "$d"' in lib_sh
    assert 'source "$SCRIPT_DIR/lib-kiosk.sh"' in gnome_sh
    assert "kiosk_mktemp tmp_mode" in gnome_sh
    assert "restrict_panel_helper_tools" in gnome_sh
    assert "restore_panel_helper_tools" in gnome_sh
    assert "/usr/lib/mozc/mozc_tool" in gnome_sh
    assert "/usr/bin/gkbd-keyboard-display" in gnome_sh
    assert "org.gnome.Shell@.service" in gnome_sh
    assert "gnome-session@.target" in gnome_sh
    assert "LEGACY_KIOSK_OVERRIDE" in gnome_sh
    assert "gnome-kiosk -- " not in gnome_sh
    assert "systemctl restart display-manager.service" in gnome_sh
    assert "--app=" not in gnome_sh
    assert "--password-store=basic" in gnome_sh
    assert "--ozone-platform=wayland" in gnome_sh
    assert "--gtk-version=3" in gnome_sh
    assert "--enable-wayland-ime" in gnome_sh
    assert "unset GTK_IM_MODULE QT_IM_MODULE XMODIFIERS" in gnome_sh
    assert "ibus engine mozc-jp" in gnome_sh
    assert "[('ibus', 'mozc-jp'), ('xkb', 'jp')]" in gnome_sh
    assert "sources=[('ibus', 'mozc-jp'), ('xkb', 'jp')]" in gnome_sh
    assert "-u DCONF_PROFILE" in gnome_sh
    assert "gsettings reset org.gnome.desktop.input-sources current" in gnome_sh
    assert "session.sh.ime-test.orig" in gnome_sh
    assert "mru-sources" in gnome_sh
    assert '[ "$(ibus engine 2>/dev/null || true)" = "mozc-jp" ]' in gnome_sh
    assert "org.gnome.desktop.input-sources" in gnome_sh
    assert "configure_kiosk_input_sources" in gnome_sh
    assert "install_kiosk_dconf_lockdown" in gnome_sh
    assert "\\x27" not in gnome_sh

    # 埋め込み cleangate-kiosk.json の構造・ロックダウン不変条件を実パース検証
    m_mode = re.search(r'cat > "\$tmp_mode" <<\'EOF\'\n(\{.*?\})\nEOF\b', gnome_sh, flags=re.DOTALL)
    assert m_mode is not None
    mode_cfg = json.loads(m_mode.group(1))
    assert mode_cfg["parentMode"] == "user"
    assert mode_cfg["hasOverview"] is False
    assert mode_cfg["hasRunDialog"] is False
    assert mode_cfg["hasWorkspaces"] is False
    assert mode_cfg["hasNotifications"] is False
    assert mode_cfg["hasWmMenus"] is False
    assert mode_cfg["allowExtensions"] is False
    assert mode_cfg["allowSettings"] is False
    assert mode_cfg["allowScreencast"] is False
    assert mode_cfg["showWelcomeDialog"] is False
    assert mode_cfg["enabledExtensions"] == []
    assert mode_cfg["components"] == []
    assert mode_cfg["panel"] == {"left": [], "center": [], "right": ["keyboard"]}

    # cleangate 専用 dconf 設定とロック一覧の 1 対 1 完全一致を検証（抜け漏れ防止）
    m_dconf_cfg = re.search(r'cat > "\$tmp_cfg" <<\'EOF\'\n(.*?)\nEOF\b', gnome_sh, flags=re.DOTALL)
    m_dconf_lock = re.search(r'cat > "\$tmp_lock" <<\'EOF\'\n(.*?)\nEOF\b', gnome_sh, flags=re.DOTALL)
    assert m_dconf_cfg is not None and m_dconf_lock is not None
    cfg_keys: set[str] = set()
    cur_section = ""
    for raw_ln in m_dconf_cfg.group(1).splitlines():
        s = raw_ln.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("[") and s.endswith("]"):
            cur_section = s[1:-1]
            continue
        if "=" in s and cur_section:
            k = s.split("=", 1)[0].strip()
            cfg_keys.add(f"/{cur_section}/{k}")
    lock_keys = {ln.strip() for ln in m_dconf_lock.group(1).splitlines() if ln.strip()}
    assert cfg_keys == lock_keys, f"dconf cfg/locks mismatch: {cfg_keys ^ lock_keys}"
    for req_lock in (
        "/org/gnome/desktop/lockdown/disable-command-line",
        "/org/gnome/desktop/lockdown/disable-log-out",
        "/org/gnome/desktop/lockdown/disable-user-switching",
        "/org/gnome/desktop/lockdown/disable-lock-screen",
        "/org/gnome/desktop/interface/enable-hot-corners",
        "/org/gnome/desktop/notifications/show-banners",
        "/org/gnome/desktop/media-handling/automount",
        "/org/gnome/desktop/media-handling/automount-open",
        "/org/gnome/desktop/media-handling/autorun-never",
        "/org/gnome/shell/disable-user-extensions",
        "/org/gnome/shell/enabled-extensions",
        "/org/gnome/shell/development-tools",
        "/org/gnome/settings-daemon/plugins/media-keys/terminal",
        "/org/gnome/settings-daemon/plugins/media-keys/terminal-static",
        "/org/gnome/settings-daemon/plugins/media-keys/logout",
        "/org/gnome/settings-daemon/plugins/media-keys/logout-static",
        "/org/gnome/settings-daemon/plugins/media-keys/screensaver",
        "/org/gnome/settings-daemon/plugins/media-keys/screensaver-static",
        "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings",
        "/org/gnome/desktop/wm/keybindings/close",
        "/org/gnome/desktop/wm/keybindings/activate-window-menu",
        "/org/gnome/desktop/wm/keybindings/begin-move",
        "/org/gnome/desktop/wm/keybindings/begin-resize",
        "/org/gnome/desktop/wm/preferences/num-workspaces",
        "/org/gnome/mutter/edge-tiling",
        "/org/gnome/mutter/dynamic-workspaces",
        "/org/gnome/mutter/keybindings/toggle-tiled-left",
        "/org/gnome/mutter/keybindings/toggle-tiled-right",
        "/org/gnome/desktop/input-sources/sources",
        "/org/gnome/desktop/input-sources/per-window",
    ):
        assert req_lock in lock_keys, f"Missing required kiosk dconf lock: {req_lock}"
    # mru-sources は GNOME Shell 実行時更新のためロックしないこと
    assert "/org/gnome/desktop/input-sources/mru-sources" not in lock_keys

    # 埋め込み start-session.sh / session.sh / configure_kiosk_input_sources の構文検証
    m_start = re.search(r'cat > "\$tmp_start" <<\'EOF\'\n(.*?)\nEOF\b', gnome_sh, flags=re.DOTALL)
    m_sess = re.search(r'cat > "\$tmp_sh" <<\'EOF\'\n(.*?)\nEOF\b', gnome_sh, flags=re.DOTALL)
    assert m_start is not None and m_sess is not None
    session_body = m_sess.group(1)
    assert "unset GTK_IM_MODULE QT_IM_MODULE XMODIFIERS" in session_body
    assert "[('ibus', 'mozc-jp'), ('xkb', 'jp')]" in session_body
    # 読み取り待機ループ (for _i ... done) 内に書き込み (ibus engine mozc-jp) が入らないこと
    m_wait_loop = re.search(r"for _i in \$\(seq 1 25\); do(.*?)done", session_body, flags=re.DOTALL)
    assert m_wait_loop is not None
    assert "ibus engine mozc-jp" not in m_wait_loop.group(1)
    m_eos = re.search(r"dbus-run-session -- bash -s <<'EOS'[^\n]*\n(.*?)\nEOS\b", gnome_sh, flags=re.DOTALL)
    assert m_eos is not None
    bash_exe_check = _find_usable_bash()
    if bash_exe_check:
        for label, snippet in (
            ("start-session.sh", m_start.group(1)),
            ("session.sh", session_body),
            ("input_sources_eos", m_eos.group(1)),
        ):
            p_chk = subprocess.run(
                [bash_exe_check, "-n"],
                input=snippet,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            assert p_chk.returncode == 0, f"bash -n failed for embedded {label}: {p_chk.stderr}"
    gnome_code_lines = [ln for ln in gnome_sh.splitlines() if not ln.lstrip().startswith("#")]
    assert not any("curl " in ln for ln in gnome_code_lines)
    # GNOME Shell 本体の ibus-daemon 強制置換・X11 Chrome 回帰・旧 text-input-v3 強制・単独 1 件 input-sources 先祖返りを禁止
    assert not any("ibus-daemon" in ln for ln in gnome_code_lines)
    assert not any("GTK_IM_MODULE=" in ln for ln in gnome_code_lines)
    assert not any("QT_IM_MODULE=" in ln for ln in gnome_code_lines)
    assert not any("--ozone-platform=x11" in ln for ln in gnome_code_lines)
    assert not any("--wayland-text-input-version=3" in ln for ln in gnome_code_lines)
    assert not any("[('ibus', 'mozc-jp')]" in ln for ln in gnome_code_lines)
    audit_sh = (KIOSK_DIR / "audit-kiosk.sh").read_text(encoding="utf-8")
    assert "sources=[('ibus', 'mozc-jp'), ('xkb', 'jp')]" in audit_sh

    # setup-grub-lock.sh: 41_cleangate_maintenance に part_ プレフィックス変換と set +u 保護、read -r -s 入力があること
    grub_sh_invar = (KIOSK_DIR / "setup-grub-lock.sh").read_text(encoding="utf-8")
    assert "insmod part_\\${pm}" in grub_sh_invar
    assert "insmod part_bsd" in grub_sh_invar
    assert "set +u" in grub_sh_invar
    assert "read -r -s pw1 </dev/tty" in grub_sh_invar
    assert "unset pw1 pw2" in grub_sh_invar

    # 全シェルスクリプトで「関数内 local 変数（1 行複数宣言含む）を trap ... EXIT で参照するバグ」がないことを静的検証
    for sh_path in KIOSK_SHELL_SCRIPTS:
        txt = sh_path.read_text(encoding="utf-8")
        for m_fn in re.finditer(r"^[A-Za-z0-9_]+\(\)\s*\{(.*?)^\}", txt, flags=re.MULTILINE | re.DOTALL):
            body = m_fn.group(1)
            local_vars: set[str] = set()
            for m_loc in re.finditer(r"^\s*local\s+([^\n#;]+)", body, flags=re.MULTILINE):
                for tok in m_loc.group(1).split():
                    if tok.startswith("-"):
                        continue
                    vname = tok.split("=", 1)[0]
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", vname):
                        local_vars.add(vname)
            for m_trap in re.finditer(r"""trap\s+(?:'([^']+)'|"([^"]+)")\s+EXIT""", body):
                trap_cmd = m_trap.group(1) or m_trap.group(2) or ""
                for lv in local_vars:
                    assert f"${lv}" not in trap_cmd and f"${{{lv}" not in trap_cmd, (
                        f"Function local var ${lv} referenced in EXIT trap in {sh_path.name}"
                    )

    # setup-chrome-policy.sh: lib-kiosk.sh 経由の安全な EXIT trap ＆ Ctrl+T 詰まり防止ポリシー確認
    assert 'source "$SCRIPT_DIR/lib-kiosk.sh"' in chrome_sh
    assert "kiosk_mktemp tmp_policy" in chrome_sh
    assert '"NewTabPageLocation": "http://127.0.0.1:8501"' in chrome_sh
    assert '"HomepageLocation": "http://127.0.0.1:8501"' in chrome_sh
    assert '"HomepageIsNewTabPage": false' in chrome_sh

    # 全シェルスクリプトの埋込 python3 ヒアドキュメント内で素の input() を呼んでいないことを静的検証（EOFError防止）
    for sh_path in KIOSK_SHELL_SCRIPTS:
        txt = sh_path.read_text(encoding="utf-8")
        for m_py in re.finditer(r"python3\s+-[^\n]*<<'?(PYEOF|PY)'?\n(.*?)\n\1\b", txt, flags=re.DOTALL):
            py_body = m_py.group(2)
            assert not re.search(r"(?<![A-Za-z0-9_.])input\s*\(", py_body), (
                f"Bare input() inside python3 heredoc causes EOFError in {sh_path.name}"
            )

    # cleangate-usbguard.sh: /dev/tty 単方向 2 本対話入力（r+ は seekable 例外になるため禁止）& 登録後アンマウント安全案内
    usbg_cli_sh = (KIOSK_DIR / "cleangate-usbguard.sh").read_text(encoding="utf-8")
    assert 'open("/dev/tty", "w"' in usbg_cli_sh
    assert 'open("/dev/tty", "r"' in usbg_cli_sh
    assert 'open("/dev/tty", "r+"' not in usbg_cli_sh
    assert "sys.stdout.flush()" in usbg_cli_sh
    assert "sudo umount /run/cleangate-usb/" in usbg_cli_sh

    # cleangate-install.sh: キオスク更新時に Chrome ポリシー・session.sh・auditd ルール・USB 自動マウントを失敗握り潰しなしで同期
    inst_sh = (PROJECT_ROOT / "cleangate-install.sh").read_text(encoding="utf-8")
    assert 'setup-chrome-policy.sh" enable' in inst_sh
    assert 'setup-gnome-kiosk.sh" enable --defer-autologin' in inst_sh
    assert 'setup-os-hardening.sh" sync-audit' in inst_sh
    assert 'setup-usb-automount.sh" enable' in inst_sh
    assert 'setup-gnome-kiosk.sh" enable >/dev/null 2>&1 || true' not in inst_sh
    assert 'setup-gnome-kiosk.sh" enable --defer-autologin >/dev/null 2>&1 || true' not in inst_sh

    # app.py / workspace_views.py: 起動鍵 USB 抜去保管ポップアップと @st.dialog 排他制御・UI 規約遵守確認
    app_py = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
    ws_py = (PROJECT_ROOT / "src" / "ui" / "workspace_views.py").read_text(encoding="utf-8")
    assert "show_bootkey_reminder_dialog" in app_py
    assert "power_dialog_opened = render_top_bar(" in app_py
    assert "priority_dialog_open = power_dialog_opened or bootkey_dialog_open" in app_py
    assert "def show_bootkey_reminder_dialog" in ws_py
    assert "def render_bootkey_reminder_bar" in ws_py
    bootkey_block = ws_py[ws_py.index("def show_bootkey_reminder_dialog") : ws_py.index("def _show_power_confirm_dialog")]
    assert "use_container_width" not in bootkey_block
    assert 'width="stretch"' not in bootkey_block
    assert "エアギャップ" not in bootkey_block
    assert "パスフレーズ" not in bootkey_block

    # setup-kiosk-all.sh / setup-gnome-kiosk.sh: Stage 1 自動ログイン保留 & Stage 2 掃除・自動復帰
    all_sh = (KIOSK_DIR / "setup-kiosk-all.sh").read_text(encoding="utf-8")
    assert "setup-gnome-kiosk.sh\" enable --defer-autologin" in all_sh
    assert "cleanup-legacy-eval.sh\" run --yes" in all_sh
    assert "/usr/local/sbin/cleangate-exit-maintenance" in all_sh
    assert 'detect_safe_usb_dir "$USB_DIR"' in all_sh

    # cleanup-legacy-eval.sh: 安全ガード（Chrome 確認・APT先削除→host-hunspell解除→Snap削除・--autoremove 不使用・root拒否・旧DATA退避）
    clean_sh = (KIOSK_DIR / "cleanup-legacy-eval.sh").read_text(encoding="utf-8")
    assert "command -v google-chrome-stable" in clean_sh
    assert "validate_username" in clean_sh
    assert "host\\x2dhunspell.mount" in clean_sh
    assert clean_sh.index("remove --purge -y firefox") < clean_sh.index("snap remove --purge firefox")
    assert not any("--autoremove" in ln for ln in clean_sh.splitlines() if not ln.lstrip().startswith("#"))
    assert "systemctl is-active cleangate-app.service" in clean_sh
    assert "legacy-home-DATA-" in clean_sh

    # setup-os-hardening.sh: @as [] 使用、reload のみ（restart 禁止）、親ディレクトリ auditd 監視（cg-admin 非汚染）
    hard_sh = (KIOSK_DIR / "setup-os-hardening.sh").read_text(encoding="utf-8")
    assert "switch-to-session-1=@as []" in hard_sh
    assert "reload-or-restart systemd-logind" not in hard_sh
    assert "-w /etc/usbguard/ -p wa" in hard_sh
    assert "-w /etc/dconf/ -p wa" in hard_sh
    assert "-w /usr/share/gnome-shell/modes/ -p wa" in hard_sh
    assert "-w /usr/share/gnome-session/sessions/ -p wa" in hard_sh
    assert "disable-command-line=true" not in hard_sh  # 共通 local.d に置くと cg-admin の保守端末が潰れるため専用 dconf のみ
    assert "sync-audit)" in hard_sh

    # setup-kiosk-services.sh / audit-kiosk.sh / setup-usbguard.sh / setup-kiosk-all.sh: curl 非依存・冪等性・LC_ALL=C・L3 新監査
    svc_sh = (KIOSK_DIR / "setup-kiosk-services.sh").read_text(encoding="utf-8")
    audit_sh = (KIOSK_DIR / "audit-kiosk.sh").read_text(encoding="utf-8")
    assert "systemctl stop cleangate-app.service cleangate-privd.service" in svc_sh
    assert "systemctl restart cleangate-app.service" in svc_sh
    assert "Session=cleangate-kiosk" in audit_sh
    assert "/usr/share/gnome-session/sessions/cleangate-kiosk.session" in audit_sh
    assert "/usr/share/gnome-shell/modes/cleangate-kiosk.json" in audit_sh
    assert "/etc/dconf/profile/cleangate-kiosk" in audit_sh
    assert "[ -f /etc/dconf/db/cleangate-kiosk ]" in audit_sh
    assert "/etc/systemd/user/org.gnome.Shell@cleangate-kiosk.service.d/dconf.conf" in audit_sh
    assert "/home/cleangate/.config/systemd/user/org.gnome.Shell@.service" in audit_sh
    assert "/home/cleangate/.config/systemd/user/gnome-session@.target" in audit_sh
    assert "/usr/lib/mozc/mozc_tool" in audit_sh
    assert "/etc/systemd/user-environment-generators/90-cleangate-kiosk-dconf.sh" in audit_sh
    assert "/usr/lib/systemd/user/org.gnome.Shell@.service" in all_sh
    usbg_setup_sh = (KIOSK_DIR / "setup-usbguard.sh").read_text(encoding="utf-8")
    assert "udevadm settle --timeout=10" in usbg_setup_sh
    assert not any("curl " in ln for ln in svc_sh.splitlines() if not ln.lstrip().startswith("#"))
    assert not any("curl " in ln for ln in audit_sh.splitlines() if not ln.lstrip().startswith("#"))
    assert "LC_ALL=C systemd-analyze security" in audit_sh

    st_cfg = (PROJECT_ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")
    for line in (
        'address = "127.0.0.1"',
        "port = 8501",
        "headless = true",
        "runOnSave = false",
        "maxUploadSize = 1",
        "disconnectedSessionTTL = 30",
        "enableXsrfProtection = true",
        "gatherUsageStats = false",
        'showErrorDetails = "none"',
        'toolbarMode = "minimal"',
    ):
        assert line in st_cfg, f"Missing Streamlit config line: {line}"


def test_embedded_python_logic_venv_grub_usbguard_and_gnome(tmp_path: Path) -> None:
    """アカウント移行・GRUB 10_linux パッチ/検証・USBGuard ルール生成・GNOME 設定の埋め込み Python を実実行検証."""
    # 1. setup-kiosk-accounts.sh: rewrite_venv_paths（シバン書換＋ELF非破壊）
    acct_text = (KIOSK_DIR / "setup-kiosk-accounts.sh").read_text(encoding="utf-8")
    rewrite_code = _extract_python_heredoc(acct_text, "rewrite_venv_paths")
    new_venv = tmp_path / "opt_venv"
    (new_venv / "bin").mkdir(parents=True)
    script_f = new_venv / "bin" / "streamlit"
    script_f.write_text("#!/home/cleangate/ai-cleangate/.venv/bin/python3\nprint('ok')\n", encoding="utf-8")
    elf_f = new_venv / "bin" / "python3"
    elf_bytes = b"\x7fELF\x00\x00/home/cleangate/ai-cleangate/.venv\x00"
    elf_f.write_bytes(elf_bytes)

    p_venv = subprocess.run(
        [sys.executable, "-c", rewrite_code, "/home/cleangate/ai-cleangate/.venv", str(new_venv)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "rewrote_venv_scripts=1" in p_venv.stdout
    assert str(new_venv) in script_f.read_text(encoding="utf-8")
    assert elf_f.read_bytes() == elf_bytes

    # 2. setup-grub-lock.sh: patch_10_linux_unrestricted（Ubuntu 10_linux 実形式・冪等性・recovery 非汚染）
    grub_text = (KIOSK_DIR / "setup-grub-lock.sh").read_text(encoding="utf-8")
    patch_10_code = _extract_python_heredoc(grub_text, "patch_10_linux_unrestricted")
    fake_10 = tmp_path / "10_linux"
    fake_10.write_text(
        '  if [ x$type != xsimple ] ; then\n'
        '      echo "menuentry \'$(echo "$title" | grub_quote)\' ${CLASS} \\$menuentry_id_option \'gnulinux-$version-$type-$boot_device_id\' {"\n'
        '  else\n'
        '      echo "menuentry \'$(echo "$os" | grub_quote)\' ${CLASS} \\$menuentry_id_option \'gnulinux-simple-$boot_device_id\' {"\n'
        '  fi\n',
        encoding="utf-8",
    )
    p1 = subprocess.run([sys.executable, "-c", patch_10_code, str(fake_10)], capture_output=True, text=True, check=True)
    assert "patched_simple_entries=1" in p1.stdout
    patched_10 = fake_10.read_text(encoding="utf-8")
    assert "--unrestricted ${CLASS} \\$menuentry_id_option 'gnulinux-simple-$boot_device_id'" in patched_10
    assert "--unrestricted" not in patched_10.splitlines()[1]  # 非 simple（recovery 等）には付かない

    # 2 回目実行は冪等（二重 --unrestricted を生まない）
    p2 = subprocess.run([sys.executable, "-c", patch_10_code, str(fake_10)], capture_output=True, text=True, check=True)
    assert "already_patched" in p2.stdout
    assert fake_10.read_text(encoding="utf-8").count("--unrestricted") == 1

    # setup-grub-lock.sh: verify_generated_grub_cfg（正常PASS・recovery誤付与FAIL）
    verify_code = _extract_python_heredoc(grub_text, "verify_generated_grub_cfg")
    good_cfg = tmp_path / "good_grub.cfg"
    good_cfg.write_text(
        'set superusers="cg-admin"\n'
        "password_pbkdf2 cg-admin grub.pbkdf2.sha512.10000.ABCD.1234\n"
        "menuentry 'Ubuntu' --unrestricted --class ubuntu {\n}\n"
        "menuentry 'Ubuntu, with Linux 7.0 (recovery mode)' --class ubuntu {\n}\n"
        "menuentry 'AI CleanGate Maintenance Console (cg-admin)' --users cg-admin --class ubuntu {\n}\n",
        encoding="utf-8",
    )
    p_good = subprocess.run([sys.executable, "-c", verify_code, str(good_cfg), "cg-admin"], capture_output=True, text=True)
    assert p_good.returncode == 0 and "GRUB_VERIFY_OK" in p_good.stdout

    bad_rec_cfg = tmp_path / "bad_rec_grub.cfg"
    bad_rec_cfg.write_text(
        good_cfg.read_text(encoding="utf-8").replace(
            "(recovery mode)' --class", "(recovery mode)' --unrestricted --class"
        ),
        encoding="utf-8",
    )
    p_bad_rec = subprocess.run([sys.executable, "-c", verify_code, str(bad_rec_cfg), "cg-admin"], capture_output=True, text=True)
    assert p_bad_rec.returncode != 0

    # 3. cleangate-usbguard.sh: build_rules_from_ledger（UASP・内蔵ハブ・OEM HID永続化・未登録ストレージ block）
    usbg_text = (KIOSK_DIR / "cleangate-usbguard.sh").read_text(encoding="utf-8")
    rules_code = _extract_python_heredoc(usbg_text, "build_rules_from_ledger")
    ledger = tmp_path / "usb-whitelist.json"
    ledger.write_text(
        json.dumps(
            {
                "version": 1,
                "approved_usb": [
                    {
                        "vid_pid": "1307:0165",
                        "serial": "ec11c8e1f085d6",
                        "interfaces": ["08:06:50"],
                        "label": "評価USB",
                        "status": "active",
                    },
                    {
                        "vid_pid": "0781:5591",
                        "serial": "UASP987654",
                        "interfaces": ["08:06:50", "08:06:62"],
                        "label": "UASP高速USB",
                        "status": "active",
                    },
                    {
                        "vid_pid": "0951:1666",
                        "serial": "REVOKED999",
                        "interfaces": ["08:06:50"],
                        "label": "紛失USB",
                        "status": "revoked",
                    },
                ],
                "internal_hids": [],
            }
        ),
        encoding="utf-8",
    )
    sample_gen_policy = "\n".join(
        [
            'allow id 1d6b:0002 serial "0000:00:14.0" name "xHCI" hash "AAA" parent-hash "BBB" with-interface 09:00:00 with-connect-type ""',
            'allow id 05e3:0610 serial "" name "InternalHub" hash "HUB" with-interface 09:00:00 with-connect-type "hardwired"',
            'allow id 04f2:b6fb serial "" name "Chicony USB2.0 Camera" hash "CCC" via-port "3-7" with-interface { 0e:01:00 0e:02:00 } with-connect-type "hardwired"',
            'allow id 8087:0026 serial "" name "" hash "DDD" via-port "3-10" with-interface { e0:01:01 } with-connect-type "unknown"',
            'allow id 046d:c52b serial "" name "BuiltInTouch" hash "EEE" with-interface 03:01:02 with-connect-type "hardwired"',
        ]
    )

    p_rules = subprocess.run(
        [sys.executable, "-c", rules_code, str(ledger), "0", "0", sample_gen_policy],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    out_rules = p_rules.stdout
    assert "allow id 1d6b:0002" in out_rules
    assert "allow id 05e3:0610" in out_rules  # OEM 内蔵 hardwired ハブ許可
    assert "reject id 04f2:b6fb" in out_rules
    assert "reject id 8087:0026" in out_rules
    assert 'allow id 1307:0165 serial "ec11c8e1f085d6" with-interface equals { 08:06:50 }' in out_rules
    assert 'allow id 0781:5591 serial "UASP987654" with-interface equals { 08:06:50 08:06:62 }' in out_rules
    assert "all-of" not in out_rules
    assert "REVOKED999" not in out_rules
    assert "046d:c52b" not in out_rules
    # BadUSB HID / NIC は reject、未登録ストレージは block（新規 enroll 可能）
    assert "reject with-interface one-of { 03:01:01 03:01:02 02:06:00 e0:01:03 }" in out_rules
    assert "block with-interface one-of { 08:06:50 08:06:62 }" in out_rules
    assert out_rules.strip().endswith("block")

    # allow_internal_hid=1 & persist_hid=1 で OEM 内蔵 HID が台帳へ永続化され、以降の allow_internal_hid=0 でも保持されること
    p_rules_hid = subprocess.run(
        [sys.executable, "-c", rules_code, str(ledger), "1", "1", sample_gen_policy],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    assert "046d:c52b" in p_rules_hid.stdout
    persisted = json.loads(ledger.read_text(encoding="utf-8"))
    assert len(persisted["internal_hids"]) == 1

    p_rules_after_enroll = subprocess.run(
        [sys.executable, "-c", rules_code, str(ledger), "0", "0", sample_gen_policy],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    assert "046d:c52b" in p_rules_after_enroll.stdout

    # 4. setup-gnome-kiosk.sh: AccountsService セッション設定 & GDM 自動ログイン書換
    gnome_text = (KIOSK_DIR / "setup-gnome-kiosk.sh").read_text(encoding="utf-8")
    acct_svc_code = _extract_python_heredoc(gnome_text, "set_accounts_service_session")
    as_file = tmp_path / "cleangate"
    as_file.write_text("[User]\nSession=ubuntu\nXSession=ubuntu\nSystemAccount=false\n", encoding="utf-8")
    subprocess.run([sys.executable, "-c", acct_svc_code, str(as_file), "cleangate-kiosk"], check=True)
    as_out = as_file.read_text(encoding="utf-8")
    assert "Session=cleangate-kiosk\n" in as_out
    assert "SessionType=wayland\n" in as_out
    assert "XSession=" not in as_out
    assert "Session=ubuntu" not in as_out

    gdm_code = _extract_python_heredoc(gnome_text, "update_gdm_autologin")
    gdm_file = tmp_path / "custom.conf"
    gdm_file.write_text("[daemon]\n#AutomaticLoginEnable=true\n\n[security]\n", encoding="utf-8")
    # Stage 1 (--defer-autologin) の disable 実行後、cleangate-exit-maintenance で自動ログイン復元できること
    subprocess.run([sys.executable, "-c", gdm_code, str(gdm_file), "disable", "cleangate"], check=True)
    gdm_deferred = gdm_file.read_text(encoding="utf-8")
    assert "WaylandEnable=true\n" in gdm_deferred
    assert "AutomaticLoginEnable=false\n" in gdm_deferred
    assert "AutomaticLogin=cleangate" not in gdm_deferred

    # cleangate-exit-maintenance 埋め込み Python で自動ログインを完全復元できること
    exit_maint_blocks = _extract_all_python_heredocs(
        gnome_text[gnome_text.index("cat > \"$tmp_exit\"") :]
    )
    assert len(exit_maint_blocks) >= 1
    subprocess.run([sys.executable, "-c", exit_maint_blocks[0], str(gdm_file), "cleangate"], check=True)
    gdm_restored = gdm_file.read_text(encoding="utf-8")
    assert "AutomaticLoginEnable=true\n" in gdm_restored
    assert "AutomaticLogin=cleangate\n" in gdm_restored

    subprocess.run([sys.executable, "-c", gdm_code, str(gdm_file), "enable", "cleangate"], check=True)
    gdm_out = gdm_file.read_text(encoding="utf-8")
    assert "WaylandEnable=true\n" in gdm_out
    assert "AutomaticLoginEnable=true\n" in gdm_out
    assert "AutomaticLogin=cleangate\n" in gdm_out

    # 5. cleangate-airgap.sh: dracut & nftables 停止/復帰両対応確認
    airgap_text = (PROJECT_ROOT / "scripts" / "cleangate-airgap.sh").read_text(encoding="utf-8")
    assert "rebuild_initramfs_safe" in airgap_text
    assert "dracut --force" in airgap_text
    assert "cleangate_kiosk" in airgap_text
    assert "systemctl disable --now nftables.service" in airgap_text

    # 6. cleangate-install.sh: /opt/ai-cleangate & /run/cleangate-usb & 安全更新・自己更新引き継ぎ確認
    install_text = (PROJECT_ROOT / "cleangate-install.sh").read_text(encoding="utf-8")
    assert "--app-dir" in install_text
    assert "/opt/ai-cleangate" in install_text
    assert "/run/cleangate-usb" in install_text
    assert "cleangate-app.service" in install_text
    assert 'install -m 0755 "$STAGE_DIR/cleangate-install.sh"' in install_text
    assert "chmod -R a+rX,go-w" in install_text
    assert "/usr/local/sbin/cleangate-usb" in install_text
    assert 'rm -f /usr/local/sbin/cleangate-sysusb "$APP_DIR/scripts/kiosk/cleangate-sysusb.sh"' in install_text
    assert "CLEANGATE_INSTALL_REEXEC" in install_text
    assert "unset CLEANGATE_INSTALL_REEXEC CLEANGATE_INSTALL_SELF_CLEANUP" in install_text
    assert 'CLEANGATE_INSTALL_SELF_CLEANUP="$REEXEC_SCRIPT"' in install_text
    assert "cleangate-install-reexec.??????.sh)" in install_text
    assert '[ "$REEXEC_SELF_CLEANUP" = "$0" ]' in install_text
    assert 'bash -n "$STAGE_DIR/cleangate-install.sh"' in install_text
    assert 'exec env CLEANGATE_INSTALL_REEXEC=1' in install_text


def test_cleangate_usb_snapshot_and_reblock_safety(tmp_path: Path) -> None:
    """cleangate-usb.sh の純粋マスストレージ抽出・起動鍵/BadUSB除外・誤ブロック防止・旧残骸掃除を検証する."""
    usb_cli_text = (KIOSK_DIR / "cleangate-usb.sh").read_text(encoding="utf-8")
    assert not (KIOSK_DIR / "cleangate-sysusb.sh").exists()
    automount_text = (KIOSK_DIR / "setup-usb-automount.sh").read_text(encoding="utf-8")
    assert "/usr/local/sbin/cleangate-usb" in automount_text
    assert 'LEGACY_SYSUSB_BIN="/usr/local/sbin/cleangate-sysusb"' in automount_text
    assert 'ID_BUS=usb' in usb_cli_text
    assert 'LABEL=CG_BOOTKEY' in usb_cli_text
    assert 'umount "$m_target"' in usb_cli_text
    assert "umount -l" not in usb_cli_text
    assert "LEGACY_STATE_FILE=" in usb_cli_text

    # 1. collect_usb_snapshot: 純粋マスストレージのみ対象・BadUSB/起動鍵完全除外・マウント先UPDATE検出
    snap_code = _extract_python_heredoc(usb_cli_text, "collect_usb_snapshot")
    bootkey_ledger = tmp_path / "bootkey-slots.json"
    bootkey_ledger.write_text(
        json.dumps({"slots": {"1": {"role": "primary", "status": "active", "usb_serial": "BOOTKEY999"}}}),
        encoding="utf-8",
    )
    mount_base = tmp_path / "cleangate-usb"
    mounted_dir = mount_base / "SYS_USB"
    (mounted_dir / "UPDATE").mkdir(parents=True)
    (mounted_dir / "UPDATE" / "cleangate-install.sh").write_text("#!/bin/bash\n", encoding="utf-8")
    state_file = tmp_path / "sysusb.state"
    state_file.write_text(
        json.dumps([{"usbguard_id": "15", "vid_pid": "1307:0165", "serial": "SYS001"}]),
        encoding="utf-8",
    )

    sample_usbguard = "\n".join([
        '11: block id 0951:1666 serial "BOOTKEY999" name "BootKey" via-port "3-1" with-interface 08:06:50',
        '12: block id 1234:5678 serial "BADUSB001" name "BadUSB" via-port "3-2" with-interface { 08:06:50 03:01:01 }',
        '13: block id 0781:5591 serial "SYSUSB002" name "SystemUSB" via-port "3-3" with-interface { 08:06:50 08:06:62 }',
        '14: reject id 04f2:b6fb serial "CAM001" name "Camera" via-port "3-7" with-interface { 0e:01:00 0e:02:00 }',
        '15: allow id 1307:0165 serial "SYS001" name "TempAllowed" via-port "3-4" with-interface 08:06:50',
        '16: block id 1234:9999 serial "SPOOF001" name "Fake with-interface 08:06:50" via-port "3-5" with-interface { 08:06:50 03:01:01 }',
    ])
    sample_lsblk = json.dumps({
        "blockdevices": [
            {
                "name": "nvme0n1",
                "kname": "nvme0n1",
                "tran": "nvme",
                "type": "disk",
                "children": [
                    {"name": "nvme0n1p1", "kname": "nvme0n1p1", "pkname": "nvme0n1", "type": "part", "fstype": "vfat", "label": "EFI", "mountpoint": None}
                ],
            },
            {
                "name": "sda",
                "kname": "sda",
                "tran": "usb",
                "type": "disk",
                "children": [
                    {"name": "sda1", "kname": "sda1", "pkname": "sda", "type": "part", "fstype": "exfat", "label": "UBUNTU26_0", "mountpoint": None},
                    {"name": "sda2", "kname": "sda2", "pkname": "sda", "type": "part", "fstype": "ext4", "label": "CG_BOOTKEY", "mountpoint": None},
                ],
            },
        ]
    })
    sample_findmnt = f"{mounted_dir.as_posix()} /dev/sdb1 exfat\n/boot/efi /dev/nvme0n1p1 vfat\n"

    p_snap = subprocess.run(
        [
            sys.executable,
            "-c",
            snap_code,
            str(bootkey_ledger),
            mounted_dir.parent.as_posix(),
            str(state_file),
            sample_usbguard,
            sample_lsblk,
            sample_findmnt,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    snap = json.loads(p_snap.stdout)
    # ID 11 (起動鍵), ID 12 (HID併設), ID 16 (name偽装 BadUSB) はすべて除外され ID 13 のみ残ること
    assert [b["id"] for b in snap["blocked_storage"]] == ["13"]
    assert snap["blocked_storage"][0]["via_port"] == "3-3"
    assert [a["id"] for a in snap["allowed_storage"]] == ["15"]
    assert snap["allowed_storage"][0]["temp_allowed"] is True
    assert [u["kname"] for u in snap["unmounted_partitions"]] == ["sda1"]
    assert len(snap["mounted_usb"]) == 1
    assert snap["mounted_usb"][0]["has_installer"] is True

    # 2. reblock_temp_allowed: シリアル一致保護・serial="" の via-port 保護・ID 再利用別デバイス誤ブロック防止
    reblock_code = _extract_python_heredoc(usb_cli_text, "reblock_temp_allowed")
    state2 = tmp_path / "sysusb2.state"
    state2.write_text(
        json.dumps([
            {"usbguard_id": "20", "vid_pid": "0781:5591", "serial": "DONE_SER", "via_port": "3-1"},
            {"usbguard_id": "21", "vid_pid": "1307:0165", "serial": "BUSY_SER", "via_port": "3-2"},
            {"usbguard_id": "22", "vid_pid": "090c:1000", "serial": "", "via_port": "3-3"},
            {"usbguard_id": "23", "vid_pid": "0781:5591", "serial": "OLD_SER", "via_port": "3-4"},
        ]),
        encoding="utf-8",
    )
    cur_ug = "\n".join([
        '20: allow id 0781:5591 serial "DONE_SER" via-port "3-1" with-interface 08:06:50',
        '21: allow id 1307:0165 serial "BUSY_SER" via-port "3-2" with-interface 08:06:50',
        '22: allow id 090c:1000 serial "" via-port "3-3" with-interface 08:06:50',
        '23: allow id 0781:5591 serial "APPROVED_OTHER" via-port "3-4" with-interface 08:06:50',
    ])
    cur_lsblk = json.dumps({
        "blockdevices": [
            {
                "name": "sdb",
                "kname": "sdb",
                "tran": "usb",
                "serial": "BUSY_SER",
                "children": [
                    {"name": "sdb1", "kname": "sdb1", "pkname": "sdb", "mountpoint": "/run/cleangate-usb/BUSY"}
                ],
            },
            {
                "name": "sdc",
                "kname": "sdc",
                "tran": "usb",
                "serial": "DONE_SER",
                "children": [
                    {"name": "sdc1", "kname": "sdc1", "pkname": "sdc", "mountpoint": None}
                ],
            },
            {
                "name": "sdd",
                "kname": "sdd",
                "tran": "usb",
                "serial": "",
                "children": [
                    {"name": "sdd1", "kname": "sdd1", "pkname": "sdd", "mountpoint": "/run/cleangate-usb/NOSERIAL"}
                ],
            },
        ]
    })
    sys_block_map = json.dumps({
        "sdb": "/sys/devices/pci0000:00/0000:00:14.0/usb3/3-2/3-2:1.0/host1/target1:0:0/1:0:0:0/block/sdb",
        "sdc": "/sys/devices/pci0000:00/0000:00:14.0/usb3/3-1/3-1:1.0/host2/target2:0:0/2:0:0:0/block/sdc",
        "sdd": "/sys/devices/pci0000:00/0000:00:14.0/usb3/3-3/3-3:1.0/host3/target3:0:0/3:0:0:0/block/sdd",
    })
    p_reb = subprocess.run(
        [sys.executable, "-c", reblock_code, str(state2), cur_ug, cur_lsblk, sys_block_map],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    plan = json.loads(p_reb.stdout)
    # ID 20 (未マウント済) のみ再ブロック対象、ID 21 (serial一致マウント中) & ID 22 (serial空だがvia-port 3-3マウント中) は保護、ID 23 (serial不一致の別承認USB) は誤ブロックしない
    assert plan["to_block"] == ["20"]
    assert [r["usbguard_id"] for r in plan["remaining"]] == ["21", "22"]

    # 3. スーパーフロッピー power-off 補完・allow-device 失敗ロールバック・bootkey-slots シリアル3重防御の確認
    assert '[ -z "$pk" ] && pk="$dev_short"' in usb_cli_text
    assert "remove_temp_allow_entry" in usb_cli_text
    assert "before_unmounted_json" in usb_cli_text
    assert 'ID_SERIAL_SHORT=' in usb_cli_text

    # 3. cmd_mount の inline python3 -c スニペット群が serial="" でもフィールドずれしないこと＆構文正常であること
    inline_snippets = _extract_all_python_inline_snippets(usb_cli_text)
    action_snippet = next(s for s in inline_snippets if '"allow_usbguard"' in s)
    sample_action = json.dumps(
        {
            "status": "allow_usbguard",
            "item": {
                "id": "14",
                "vid_pid": "0951:1666",
                "serial": "",
                "name": "SanDisk Ultra",
                "via_port": "1-2",
            },
        },
        ensure_ascii=False,
    )
    p_act = subprocess.run(
        [sys.executable, "-c", action_snippet],
        input=sample_action,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    act_lines = p_act.stdout.splitlines()
    assert act_lines == ["allow_usbguard", "14", "0951:1666", "", "SanDisk Ultra", "1-2"]

    before_snippet = next(s for s in inline_snippets if 'unmounted_partitions' in s and 'before = set' not in s)
    p_bef = subprocess.run(
        [sys.executable, "-c", before_snippet],
        input=json.dumps({"mounted_usb": [{"target": "/run/cleangate-usb/A"}], "unmounted_partitions": [{"kname": "sdb1"}]}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    assert p_bef.stdout.splitlines() == ["1", '["sdb1"]']


def test_kiosk_ime_test_script_renders_valid_bash_modes() -> None:
    """test-kiosk-ime.sh の安全性不変条件と全8モード(p1〜p8)構文正常生成を検証する."""
    ime_sh = KIOSK_DIR / "test-kiosk-ime.sh"
    assert ime_sh.is_file()
    ime_text = ime_sh.read_text(encoding="utf-8")
    inst_text = (PROJECT_ROOT / "cleangate-install.sh").read_text(encoding="utf-8")
    assert "/usr/local/sbin/cleangate-ime-test" in inst_text

    # セキュリティ・IBus アドレス解決・SIGPIPE 対策・p5〜p8 定義の不変条件（bash 不在環境でも常時検証）
    assert "/tmp/cleangate-ime-diag.txt" not in ime_text
    assert 'REPORT_DIR="/var/lib/cleangate/reports"' in ime_text
    assert 'install -o root -g root -m 0600 "$TMP_DIAG" "$DIAG_OUT"' in ime_text
    assert "O_NOFOLLOW" in ime_text
    assert "stat.S_ISREG" in ime_text
    assert 'sudo -H -u "$KIOSK_USER" python3' in ime_text
    assert "unix:*|tcp:*)" in ime_text
    assert "IBUS_DAEMON_PID=" in ime_text
    assert 'chrome_env+=(IBUS_ADDRESS="$IBUS_ADDR")' in ime_text
    assert "grep -m 10 -E" in ime_text
    assert "-u gdm -u gdm3" in ime_text
    assert "journalctl -b -1" in ime_text
    for expected_token in (
        'mode_label="p5:x11-xrefresh-sync"',
        'mode_label="p6:x11-xim-sync"',
        'mode_label="p7:x11-xim-only"',
        'mode_label="p8:wayland-gtk3-v3"',
        'IBUS_ENABLE_SYNC_MODE="1"',
        'GTK_IM_MODULE="xim"',
        "--wayland-text-input-version=3",
        "s1|shell-base-mode)",
        "s2|shell-unlock-is)",
        "s3|shell-dual-sources)",
        "s4|shell-no-kiosk-flag)",
        "s5|shell-hardened-unlock)",
        "KIOSK_IME_REPORT",
        "DCONF_PROFILE=cleangate-kiosk",
        "-u DCONF_PROFILE",
        "backup_originals_once",
        "BACKUP_MODE_FILE",
        "BACKUP_DCONF_CONF",
        "BACKUP_DCONF_LOCKS",
        'sync_kiosk_user_input_sources "[(\'ibus\', \'mozc-jp\'), (\'xkb\', \'jp\')]"',
        "sed -n '1,12p'",
        "sed -n '1,5p'",
        'if [ "$(basename -- "$USB_DIR")" = "CG_BOOTKEY" ]; then',
    ):
        assert expected_token in ime_text, f"Missing token in test-kiosk-ime.sh: {expected_token}"

    bash_exe = _find_usable_bash()
    if not bash_exe:
        return

    expected_markers = {
        "p1": ('IME_TEST_MODE="p1:x11-ibus-addr"', "--ozone-platform=x11", "--gtk-version=3", 'chrome_env+=(IBUS_ADDRESS="$IBUS_ADDR")'),
        "p2": ('IME_TEST_MODE="p2:wayland-gtk3-ibus"', "--ozone-platform=wayland", "--enable-wayland-ime", 'GTK_IM_MODULE="ibus"'),
        "p3": ('IME_TEST_MODE="p3:wayland-gtk3-noflag"', "--ozone-platform=wayland", "--gtk-version=3", 'GTK_IM_MODULE="ibus"'),
        "p4": ('IME_TEST_MODE="p4:x11-gtk3-xim"', "xrefresh", "/usr/libexec/ibus-x11", "--ozone-platform=x11"),
        "p5": ('IME_TEST_MODE="p5:x11-xrefresh-sync"', "xrefresh", 'IBUS_ENABLE_SYNC_MODE="1"', 'GTK_IM_MODULE="ibus"', "--ozone-platform=x11"),
        "p6": ('IME_TEST_MODE="p6:x11-xim-sync"', "xrefresh", "/usr/libexec/ibus-x11", 'IBUS_ENABLE_SYNC_MODE="1"', 'XMODIFIERS="@im=ibus"'),
        "p7": ('IME_TEST_MODE="p7:x11-xim-only"', "xrefresh", "/usr/libexec/ibus-x11", 'GTK_IM_MODULE="xim"', 'IBUS_ENABLE_SYNC_MODE="1"'),
        "p8": ('IME_TEST_MODE="p8:wayland-gtk3-v3"', "--ozone-platform=wayland", "--gtk-version=3", "--enable-wayland-ime", "--wayland-text-input-version=3", 'IBUS_ENABLE_SYNC_MODE="1"'),
    }
    for mode, markers in expected_markers.items():
        proc = subprocess.run(
            [bash_exe, str(ime_sh), "render", mode],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        assert proc.returncode == 0, f"render {mode} failed: {proc.stderr}"
        rendered = proc.stdout
        assert rendered.startswith("#!/usr/bin/env bash\n")
        for marker in markers:
            assert marker in rendered, f"Missing {marker!r} in mode {mode}"
        if mode == "p3":
            assert "--enable-wayland-ime" not in rendered
        if mode == "p5":
            assert "/usr/libexec/ibus-x11" not in rendered
            assert 'XMODIFIERS="@im=ibus"' not in rendered
        if mode == "p8":
            assert 'GTK_IM_MODULE=' not in rendered
        # 全モードで gnome-kiosk 本体の ibus-daemon 強制置換・空 IBUS_ADDRESS 無条件注入を行わないこと
        code_lines = [ln for ln in rendered.splitlines() if not ln.lstrip().startswith("#")]
        assert not any("ibus-daemon" in ln for ln in code_lines)
        assert not any("--kill-daemon" in ln for ln in code_lines)
        assert not any('IBUS_ADDRESS="$IBUS_ADDR" \\' in ln for ln in code_lines)
        chk = subprocess.run(
            [bash_exe, "-n"],
            input=rendered,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        assert chk.returncode == 0, f"bash -n failed for rendered mode {mode}: {chk.stderr}"

    shell_markers = {
        "s1": ('IME_TEST_MODE="s1"', 'TARGET_SOURCES="[(\'ibus\', \'mozc-jp\')]"', 'CHROME_WIN_FLAG="--kiosk"'),
        "s2": ('IME_TEST_MODE="s2"', 'TARGET_SOURCES="[(\'ibus\', \'mozc-jp\')]"', 'CHROME_WIN_FLAG="--kiosk"'),
        "s3": ('IME_TEST_MODE="s3"', 'TARGET_SOURCES="[(\'ibus\', \'mozc-jp\'), (\'xkb\', \'jp\')]"', 'CHROME_WIN_FLAG="--kiosk"'),
        "s4": ('IME_TEST_MODE="s4"', 'TARGET_SOURCES="[(\'ibus\', \'mozc-jp\')]"', 'CHROME_WIN_FLAG="--start-fullscreen"'),
        "s5": ('IME_TEST_MODE="s5"', 'TARGET_SOURCES="[(\'ibus\', \'mozc-jp\'), (\'xkb\', \'jp\')]"', 'CHROME_WIN_FLAG="--kiosk"'),
    }
    for smode, smarkers in shell_markers.items():
        proc_s = subprocess.run(
            [bash_exe, str(ime_sh), "render", smode],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        assert proc_s.returncode == 0, f"render {smode} failed: {proc_s.stderr}"
        rendered_s = proc_s.stdout
        assert rendered_s.startswith("#!/usr/bin/env bash\n")
        for sm in smarkers:
            assert sm in rendered_s, f"Missing {sm!r} in mode {smode}"
        chk_s = subprocess.run(
            [bash_exe, "-n"],
            input=rendered_s,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        assert chk_s.returncode == 0, f"bash -n failed for rendered mode {smode}: {chk_s.stderr}"
