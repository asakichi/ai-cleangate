#!/usr/bin/env bash
# AI CleanGate キオスク化 (M5): 定量自動監査＆USB レポート出力スクリプト
#
# - 5 層多層防御（GRUB / OS・カーネル・USBGuard・3ユーザー / GNOME Kiosk / Chrome / Streamlit・systemd・privd）
#   の全主要チェックを自動評価し、PASS / WARN / FAIL サマリー付き Markdown レポートを保存する。
# - 接続中 USB があれば KIOSK_AUDIT_REPORT/ へ自動コピー＋sync する。
#
# Usage:
#   sudo bash scripts/kiosk/audit-kiosk.sh [--with-lynis] [--usb-dir /run/cleangate-usb/<USB>] [--report-dir /var/lib/cleangate/reports]

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=scripts/kiosk/lib-kiosk.sh
source "$SCRIPT_DIR/lib-kiosk.sh"

REPORT_DIR="/var/lib/cleangate/reports"
USB_DIR=""
WITH_LYNIS=0

PASS_COUNT=0
WARN_COUNT=0
FAIL_COUNT=0

usage() {
  cat <<'EOF'
AI CleanGate キオスク定量自動監査スクリプト (audit-kiosk.sh)

使い方:
  sudo bash scripts/kiosk/audit-kiosk.sh [--with-lynis] [--usb-dir <path>] [--report-dir <path>]

オプション:
  --with-lynis       Lynis クイックシステム監査も実行して Hardening index を記録する
  --usb-dir <path>   レポートコピー先の USB マウントパスを明示指定（省略時は自動検出）
  --report-dir <dir> ローカルレポート保存先（既定: /var/lib/cleangate/reports）
  -h, --help         このヘルプを表示
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --with-lynis) WITH_LYNIS=1; shift ;;
    --usb-dir) require_opt_arg "$1" "$#"; USB_DIR="$2"; shift 2 ;;
    --report-dir) require_opt_arg "$1" "$#"; REPORT_DIR="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[ERROR] 不明なオプション: $1" >&2; usage; exit 1 ;;
  esac
done

require_root

TS="$(date +%Y%m%d_%H%M%S)"
install -d -o root -g root -m 0700 "$REPORT_DIR"
REPORT_FILE="$REPORT_DIR/kiosk_audit_${TS}.md"
LATEST_FILE="$REPORT_DIR/kiosk_audit_latest.md"
umask 0077

record_result() {
  local level="$1"
  local area="$2"
  local item="$3"
  local detail="$4"
  case "$level" in
    PASS) PASS_COUNT=$((PASS_COUNT + 1)) ;;
    WARN) WARN_COUNT=$((WARN_COUNT + 1)) ;;
    FAIL) FAIL_COUNT=$((FAIL_COUNT + 1)) ;;
  esac
  local safe_area safe_item safe_detail
  safe_area="${area//|/\\|}"
  safe_item="${item//|/\\|}"
  safe_detail="${detail//|/\\|}"
  safe_detail="${safe_detail//$'\n'/ }"
  printf '| **%s** | %s | %s | %s |\n' "$level" "$safe_area" "$safe_item" "$safe_detail" >> "$REPORT_FILE"
  printf '[%-4s] [%s] %s: %s\n' "$level" "$area" "$item" "$detail"
}

cat > "$REPORT_FILE" <<EOF
# AI CleanGate キオスク定量監査レポート

- **実行日時 (JST)**: \`$(date '+%Y-%m-%d %H:%M:%S %z')\`
- **ホスト名**: \`$(hostname 2>/dev/null || echo unknown)\`
- **カーネル**: \`$(uname -r)\`

## チェック結果一覧

| 判定 | 層 | 監査項目 | 実測値・詳細 |
| :---: | :--- | :--- | :--- |
EOF

# --- 第 1 層: GRUB / ブート ---
if [ -f /etc/grub.d/40_custom ] && grep -q 'password_pbkdf2' /etc/grub.d/40_custom 2>/dev/null; then
  custom40_mode="$(stat -c '%a' /etc/grub.d/40_custom)"
  if [ "$custom40_mode" = "700" ] || [ "$custom40_mode" = "600" ]; then
    record_result PASS "L1:Boot" "GRUB2 PBKDF2 保護" "40_custom に password_pbkdf2 設定済 (mode=${custom40_mode})"
  else
    record_result FAIL "L1:Boot" "GRUB2 PBKDF2 保護" "40_custom の権限が過剰です (mode=${custom40_mode} / 必須 700 または 600)"
  fi
else
  record_result FAIL "L1:Boot" "GRUB2 PBKDF2 保護" "/etc/grub.d/40_custom に password_pbkdf2 未設定"
fi

if [ -r /boot/grub/grub.cfg ]; then
  grub_mode="$(stat -c '%a' /boot/grub/grub.cfg)"
  if [ "$grub_mode" = "600" ] || [ "$grub_mode" = "400" ]; then
    record_result PASS "L1:Boot" "grub.cfg 権限保護" "/boot/grub/grub.cfg mode=${grub_mode}"
  else
    record_result WARN "L1:Boot" "grub.cfg 権限保護" "/boot/grub/grub.cfg mode=${grub_mode} (推奨 600/400)"
  fi
  if python3 - /boot/grub/grub.cfg <<'PYEOF'
from pathlib import Path
import re, sys
txt = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
entries = re.findall(r"^\s*menuentry\s+['\"]([^'\"]+)['\"]([^\n{]*)\{", txt, re.MULTILINE)
norm = sum(1 for t, o in entries if "--unrestricted" in o and "recovery" not in t.lower() and "cleangate maintenance" not in t.lower())
rec_bad = sum(1 for t, o in entries if "--unrestricted" in o and ("recovery" in t.lower() or "リカバリ" in t))
sys.exit(0 if (norm >= 1 and rec_bad == 0) else 1)
PYEOF
  then
    record_result PASS "L1:Boot" "grub.cfg --unrestricted 分離" "通常起動のみ --unrestricted / リカバリー認証保護済"
  else
    record_result FAIL "L1:Boot" "grub.cfg --unrestricted 分離" "通常起動またはリカバリーの --unrestricted 設定異常"
  fi
fi

if [ -x /etc/grub.d/41_cleangate_maintenance ]; then
  record_result PASS "L1:Boot" "GRUB2 認証付き保守非常口" "/etc/grub.d/41_cleangate_maintenance 配置済"
else
  record_result WARN "L1:Boot" "GRUB2 認証付き保守非常口" "未配置"
fi

# --- 第 2 層: OS・アカウント・カーネル・USBGuard・通信 ---
if id cg-admin >/dev/null 2>&1 && id -nG cg-admin | tr ' ' '\n' | grep -qx sudo; then
  record_result PASS "L2:Account" "保守管理者 (cg-admin)" "存在・sudo 所属"
else
  record_result FAIL "L2:Account" "保守管理者 (cg-admin)" "未作成または sudo 非所属"
fi

if id streamlit-svc >/dev/null 2>&1; then
  record_result PASS "L2:Account" "アプリ実行専用 (streamlit-svc)" "$(id streamlit-svc)"
else
  record_result FAIL "L2:Account" "アプリ実行専用 (streamlit-svc)" "未作成"
fi

if id cleangate >/dev/null 2>&1; then
  bad_grps=()
  for g in sudo lxd adm cdrom dip plugdev lpadmin ollama docker kvm; do
    if id -nG cleangate | tr ' ' '\n' | grep -qx "$g"; then
      bad_grps+=("$g")
    fi
  done
  if [ "${#bad_grps[@]}" -eq 0 ]; then
    record_result PASS "L2:Account" "キオスクユーザー権限剥奪 (cleangate)" "過剰グループ 0 件 ($(id -nG cleangate))"
  else
    record_result FAIL "L2:Account" "キオスクユーザー権限剥奪 (cleangate)" "残存特権グループ: ${bad_grps[*]}"
  fi
else
  record_result FAIL "L2:Account" "キオスクユーザー (cleangate)" "未存在"
fi

if [ -d /opt/ai-cleangate ] && [ "$(stat -c '%U:%G' /opt/ai-cleangate)" = "root:root" ]; then
  record_result PASS "L2:FS" "/opt/ai-cleangate 所有権" "root:root mode=$(stat -c '%a' /opt/ai-cleangate)"
else
  record_result FAIL "L2:FS" "/opt/ai-cleangate 所有権" "未配置または root:root 以外"
fi

if [ -d /var/lib/cleangate/DATA ] && [ "$(stat -c '%U:%G %a' /var/lib/cleangate/DATA)" = "streamlit-svc:streamlit-svc 700" ]; then
  record_result PASS "L2:FS" "/var/lib/cleangate/DATA 隔離" "streamlit-svc:streamlit-svc mode=700"
else
  record_result FAIL "L2:FS" "/var/lib/cleangate/DATA 隔離" "所有権または 0700 不適合"
fi

# setup-os-hardening.sh と同期した全 6 sysctl カーネル保護項目を検証
sysctl_bad=()
for spec in \
  "kernel.sysrq=0" \
  "kernel.dmesg_restrict=1" \
  "kernel.kptr_restrict=2" \
  "kernel.yama.ptrace_scope=2" \
  "fs.protected_hardlinks=1" \
  "fs.protected_symlinks=1"; do
  k="${spec%%=*}"
  expected="${spec#*=}"
  actual="$(sysctl -n "$k" 2>/dev/null || echo '?')"
  if [ "$actual" != "$expected" ]; then
    sysctl_bad+=("${k}=${actual}(目標:${expected})")
  fi
done
if [ "${#sysctl_bad[@]}" -eq 0 ]; then
  record_result PASS "L2:Kernel" "カーネル sysctl 堅牢化 (全6項目)" "sysrq=0, dmesg_restrict=1, kptr_restrict=2, ptrace_scope=2, protected_hardlinks/symlinks=1"
else
  record_result FAIL "L2:Kernel" "カーネル sysctl 堅牢化 (全6項目)" "不適合: ${sysctl_bad[*]}"
fi

if systemctl is-active auditd.service >/dev/null 2>&1 && [ -f /etc/audit/rules.d/90-cleangate-kiosk.rules ]; then
  record_result PASS "L2:Audit" "auditd 改ざん監視" "auditd active / 90-cleangate-kiosk.rules 配置済"
else
  record_result WARN "L2:Audit" "auditd 改ざん監視" "active=$(systemctl is-active auditd.service 2>/dev/null || echo unknown) / rules=$([ -f /etc/audit/rules.d/90-cleangate-kiosk.rules ] && echo ok || echo missing)"
fi

if [ -f /etc/systemd/logind.conf.d/99-cleangate-kiosk.conf ] && grep -q '^NAutoVTs=0$' /etc/systemd/logind.conf.d/99-cleangate-kiosk.conf; then
  record_result PASS "L2:VT" "logind VT 制限" "NAutoVTs=0 設定済"
else
  record_result FAIL "L2:VT" "logind VT 制限" "未設定"
fi

if [ -f /etc/dconf/db/local.d/locks/20-cleangate-kiosk-lockdown ]; then
  record_result PASS "L2:VT" "dconf VT/a11y/画面ロック 共通ロック" "ロックファイル配置済"
else
  record_result FAIL "L2:VT" "dconf VT/a11y/画面ロック 共通ロック" "未配置"
fi

if systemctl is-active usbguard.service >/dev/null 2>&1 && [ -f /etc/usbguard/rules.conf ] && [ "$(stat -c '%a' /etc/usbguard/rules.conf)" = "600" ]; then
  record_result PASS "L2:USB" "USBGuard 稼働＆権限" "active, rules.conf mode=600"
else
  record_result WARN "L2:USB" "USBGuard 稼働＆権限" "active=$(systemctl is-active usbguard.service 2>/dev/null || echo unknown)"
fi

if [ -f /etc/udev/rules.d/98-cleangate-usb-automount.rules ]; then
  if [ -d /run/cleangate-usb ] && [ "$(stat -c '%U:%G %a' /run/cleangate-usb)" = "root:streamlit-svc 750" ]; then
    record_result PASS "L2:USB" "セキュア USB 自動マウント" "98-cleangate-usb-automount.rules 配置済 (/run/cleangate-usb root:streamlit-svc 750)"
  else
    record_result WARN "L2:USB" "セキュア USB 自動マウント" "udev ルール有、/run/cleangate-usb 権限要確認"
  fi
else
  record_result FAIL "L2:USB" "セキュア USB 自動マウント" "未配置"
fi

if command -v nft >/dev/null 2>&1 && nft list table inet cleangate_kiosk >/dev/null 2>&1; then
  record_result PASS "L2:Net" "nftables ループバック限定" "table inet cleangate_kiosk 適用済"
else
  record_result FAIL "L2:Net" "nftables ループバック限定" "未適用"
fi

if [ -f /etc/modprobe.d/blacklist-cleangate-net.conf ]; then
  record_result PASS "L2:Net" "外部通信モジュール遮断 (airgap)" "blacklist-cleangate-net.conf 存在"
else
  record_result FAIL "L2:Net" "外部通信モジュール遮断 (airgap)" "未適用"
fi

for svc in avahi-daemon.socket avahi-daemon.service cups.socket cups.service cups-browsed.service chrony.service systemd-timesyncd.service; do
  st="$(systemctl is-active "$svc" 2>/dev/null || echo inactive)"
  if [ "$st" != "active" ]; then
    record_result PASS "L2:Service" "不要サービス停止 ($svc)" "active=$st"
  else
    record_result WARN "L2:Service" "不要サービス停止 ($svc)" "稼働中 (active)"
  fi
done

# --- 第 3 層: ロックダウン済み GNOME Shell Wayland キオスクセッション ---
if [ -r /var/lib/AccountsService/users/cleangate ] && grep -q '^Session=cleangate-kiosk$' /var/lib/AccountsService/users/cleangate; then
  record_result PASS "L3:Wayland" "キオスクセッション設定" "cleangate -> cleangate-kiosk (ロックダウン GNOME Shell 50)"
else
  record_result FAIL "L3:Wayland" "キオスクセッション設定" "cleangate-kiosk 未設定"
fi

KIOSK_MODE_JSON="/usr/share/gnome-shell/modes/cleangate-kiosk.json"
if [ -f /usr/share/wayland-sessions/cleangate-kiosk.desktop ] && \
   [ -f /usr/share/gnome-session/sessions/cleangate-kiosk.session ] && \
   grep -q '^\[GNOME Session\]$' /usr/share/gnome-session/sessions/cleangate-kiosk.session && \
   [ -f "$KIOSK_MODE_JSON" ] && python3 - "$KIOSK_MODE_JSON" <<'PYEOF'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
assert d.get("parentMode") == "user"
assert d.get("hasOverview") is False
assert d.get("hasRunDialog") is False
assert d.get("hasWorkspaces") is False
assert d.get("hasNotifications") is False
assert d.get("hasWmMenus") is False
assert d.get("allowExtensions") is False
assert d.get("allowSettings") is False
assert d.get("allowScreencast") is False
assert d.get("showWelcomeDialog") is False
assert d.get("enabledExtensions") == []
assert d.get("components") == []
panel = d.get("panel", {})
assert panel.get("left") == []
assert panel.get("center") == []
assert panel.get("right") == ["keyboard"]
PYEOF
then
  record_result PASS "L3:Wayland" "GNOME Shell キオスクモード JSON" "Overview/RunDialog/Workspaces/Notifications/WmMenus/Extensions/Settings/Components 全遮断 PASS"
else
  record_result FAIL "L3:Wayland" "GNOME Shell キオスクモード JSON" "cleangate-kiosk.desktop またはモード JSON 不適合"
fi

panel_tool_bad=()
for bin in /usr/lib/mozc/mozc_tool /usr/bin/gkbd-keyboard-display; do
  if [ -f "$bin" ]; then
    st_bin="$(stat -c '%U:%G %a' "$bin" 2>/dev/null || echo 'unknown')"
    if [ "$st_bin" != "root:sudo 750" ]; then
      panel_tool_bad+=("${bin}(${st_bin})")
    fi
  fi
done
if [ "${#panel_tool_bad[@]}" -eq 0 ]; then
  record_result PASS "L3:Wayland" "パネル付随 GUI ツール実行制限" "mozc_tool / gkbd-keyboard-display は root:sudo 750 (cleangate 実行不可) または未存在"
else
  record_result FAIL "L3:Wayland" "パネル付随 GUI ツール実行制限" "実行制限不適合: ${panel_tool_bad[*]}"
fi

if [ -f /usr/local/libexec/cleangate-kiosk/session.sh ] && \
   [ "$(stat -c '%U:%G %a' /usr/local/libexec/cleangate-kiosk/session.sh)" = "root:root 755" ] && \
   [ -f /usr/local/libexec/cleangate-kiosk/start-session.sh ] && \
   [ "$(stat -c '%U:%G %a' /usr/local/libexec/cleangate-kiosk/start-session.sh)" = "root:root 755" ] && \
   [ -f /etc/systemd/user/gnome-session@cleangate-kiosk.target.d/session.conf ] && \
   grep -q '^Requires=org.gnome.Shell@cleangate-kiosk.service$' /etc/systemd/user/gnome-session@cleangate-kiosk.target.d/session.conf && \
   [ -f /etc/systemd/user/org.gnome.Shell@cleangate-kiosk.service.d/dconf.conf ] && \
   grep -q '^Environment=DCONF_PROFILE=cleangate-kiosk$' /etc/systemd/user/org.gnome.Shell@cleangate-kiosk.service.d/dconf.conf && \
   [ -f /etc/systemd/user/cleangate-kiosk-app.service ] && \
   grep -q '^ExecStart=/usr/local/libexec/cleangate-kiosk/session.sh$' /etc/systemd/user/cleangate-kiosk-app.service; then
  if [ ! -e /home/cleangate/.config/systemd/user/org.gnome.Kiosk.Script.service ] && \
     [ ! -e /home/cleangate/.config/systemd/user/org.gnome.Kiosk.Script.service.d ] && \
     [ ! -e /home/cleangate/.config/systemd/user/cleangate-kiosk-app.service ] && \
     [ ! -e /home/cleangate/.config/systemd/user/cleangate-kiosk-app.service.d ] && \
     [ ! -e /home/cleangate/.config/systemd/user/org.gnome.Shell@.service ] && \
     [ ! -e /home/cleangate/.config/systemd/user/org.gnome.Shell@.service.d ] && \
     [ ! -e /home/cleangate/.config/systemd/user/org.gnome.Shell@cleangate-kiosk.service ] && \
     [ ! -e /home/cleangate/.config/systemd/user/org.gnome.Shell@cleangate-kiosk.service.d ] && \
     [ ! -e /home/cleangate/.config/systemd/user/gnome-session@.target ] && \
     [ ! -e /home/cleangate/.config/systemd/user/gnome-session@.target.d ] && \
     [ ! -e /home/cleangate/.config/systemd/user/gnome-session@cleangate-kiosk.target ] && \
     [ ! -e /home/cleangate/.config/systemd/user/gnome-session@cleangate-kiosk.target.d ]; then
    record_result PASS "L3:Wayland" "キオスクセッション改ざん保護" "systemd user unit + drop-in + start-session.sh + session.sh (root:root 755)・ユーザー上書きなし"
  else
    record_result FAIL "L3:Wayland" "キオスクセッション改ざん保護" "/home/cleangate/.config/systemd/user に不正な上書きユニットを検出"
  fi
else
  record_result FAIL "L3:Wayland" "キオスクセッション改ざん保護" "cleangate-kiosk systemd ユニットまたは起動スクリプト未配置"
fi

if [ -f /etc/dconf/profile/cleangate-kiosk ] && \
   [ -f /etc/dconf/db/cleangate-kiosk ] && \
   [ -f /etc/dconf/db/cleangate-kiosk.d/10-cleangate-kiosk-lockdown ] && \
   grep -qF "sources=[('ibus', 'mozc-jp'), ('xkb', 'jp')]" /etc/dconf/db/cleangate-kiosk.d/10-cleangate-kiosk-lockdown && \
   [ -f /etc/dconf/db/cleangate-kiosk.d/locks/10-cleangate-kiosk-lockdown ] && \
   [ -f /etc/systemd/user-environment-generators/90-cleangate-kiosk-dconf.sh ] && \
   [ "$(stat -c '%U:%G %a' /etc/systemd/user-environment-generators/90-cleangate-kiosk-dconf.sh)" = "root:root 755" ]; then
  record_result PASS "L3:Wayland" "cleangate 専用 dconf ロックダウン" "profile + コンパイル済 DB + locks + 2件input-sources + user-environment-generator (root:root 755) 配置済"
else
  record_result FAIL "L3:Wayland" "cleangate 専用 dconf ロックダウン" "専用 dconf プロファイル・コンパイル済 DB・ロック・2件input-sources・環境注入スクリプト不適合"
fi

if [ -r /etc/gdm3/custom.conf ] && grep -q '^AutomaticLoginEnable=true$' /etc/gdm3/custom.conf && grep -q '^AutomaticLogin=cleangate$' /etc/gdm3/custom.conf; then
  record_result PASS "L3:Wayland" "GDM3 キオスク自動ログイン" "AutomaticLoginEnable=true (cleangate)"
else
  record_result WARN "L3:Wayland" "GDM3 キオスク自動ログイン" "自動ログイン OFF（Stage 2 待機中または保守モード）"
fi

# --- 第 4 層: Google Chrome マネージドポリシー ---
CHROME_POLICY="/etc/opt/chrome/policies/managed/cleangate-kiosk.json"
if [ -f "$CHROME_POLICY" ] && python3 - "$CHROME_POLICY" <<'PYEOF'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
expected = {
    "DeveloperToolsAvailability": 2,
    "DownloadRestrictions": 3,
    "PrintingEnabled": False,
    "AllowFileSelectionDialogs": False,
    "EditBookmarksEnabled": False,
    "BookmarkBarEnabled": False,
    "PasswordManagerEnabled": False,
    "AutofillAddressEnabled": False,
    "AutofillCreditCardEnabled": False,
    "SavingBrowserHistoryDisabled": True,
    "IncognitoModeAvailability": 1,
    "BrowserAddPersonEnabled": False,
    "BrowserGuestModeEnabled": False,
    "BrowserSignin": 0,
    "DefaultNotificationsSetting": 2,
    "DefaultGeolocationSetting": 2,
    "DefaultWebUsbGuardSetting": 2,
    "DefaultWebBluetoothGuardSetting": 2,
    "VideoCaptureAllowed": False,
    "AudioCaptureAllowed": False,
    "TranslateEnabled": False,
    "SearchSuggestEnabled": False,
    "SpellCheckServiceEnabled": False,
    "MetricsReportingEnabled": False,
    "BackgroundModeEnabled": False,
}
for key, val in expected.items():
    assert d.get(key) == val, f"Chrome policy mismatch: {key}={d.get(key)!r} != {val!r}"
assert "http://127.0.0.1:8501" in d.get("URLAllowlist", [])
assert "ws://127.0.0.1:8501" in d.get("URLAllowlist", [])
for blocked in ("*", "chrome://*", "file://*", "view-source:*", "javascript:*"):
    assert blocked in d.get("URLBlocklist", []), f"Missing URLBlocklist: {blocked}"
PYEOF
then
  record_result PASS "L4:Browser" "Chrome マネージドポリシー" "全主要セキュリティキー (27項目) 検証 PASS ($CHROME_POLICY)"
else
  record_result FAIL "L4:Browser" "Chrome マネージドポリシー" "未配置または必須キー不適合"
fi

# --- 第 5 層: Streamlit / systemd サンドボックス / cleangate-privd ---
if systemctl is-active cleangate-privd.service >/dev/null 2>&1 && [ -S /run/cleangate-privd/control.sock ]; then
  sock_stat="$(stat -c '%U:%G %a' /run/cleangate-privd/control.sock)"
  if [ "$sock_stat" = "root:streamlit-svc 660" ]; then
    record_result PASS "L5:Privd" "cleangate-privd ソケット" "active ($sock_stat)"
  else
    record_result FAIL "L5:Privd" "cleangate-privd ソケット" "権限異常 ($sock_stat)"
  fi
else
  record_result FAIL "L5:Privd" "cleangate-privd ソケット" "未稼働またはソケット未存在"
fi

if systemctl is-active cleangate-app.service >/dev/null 2>&1 && python3 - <<'PYEOF'
import sys, urllib.request
for u in ("http://127.0.0.1:8501/_stcore/health", "http://127.0.0.1:8501"):
    try:
        with urllib.request.urlopen(u, timeout=2.0) as resp:
            if 200 <= resp.status < 500:
                sys.exit(0)
    except Exception:
        pass
sys.exit(1)
PYEOF
then
  record_result PASS "L5:App" "cleangate-app.service 稼働" "active / 127.0.0.1:8501 応答 OK"
else
  record_result FAIL "L5:App" "cleangate-app.service 稼働" "未稼働または 8501 無応答"
fi

if command -v systemd-analyze >/dev/null 2>&1 && [ -f /etc/systemd/system/cleangate-app.service ]; then
  sec_line="$(LC_ALL=C systemd-analyze security cleangate-app.service --no-pager 2>/dev/null | grep -E 'Overall exposure level' || true)"
  score="$(printf '%s' "$sec_line" | grep -oE '[0-9]+\.[0-9]+' | head -n 1 || echo '9.9')"
  if python3 -c "import sys; sys.exit(0 if float(sys.argv[1]) <= 4.0 else 1)" "$score"; then
    record_result PASS "L5:Sandbox" "systemd-analyze security スコア" "score=${score} (目標 <= 4.0)"
  else
    record_result WARN "L5:Sandbox" "systemd-analyze security スコア" "score=${score} (目標 <= 4.0 / 詳細要確認)"
  fi
fi

# --- リスニングポート・任意 Lynis ---
{
  echo ""
  echo "## サマリー"
  echo ""
  echo "- **PASS**: ${PASS_COUNT} 件"
  echo "- **WARN**: ${WARN_COUNT} 件"
  echo "- **FAIL**: ${FAIL_COUNT} 件"
  echo ""
  echo "## リスニングポート一覧 (ss -tulpn)"
  echo ""
  echo '```text'
  ss -tulpn 2>/dev/null || true
  echo '```'
} >> "$REPORT_FILE"

if [ "$WITH_LYNIS" -eq 1 ]; then
  if command -v lynis >/dev/null 2>&1; then
    echo "[INFO] Lynis クイック監査を実行しています..."
    {
      echo ""
      echo "## Lynis 監査サマリー"
      echo ""
      echo '```text'
      lynis audit system --quick --no-colors 2>&1 | grep -E '(Hardening index|Tests performed|Warnings|Suggestions)' || true
      echo '```'
    } >> "$REPORT_FILE"
  else
    echo "[WARN] --with-lynis が指定されましたが lynis コマンドが見つかりません。" >&2
  fi
fi

chmod 0600 "$REPORT_FILE"
cp -f "$REPORT_FILE" "$LATEST_FILE"
chmod 0600 "$LATEST_FILE"

# 接続中 USB へレポート自動コピー＋sync（共通 detect_safe_usb_dir 利用）
USB_TARGET="$(detect_safe_usb_dir "$USB_DIR" || true)"
if [ -n "$USB_TARGET" ]; then
  mkdir -p "$USB_TARGET/KIOSK_AUDIT_REPORT"
  cp -f "$REPORT_FILE" "$USB_TARGET/KIOSK_AUDIT_REPORT/"
  cp -f "$LATEST_FILE" "$USB_TARGET/KIOSK_AUDIT_REPORT/"
  sync
  echo ""
  echo "[OK] 監査レポートを USB へ保存しました: $USB_TARGET/KIOSK_AUDIT_REPORT/$(basename "$REPORT_FILE")"
fi

echo ""
echo "=== 監査完了: PASS=${PASS_COUNT} / WARN=${WARN_COUNT} / FAIL=${FAIL_COUNT} ==="
echo "  ローカル保存先: $REPORT_FILE"

if [ "$FAIL_COUNT" -gt 0 ]; then
  exit 2
fi
