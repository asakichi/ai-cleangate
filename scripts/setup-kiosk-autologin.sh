#!/usr/bin/env bash
# AI CleanGate: OS 自動ログイン（GDM3）・CleanGate 自動起動・日中スタンバイ復帰ロック整理スクリプト
# - 朝の電源 ON（起動鍵 USB で LUKS 復号）から AI CleanGate の個人 PIN 画面まで黒画面・OS パスワード手入力ゼロを実現
# - 既定では日中スタンバイ復帰時の OS 画面ロックを無効化し、認証を「起動鍵 USB + CleanGate 無操作 3 分自動ロック＆個人 PIN」へ一本化
#   （OS 側ロックを残したい場合は --keep-os-lock を指定）
#
# Usage:
#   sudo bash ~/ai-cleangate/scripts/setup-kiosk-autologin.sh enable  [target_user] [--keep-os-lock]
#   sudo bash ~/ai-cleangate/scripts/setup-kiosk-autologin.sh disable [target_user]
#   sudo bash ~/ai-cleangate/scripts/setup-kiosk-autologin.sh status  [target_user]

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
GDM_CONF="/etc/gdm3/custom.conf"
BACKUP_DIR="/etc/cleangate/backups"
GDM_ORIG_BACKUP="/etc/cleangate/backups/gdm3-custom.conf.orig"
DCONF_PROFILE="/etc/dconf/profile/user"
DCONF_LOCAL_DIR="/etc/dconf/db/local.d"
DCONF_KIOSK_CONF="/etc/dconf/db/local.d/10-cleangate-kiosk"
AUTOSTART_FILENAME="cleangate-ui-autostart.desktop"

usage() {
  cat << 'EOF'
AI CleanGate OS 自動ログイン・自動起動セットアップ (setup-kiosk-autologin.sh)

使い方:
  sudo bash scripts/setup-kiosk-autologin.sh enable [対象ユーザー名] [--keep-os-lock] [--force]
      GDM3 自動ログイン・CleanGate 自動起動・スタンバイ復帰ロック抑止（既定）を有効化

  sudo bash scripts/setup-kiosk-autologin.sh disable [対象ユーザー名] [--force]
      自動ログイン・自動起動・dconf ロック抑止を解除して初期状態へ戻す

  sudo bash scripts/setup-kiosk-autologin.sh status [対象ユーザー名]
      現在の自動ログイン・自動起動・ロック設定の状態を表示
EOF
}

guard_against_dedicated_kiosk() {
  local force_flag="${1:-0}"
  if [ "$force_flag" -eq 1 ]; then
    return 0
  fi
  if [ -f /usr/share/wayland-sessions/cleangate-kiosk.desktop ] || [ -d /etc/dconf/db/cleangate-kiosk.d ]; then
    echo "[ERROR] 専用キオスク構成（setup-gnome-kiosk.sh）が導入済みです。" >&2
    echo "        この旧デスクトップ用スクリプトを実行すると GDM3 / dconf 設定が競合破壊されます。" >&2
    echo "        専用キオスクの操作は scripts/kiosk/setup-gnome-kiosk.sh を使用してください（強制実行時は --force）。" >&2
    exit 1
  fi
}

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください。" >&2
    exit 1
  fi
}

resolve_target_user() {
  local raw="${1:-${SUDO_USER:-cleangate}}"
  if [ -z "$raw" ] || [ "$raw" = "root" ]; then
    echo "[ERROR] 対象業務ユーザーを指定してください（例: sudo bash $0 enable cleangate）。" >&2
    exit 1
  fi
  if ! [[ "$raw" =~ ^[a-z_][a-z0-9_-]*\$?$ ]]; then
    echo "[ERROR] ユーザー名の形式が不正です: $raw" >&2
    exit 1
  fi
  if ! id "$raw" >/dev/null 2>&1; then
    echo "[ERROR] 指定されたユーザーは OS に存在しません: $raw" >&2
    exit 1
  fi
  echo "$raw"
}

resolve_user_home() {
  local user="$1"
  getent passwd "$user" | cut -d: -f6
}

update_gdm_conf() {
  local mode="$1"
  local user="$2"
  if [ ! -f "$GDM_CONF" ]; then
    echo "[ERROR] GDM3 設定ファイルが見つかりません: $GDM_CONF" >&2
    exit 1
  fi

  install -d -o root -g root -m 0700 "$BACKUP_DIR"
  if [ ! -f "$GDM_ORIG_BACKUP" ]; then
    cp -p "$GDM_CONF" "$GDM_ORIG_BACKUP"
    chmod 0600 "$GDM_ORIG_BACKUP"
  fi
  cp -p "$GDM_CONF" "$BACKUP_DIR/gdm3-custom.conf.$(date +%Y%m%d_%H%M%S).bak"

  if [ "$mode" = "disable" ] && [ -f "$GDM_ORIG_BACKUP" ]; then
    cp -p "$GDM_ORIG_BACKUP" "$GDM_CONF"
    return 0
  fi

  python3 - "$GDM_CONF" "$mode" "$user" << 'PYEOF'
import re
import sys

conf_path, mode, user = sys.argv[1:4]
with open(conf_path, "r", encoding="utf-8", errors="replace") as fh:
    lines = fh.readlines()

out = []
in_daemon = False
daemon_found = False
wrote_keys = False

def emit_keys():
    if mode == "enable":
        return [
            "AutomaticLoginEnable=true\n",
            f"AutomaticLogin={user}\n",
        ]
    return [
        "AutomaticLoginEnable=false\n",
    ]

for raw in lines:
    stripped = raw.strip()
    if stripped.startswith("[") and stripped.endswith("]"):
        if in_daemon and not wrote_keys:
            out.extend(emit_keys())
            wrote_keys = True
        in_daemon = (stripped.lower() == "[daemon]")
        if in_daemon:
            daemon_found = True
        out.append(raw)
        continue

    if in_daemon and re.match(r"^\s*#?\s*AutomaticLogin(Enable)?\s*=", raw):
        if not wrote_keys:
            out.extend(emit_keys())
            wrote_keys = True
        continue

    out.append(raw)

if in_daemon and not wrote_keys:
    out.extend(emit_keys())
    wrote_keys = True

if not daemon_found:
    if out and not out[-1].endswith("\n"):
        out[-1] += "\n"
    out.append("\n[daemon]\n")
    out.extend(emit_keys())

with open(conf_path, "w", encoding="utf-8", newline="\n") as fh:
    fh.writelines(out)
PYEOF
}

install_autostart_entry() {
  local user="$1"
  local user_home="$2"
  local user_group
  user_group="$(id -gn "$user")"

  local bin_dir="$user_home/.local/bin"
  local autostart_dir="$user_home/.config/autostart"
  local launcher_dest="$bin_dir/launch-cleangate-ui.sh"
  local autostart_dest="$autostart_dir/$AUTOSTART_FILENAME"

  install -d -o "$user" -g "$user_group" -m 0755 "$bin_dir" "$user_home/.config" "$autostart_dir"

  if [ -f "$SCRIPT_DIR/launch-cleangate-ui.sh" ]; then
    local tmp_sh
    tmp_sh="$(mktemp)"
    tr -d '\r' < "$SCRIPT_DIR/launch-cleangate-ui.sh" > "$tmp_sh"
    install -o "$user" -g "$user_group" -m 0755 "$tmp_sh" "$launcher_dest"
    rm -f "$tmp_sh"
  elif [ ! -x "$launcher_dest" ]; then
    echo "[ERROR] 起動ランチャーが見つかりません: $launcher_dest" >&2
    exit 1
  fi

  local tmp_desk
  tmp_desk="$(mktemp)"
  cat > "$tmp_desk" << EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=AI CleanGate (自動起動)
Comment=ログイン直後に AI CleanGate を自動起動します
Exec=${launcher_dest} --autostart
Icon=${user_home}/ai-cleangate/assets/brand/cleangate-app-icon-green-256.png
Terminal=false
X-GNOME-Autostart-enabled=true
X-GNOME-Autostart-Delay=3
EOF
  install -o "$user" -g "$user_group" -m 0644 "$tmp_desk" "$autostart_dest"
  rm -f "$tmp_desk"
}

configure_dconf_suspend_lock() {
  local mode="$1"
  if [ "$mode" = "enable" ]; then
    install -d -o root -g root -m 0755 /etc/dconf/profile "$DCONF_LOCAL_DIR"
    if [ ! -f "$DCONF_PROFILE" ]; then
      printf 'user-db:user\nsystem-db:local\n' > "$DCONF_PROFILE"
      chmod 0644 "$DCONF_PROFILE"
    elif ! grep -q '^system-db:local$' "$DCONF_PROFILE"; then
      printf '\nsystem-db:local\n' >> "$DCONF_PROFILE"
    fi

    local tmp_dconf
    tmp_dconf="$(mktemp)"
    cat > "$tmp_dconf" << 'EOF'
# AI CleanGate: 日中スタンバイ復帰時の OS ロック抑止（認証は起動鍵 USB + アプリ個人 PIN へ一本化）
[org/gnome/desktop/screensaver]
lock-enabled=false
ubuntu-lock-on-suspend=false
EOF
    install -o root -g root -m 0644 "$tmp_dconf" "$DCONF_KIOSK_CONF"
    rm -f "$tmp_dconf"
  else
    rm -f "$DCONF_KIOSK_CONF"
  fi

  if command -v dconf >/dev/null 2>&1; then
    dconf update
  fi
}

cmd_enable() {
  require_root
  local target_arg=""
  local keep_os_lock=0
  local force_mode=0

  while [ $# -gt 0 ]; do
    case "$1" in
      --keep-os-lock) keep_os_lock=1; shift ;;
      --force) force_mode=1; shift ;;
      -*) echo "[ERROR] 不明なオプション: $1" >&2; usage; exit 1 ;;
      *) target_arg="$1"; shift ;;
    esac
  done

  guard_against_dedicated_kiosk "$force_mode"

  local user user_home
  user="$(resolve_target_user "$target_arg")"
  user_home="$(resolve_user_home "$user")"

  echo "=== AI CleanGate 自動ログイン・自動起動セットアップ (対象: $user) ==="
  echo "[1/3] GDM3 自動ログイン ($GDM_CONF) を設定しています..."
  update_gdm_conf "enable" "$user"

  echo "[2/3] AI CleanGate 自動起動 ($user_home/.config/autostart/$AUTOSTART_FILENAME) を配置しています..."
  install_autostart_entry "$user" "$user_home"

  if [ "$keep_os_lock" -eq 1 ]; then
    echo "[3/3] --keep-os-lock 指定のため OS スリープ復帰ロック設定は既定のまま維持します。"
  else
    echo "[3/3] 日中スタンバイ復帰時の OS ロックを抑止しています (dconf: $DCONF_KIOSK_CONF)..."
    configure_dconf_suspend_lock "enable"
  fi

  echo ""
  echo "[完了] OS 自動ログイン・AI CleanGate 自動起動の設定が完了しました。"
  echo "  再起動後、ログイン画面を経由せず AI CleanGate の個人 PIN 画面が自動で開くことを確認してください。"
  echo "  ※万一 GNOME キーリングのロック解除画面が表示された場合は、キーリング設定をご確認ください。"
}

cmd_disable() {
  require_root
  local target_arg=""
  local force_mode=0

  while [ $# -gt 0 ]; do
    case "$1" in
      --force) force_mode=1; shift ;;
      -*) echo "[ERROR] 不明なオプション: $1" >&2; usage; exit 1 ;;
      *) target_arg="$1"; shift ;;
    esac
  done

  guard_against_dedicated_kiosk "$force_mode"

  local user user_home
  user="$(resolve_target_user "$target_arg")"
  user_home="$(resolve_user_home "$user")"

  echo "=== AI CleanGate 自動ログイン・自動起動設定の解除 (対象: $user) ==="
  echo "[1/3] GDM3 自動ログインを解除しています..."
  update_gdm_conf "disable" "$user"

  echo "[2/3] AI CleanGate 自動起動エントリを削除しています..."
  rm -f "$user_home/.config/autostart/$AUTOSTART_FILENAME"

  echo "[3/3] dconf の OS ロック抑止設定を解除しています..."
  configure_dconf_suspend_lock "disable"

  echo ""
  echo "[完了] 手動ログイン・手動起動の初期状態へ戻しました。"
}

cmd_status() {
  local target_arg="${1:-}"
  local user user_home
  user="$(resolve_target_user "$target_arg")"
  user_home="$(resolve_user_home "$user")"

  echo "=== AI CleanGate 自動ログイン・自動起動ステータス (対象: $user) ==="
  if [ -f "$GDM_CONF" ]; then
    echo "--- $GDM_CONF (AutomaticLogin 関連) ---"
    grep -E '^\s*(\[daemon\]|AutomaticLogin)' "$GDM_CONF" || echo "(AutomaticLogin 未設定)"
  else
    echo "--- $GDM_CONF: 未検出 ---"
  fi
  echo ""
  printf "  自動起動エントリ (%s) : %s\n" \
    "$user_home/.config/autostart/$AUTOSTART_FILENAME" \
    "$([ -f "$user_home/.config/autostart/$AUTOSTART_FILENAME" ] && echo "配置済み" || echo "未配置")"
  printf "  OS ロック抑止    (%s) : %s\n" \
    "$DCONF_KIOSK_CONF" \
    "$([ -f "$DCONF_KIOSK_CONF" ] && echo "有効（CleanGate PIN へ一本化）" || echo "無効（OS 既定）")"
}

SUBCMD="${1:-}"
shift || true

case "$SUBCMD" in
  enable)
    cmd_enable "$@"
    ;;
  disable)
    cmd_disable "$@"
    ;;
  status)
    cmd_status "$@"
    ;;
  -h|--help|help|"")
    usage
    ;;
  *)
    echo "[ERROR] 不明なサブコマンド: $SUBCMD" >&2
    usage
    exit 1
    ;;
esac
