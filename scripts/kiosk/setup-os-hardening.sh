#!/usr/bin/env bash
# AI CleanGate キオスク化 (M2): OS・カーネル・VT・dconf・nftables・不要サービス・auditd 堅牢化スクリプト
#
# - sysctl: kernel.sysrq=0, dmesg_restrict=1, kptr_restrict=2, yama.ptrace_scope=2
# - logind: NAutoVTs=0, ReserveVT=0, HandlePowerKey=ignore, HandleLidSwitch=suspend
# - dconf ロック: Mutter Wayland VT切替 (switch-to-session-1..12)・WM/a11y ショートカット無効化
# - nftables: lo のみ許可・他すべて drop（cleangate-airgap off 時に自動一時緩和）
# - 不要サービス停止: avahi-daemon, cups, cups-browsed, chrony, systemd-timesyncd
#   （※ollama.service は既定で非破壊維持。外販納品時のみ --disable-ollama 指定可）
# - auditd: キオスク重要設定・アプリ本体・監査DB の改ざん監視ルール配置
#
# Usage:
#   sudo bash scripts/kiosk/setup-os-hardening.sh enable [--disable-ollama]
#   sudo bash scripts/kiosk/setup-os-hardening.sh sync-audit
#   sudo bash scripts/kiosk/setup-os-hardening.sh disable
#   sudo bash scripts/kiosk/setup-os-hardening.sh status

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
BACKUP_DIR="/etc/cleangate/backups"
SYSCTL_CONF="/etc/sysctl.d/99-cleangate-kiosk.conf"
LOGIND_DROPIN_DIR="/etc/systemd/logind.conf.d"
LOGIND_CONF="/etc/systemd/logind.conf.d/99-cleangate-kiosk.conf"
DCONF_PROFILE="/etc/dconf/profile/user"
DCONF_LOCAL_DIR="/etc/dconf/db/local.d"
DCONF_LOCKS_DIR="/etc/dconf/db/local.d/locks"
DCONF_LOCKDOWN_CONF="/etc/dconf/db/local.d/20-cleangate-kiosk-lockdown"
DCONF_LOCKDOWN_LOCKS="/etc/dconf/db/local.d/locks/20-cleangate-kiosk-lockdown"
NFT_CONF="/etc/nftables.conf"
AUDIT_RULES="/etc/audit/rules.d/90-cleangate-kiosk.rules"

DISABLE_OLLAMA=0

STOP_SERVICES=(
  "avahi-daemon.socket"
  "avahi-daemon.service"
  "cups.socket"
  "cups.service"
  "cups-browsed.service"
  "chrony.service"
  "systemd-timesyncd.service"
)

usage() {
  cat <<'EOF'
AI CleanGate OS 堅牢化スクリプト (setup-os-hardening.sh)

使い方:
  sudo bash scripts/kiosk/setup-os-hardening.sh enable [--disable-ollama]
      sysctl / logind / dconf ロック / nftables (lo限定) / 不要サービス停止 / auditd を一括適用する。
      ※ollama.service は評価機の第 2 段階ベンチマーク資産保護のため既定で非破壊維持します。
        外販納品時に停止したい場合のみ --disable-ollama を指定してください。

  sudo bash scripts/kiosk/setup-os-hardening.sh sync-audit
      auditd 改ざん監視ルール (/etc/audit/rules.d/90-cleangate-kiosk.rules) のみを安全に最新同期する
      （nftables / ollama.service 等の他設定には一切触れない）。

  sudo bash scripts/kiosk/setup-os-hardening.sh disable
      OS 堅牢化設定（sysctl / logind / dconf ロック / nftables / auditd）を解除する。

  sudo bash scripts/kiosk/setup-os-hardening.sh status
      各堅牢化項目の適用状況を表示する。
EOF
}

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください。" >&2
    exit 1
  fi
}

apply_sysctl() {
  local tmp
  tmp="$(mktemp)"
  cat > "$tmp" <<'EOF'
# AI CleanGate Kiosk Kernel Hardening
kernel.sysrq = 0
kernel.dmesg_restrict = 1
kernel.kptr_restrict = 2
kernel.yama.ptrace_scope = 2
fs.protected_hardlinks = 1
fs.protected_symlinks = 1
EOF
  install -o root -g root -m 0644 "$tmp" "$SYSCTL_CONF"
  rm -f "$tmp"
  sysctl --system >/dev/null 2>&1 || sysctl -p "$SYSCTL_CONF" >/dev/null 2>&1 || true
}

apply_logind() {
  install -d -o root -g root -m 0755 "$LOGIND_DROPIN_DIR"
  local tmp
  tmp="$(mktemp)"
  cat > "$tmp" <<'EOF'
# AI CleanGate Kiosk: VT切替・電源ボタン誤動作抑止（ノートPCフタ閉めサスペンドは維持）
[Login]
NAutoVTs=0
ReserveVT=0
HandlePowerKey=ignore
HandlePowerKeyLongPress=poweroff
HandleRebootKey=ignore
HandleSuspendKey=ignore
HandleHibernateKey=ignore
HandleLidSwitch=suspend
HandleLidSwitchExternalPower=suspend
EOF
  install -o root -g root -m 0644 "$tmp" "$LOGIND_CONF"
  rm -f "$tmp"
  # 実行中の GUI セッションを切断しないよう restart ではなく reload のみ試行する（次回起動で完全適用）
  systemctl reload systemd-logind.service 2>/dev/null || true
}

apply_dconf_lockdown() {
  install -d -o root -g root -m 0755 /etc/dconf/profile "$DCONF_LOCAL_DIR" "$DCONF_LOCKS_DIR"
  if [ ! -f "$DCONF_PROFILE" ]; then
    printf 'user-db:user\nsystem-db:local\n' > "$DCONF_PROFILE"
    chmod 0644 "$DCONF_PROFILE"
  elif ! grep -q '^system-db:local$' "$DCONF_PROFILE"; then
    printf '\nsystem-db:local\n' >> "$DCONF_PROFILE"
  fi

  local tmp_cfg tmp_lock
  tmp_cfg="$(mktemp)"
  tmp_lock="$(mktemp)"

  cat > "$tmp_cfg" <<'EOF'
# AI CleanGate Kiosk: Wayland VT切替・シェルショートカット・不要 a11y ショートカット無効化
[org/gnome/mutter]
overlay-key=''

[org/gnome/mutter/wayland/keybindings]
switch-to-session-1=@as []
switch-to-session-2=@as []
switch-to-session-3=@as []
switch-to-session-4=@as []
switch-to-session-5=@as []
switch-to-session-6=@as []
switch-to-session-7=@as []
switch-to-session-8=@as []
switch-to-session-9=@as []
switch-to-session-10=@as []
switch-to-session-11=@as []
switch-to-session-12=@as []

[org/gnome/desktop/wm/keybindings]
close=@as []
minimize=@as []
switch-applications=@as []
switch-windows=@as []
panel-main-menu=@as []
panel-run-dialog=@as []
show-desktop=@as []

[org/gnome/shell/keybindings]
toggle-overview=@as []
show-screen-recording-ui=@as []
show-screenshot-ui=@as []

[org/gnome/desktop/a11y/keyboard]
enable=false
stickykeys-enable=false
slowkeys-enable=false
bouncekeys-enable=false
togglekeys-enable=false

[org/gnome/desktop/a11y/applications]
screen-reader-enabled=false

[org/gnome/desktop/screensaver]
lock-enabled=false
ubuntu-lock-on-suspend=false
EOF

  cat > "$tmp_lock" <<'EOF'
/org/gnome/mutter/overlay-key
/org/gnome/mutter/wayland/keybindings/switch-to-session-1
/org/gnome/mutter/wayland/keybindings/switch-to-session-2
/org/gnome/mutter/wayland/keybindings/switch-to-session-3
/org/gnome/mutter/wayland/keybindings/switch-to-session-4
/org/gnome/mutter/wayland/keybindings/switch-to-session-5
/org/gnome/mutter/wayland/keybindings/switch-to-session-6
/org/gnome/mutter/wayland/keybindings/switch-to-session-7
/org/gnome/mutter/wayland/keybindings/switch-to-session-8
/org/gnome/mutter/wayland/keybindings/switch-to-session-9
/org/gnome/mutter/wayland/keybindings/switch-to-session-10
/org/gnome/mutter/wayland/keybindings/switch-to-session-11
/org/gnome/mutter/wayland/keybindings/switch-to-session-12
/org/gnome/desktop/wm/keybindings/close
/org/gnome/desktop/wm/keybindings/minimize
/org/gnome/desktop/wm/keybindings/switch-applications
/org/gnome/desktop/wm/keybindings/switch-windows
/org/gnome/desktop/wm/keybindings/panel-main-menu
/org/gnome/desktop/wm/keybindings/panel-run-dialog
/org/gnome/desktop/wm/keybindings/show-desktop
/org/gnome/shell/keybindings/toggle-overview
/org/gnome/shell/keybindings/show-screen-recording-ui
/org/gnome/shell/keybindings/show-screenshot-ui
/org/gnome/desktop/a11y/keyboard/enable
/org/gnome/desktop/a11y/keyboard/stickykeys-enable
/org/gnome/desktop/a11y/keyboard/slowkeys-enable
/org/gnome/desktop/a11y/keyboard/bouncekeys-enable
/org/gnome/desktop/a11y/keyboard/togglekeys-enable
/org/gnome/desktop/a11y/applications/screen-reader-enabled
/org/gnome/desktop/screensaver/lock-enabled
/org/gnome/desktop/screensaver/ubuntu-lock-on-suspend
EOF

  install -o root -g root -m 0644 "$tmp_cfg" "$DCONF_LOCKDOWN_CONF"
  install -o root -g root -m 0644 "$tmp_lock" "$DCONF_LOCKDOWN_LOCKS"
  rm -f "$tmp_cfg" "$tmp_lock"
  command -v dconf >/dev/null 2>&1 && dconf update
}

apply_nftables() {
  if ! command -v nft >/dev/null 2>&1; then
    echo "[WARN] nft コマンドが見つからないため nftables 設定をスキップします。" >&2
    return 0
  fi
  install -d -o root -g root -m 0700 "$BACKUP_DIR"
  if [ -f "$NFT_CONF" ] && [ ! -f "$BACKUP_DIR/nftables.conf.orig" ]; then
    cp -p "$NFT_CONF" "$BACKUP_DIR/nftables.conf.orig"
  fi

  local tmp
  tmp="$(mktemp)"
  cat > "$tmp" <<'EOF'
#!/usr/sbin/nft -f
# AI CleanGate Kiosk Firewall: loopback (127.0.0.1 / ::1) のみ許可、外部通信を全遮断

flush ruleset

table inet cleangate_kiosk {
    chain input {
        type filter hook input priority 0; policy drop;
        iifname "lo" accept
    }

    chain forward {
        type filter hook forward priority 0; policy drop;
    }

    chain output {
        type filter hook output priority 0; policy drop;
        oifname "lo" accept
    }
}
EOF
  install -o root -g root -m 0644 "$tmp" "$NFT_CONF"
  rm -f "$tmp"

  nft -c -f "$NFT_CONF"
  nft -f "$NFT_CONF"
  systemctl enable --now nftables.service 2>/dev/null || true
}

apply_unused_services() {
  for svc in "${STOP_SERVICES[@]}"; do
    if systemctl list-unit-files "$svc" --no-legend 2>/dev/null | grep -q .; then
      systemctl disable --now "$svc" 2>/dev/null || true
    fi
  done
  if [ "$DISABLE_OLLAMA" -eq 1 ]; then
    if systemctl list-unit-files ollama.service --no-legend 2>/dev/null | grep -q .; then
      systemctl disable --now ollama.service 2>/dev/null || true
      echo "      --disable-ollama 指定により ollama.service を停止・無効化しました。"
    fi
  else
    echo "      ollama.service は評価機の第 2 段階ベンチマーク資産保護のため非破壊維持します。"
  fi
}

apply_auditd_rules() {
  if ! command -v auditctl >/dev/null 2>&1; then
    echo "[WARN] auditd 未導入のため audit ルール配置をスキップします。" >&2
    return 0
  fi
  install -d -o root -g root -m 0750 /etc/audit/rules.d
  local tmp
  tmp="$(mktemp)"
  cat > "$tmp" <<'EOF'
# AI CleanGate Kiosk Audit Rules (ディレクトリ単位監視によりファイル再生成・inode置換後も監視を維持)
-w /etc/usbguard/ -p wa -k cleangate_usbguard
-w /etc/opt/chrome/policies/managed/ -p wa -k cleangate_chrome_policy
-w /etc/cleangate/ -p wa -k cleangate_config
-w /etc/grub.d/ -p wa -k cleangate_grub
-w /opt/ai-cleangate/app.py -p wa -k cleangate_app
-w /opt/ai-cleangate/.streamlit/ -p wa -k cleangate_streamlit_cfg
-w /usr/local/libexec/cleangate-privd/ -p wa -k cleangate_privd
-w /usr/local/libexec/cleangate-kiosk/ -p wa -k cleangate_kiosk_session
-w /etc/dconf/ -p wa -k cleangate_dconf
-w /etc/systemd/user/ -p wa -k cleangate_systemd_user
-w /etc/systemd/user-environment-generators/ -p wa -k cleangate_systemd_user_env
-w /usr/share/gnome-shell/modes/ -p wa -k cleangate_gnome_mode
-w /usr/share/gnome-session/sessions/ -p wa -k cleangate_gnome_session
-w /usr/share/wayland-sessions/ -p wa -k cleangate_wayland_sessions
-w /usr/local/sbin/cleangate-set-time -p x -k cleangate_clock_exec
-w /usr/local/sbin/cleangate-enter-maintenance -p x -k cleangate_maint_exec
EOF
  install -o root -g root -m 0640 "$tmp" "$AUDIT_RULES"
  rm -f "$tmp"

  systemctl enable --now auditd.service 2>/dev/null || true
  if command -v augenrules >/dev/null 2>&1; then
    augenrules --load >/dev/null 2>&1 || true
  fi
}

cmd_enable() {
  require_root
  echo "=== AI CleanGate OS 堅牢化適用 ==="
  echo "[1/6] sysctl カーネル保護 ($SYSCTL_CONF) を適用しています..."
  apply_sysctl
  echo "[2/6] systemd-logind VT・電源キー制限 ($LOGIND_CONF) を適用しています..."
  apply_logind
  echo "[3/6] dconf ロックダウン ($DCONF_LOCKDOWN_CONF) を適用しています..."
  apply_dconf_lockdown
  echo "[4/6] nftables ループバック限定ファイアウォール ($NFT_CONF) を適用しています..."
  apply_nftables
  echo "[5/6] 不要リスニングサービスを停止・無効化しています..."
  apply_unused_services
  echo "[6/6] auditd 改ざん監視ルール ($AUDIT_RULES) および cleangate-airgap 最新版を適用しています..."
  apply_auditd_rules
  if [ -f "$SCRIPT_DIR/../cleangate-airgap.sh" ]; then
    local tmp_ag
    tmp_ag="$(mktemp)"
    tr -d '\r' < "$SCRIPT_DIR/../cleangate-airgap.sh" > "$tmp_ag"
    install -o root -g root -m 0755 "$tmp_ag" /usr/local/sbin/cleangate-airgap
    rm -f "$tmp_ag"
  fi
  echo ""
  echo "[完了] OS 堅牢化を適用しました。"
}

cmd_sync_audit() {
  require_root
  apply_auditd_rules
  echo "[完了] auditd 改ざん監視ルール ($AUDIT_RULES) を最新へ同期しました。"
}

cmd_disable() {
  require_root
  echo "=== AI CleanGate OS 堅牢化解除 ==="
  rm -f "$SYSCTL_CONF" "$LOGIND_CONF" "$DCONF_LOCKDOWN_CONF" "$DCONF_LOCKDOWN_LOCKS" "$AUDIT_RULES"
  sysctl -w kernel.sysrq=176 >/dev/null 2>&1 || true
  command -v dconf >/dev/null 2>&1 && dconf update
  if command -v nft >/dev/null 2>&1; then
    nft delete table inet cleangate_kiosk 2>/dev/null || true
    if [ -f "$BACKUP_DIR/nftables.conf.orig" ]; then
      cp -p "$BACKUP_DIR/nftables.conf.orig" "$NFT_CONF"
    fi
    systemctl disable --now nftables.service 2>/dev/null || true
  fi
  if command -v augenrules >/dev/null 2>&1; then
    augenrules --load >/dev/null 2>&1 || true
  fi
  systemctl reload systemd-logind.service 2>/dev/null || true
  echo "[完了] OS 堅牢化設定を解除しました（不要サービスの再有効化が必要な場合は手動で行ってください）。"
}

cmd_status() {
  echo "=== AI CleanGate OS 堅牢化ステータス ==="
  printf "  kernel.sysrq      : %s\n" "$(sysctl -n kernel.sysrq 2>/dev/null || echo '?')"
  printf "  sysctl conf       : %s\n" "$([ -f "$SYSCTL_CONF" ] && echo "配置済み" || echo "未配置")"
  printf "  logind drop-in    : %s\n" "$([ -f "$LOGIND_CONF" ] && echo "配置済み" || echo "未配置")"
  printf "  dconf lockdown    : %s\n" "$([ -f "$DCONF_LOCKDOWN_LOCKS" ] && echo "ロック済み" || echo "未配置")"
  printf "  nftables service  : enabled=%s active=%s\n" \
    "$(systemctl is-enabled nftables.service 2>/dev/null || echo '?')" \
    "$(systemctl is-active nftables.service 2>/dev/null || echo '?')"
  printf "  auditd rules      : %s\n" "$([ -f "$AUDIT_RULES" ] && echo "配置済み" || echo "未配置")"
  echo ""
  echo "--- サービス状態 ---"
  for svc in "${STOP_SERVICES[@]}" "ollama.service"; do
    printf "  %-28s enabled=%-10s active=%s\n" \
      "$svc" \
      "$(systemctl is-enabled "$svc" 2>/dev/null || echo 'n/a')" \
      "$(systemctl is-active "$svc" 2>/dev/null || echo 'n/a')"
  done
}

SUBCMD="${1:-}"
shift || true

while [ $# -gt 0 ]; do
  case "$1" in
    --disable-ollama) DISABLE_OLLAMA=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[ERROR] 不明なオプション: $1" >&2; usage; exit 1 ;;
  esac
done

case "$SUBCMD" in
  enable) cmd_enable ;;
  sync-audit) cmd_sync_audit ;;
  disable) cmd_disable ;;
  status) cmd_status ;;
  -h|--help|help|"") usage ;;
  *) echo "[ERROR] 不明なサブコマンド: $SUBCMD" >&2; usage; exit 1 ;;
esac
