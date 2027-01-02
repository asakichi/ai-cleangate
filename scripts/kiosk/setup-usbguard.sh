#!/usr/bin/env bash
# AI CleanGate キオスク化 (M2): USBGuard セットアップ＆ポリシー適用スクリプト
#
# - /usr/local/sbin/cleangate-usbguard を配置
# - /etc/usbguard/usbguard-daemon.conf を監査・既定拒否設定へ安全整備
# - 初期ポリシー生成・確認のうえ usbguard.service を有効化
# - disable 時は安全停止＋カーネル authorized_default=1 復元を保証
#
# Usage:
#   sudo bash scripts/kiosk/setup-usbguard.sh dry-run [--allow-internal-hid]
#   sudo bash scripts/kiosk/setup-usbguard.sh enable [--allow-internal-hid] [--enroll-connected] [--yes]
#   sudo bash scripts/kiosk/setup-usbguard.sh disable
#   sudo bash scripts/kiosk/setup-usbguard.sh status

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TOOL_SRC="$SCRIPT_DIR/cleangate-usbguard.sh"
TOOL_DEST="/usr/local/sbin/cleangate-usbguard"
DAEMON_CONF="/etc/usbguard/usbguard-daemon.conf"
BACKUP_DIR="/etc/cleangate/backups"

ALLOW_INTERNAL_HID=0
ENROLL_CONNECTED=0
ASSUME_YES=0

usage() {
  cat <<'EOF'
AI CleanGate USBGuard セットアップスクリプト (setup-usbguard.sh)

使い方:
  sudo bash scripts/kiosk/setup-usbguard.sh dry-run [--allow-internal-hid]
      生成される /etc/usbguard/rules.conf を事前表示（サービスは起動しない）。

  sudo bash scripts/kiosk/setup-usbguard.sh enable [--allow-internal-hid] [--enroll-connected] [--yes]
      cleangate-usbguard を配置し、ルール生成後に usbguard.service を有効化・起動する。
      --enroll-connected 指定時は現在接続中のデータ交換 USB を対話登録してから有効化する。

  sudo bash scripts/kiosk/setup-usbguard.sh disable
      USBGuard を停止・無効化し、全 USB ポートのカーネル認可を復元する。

  sudo bash scripts/kiosk/setup-usbguard.sh status
      現在の USBGuard 状態および承認台帳を表示する。
EOF
}

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください。" >&2
    exit 1
  fi
}

install_tool() {
  if [ ! -f "$TOOL_SRC" ]; then
    echo "[ERROR] 元スクリプトが見つかりません: $TOOL_SRC" >&2
    exit 1
  fi
  local tmp
  tmp="$(mktemp)"
  tr -d '\r' < "$TOOL_SRC" > "$tmp"
  install -o root -g root -m 0755 "$tmp" "$TOOL_DEST"
  rm -f "$tmp"
}

configure_daemon_conf() {
  if [ ! -f "$DAEMON_CONF" ]; then
    echo "[WARN] $DAEMON_CONF が見つかりません（usbguard パッケージ未導入の可能性）。" >&2
    return 0
  fi
  install -d -o root -g root -m 0700 "$BACKUP_DIR"
  [ ! -f "$BACKUP_DIR/usbguard-daemon.conf.orig" ] && cp -p "$DAEMON_CONF" "$BACKUP_DIR/usbguard-daemon.conf.orig"

  python3 - "$DAEMON_CONF" <<'PYEOF'
from pathlib import Path
import re
import sys

path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8", errors="replace")
desired = {
    "RuleFile": "/etc/usbguard/rules.conf",
    "ImplicitPolicyTarget": "block",
    "PresentDevicePolicy": "apply-policy",
    "PresentControllerPolicy": "apply-policy",
    "InsertedDevicePolicy": "apply-policy",
    "RestoreControllerDeviceState": "false",
    "AuditBackend": "LinuxAudit",
}
for key, val in desired.items():
    pat = re.compile(rf"^\s*#?\s*{re.escape(key)}\s*=.*$", re.MULTILINE)
    if pat.search(text):
        text = pat.sub(f"{key}={val}", text, count=1)
    else:
        text = text.rstrip("\n") + f"\n{key}={val}\n"
path.write_text(text, encoding="utf-8", newline="\n")
PYEOF
  chmod 0600 "$DAEMON_CONF"
}

cmd_dry_run() {
  require_root
  install_tool
  local args=(rebuild --dry-run)
  [ "$ALLOW_INTERNAL_HID" -eq 1 ] && args+=(--allow-internal-hid)
  "$TOOL_DEST" "${args[@]}"
}

cmd_enable() {
  require_root
  if ! command -v usbguard >/dev/null 2>&1; then
    echo "[ERROR] usbguard パッケージが導入されていません。先に kiosk-prep-eval.sh を実行してください。" >&2
    exit 1
  fi

  echo "[1/4] $TOOL_DEST を配置しています..."
  install_tool

  echo "[2/4] $DAEMON_CONF を監査・既定拒否設定へ更新しています..."
  configure_daemon_conf

  if [ "$ENROLL_CONNECTED" -eq 1 ]; then
    echo "[2.5/4] 接続中のデータ交換 USB をホワイトリスト登録します..."
    local enroll_args=(enroll)
    [ "$ASSUME_YES" -eq 1 ] && enroll_args+=(--non-interactive)
    "$TOOL_DEST" "${enroll_args[@]}" || echo "[WARN] 接続中 USB の自動登録をスキップしました（後で sudo cleangate-usbguard enroll で登録可能）。"
  fi

  echo "[3/4] /etc/usbguard/rules.conf を生成しています..."
  local rebuild_args=(rebuild)
  [ "$ALLOW_INTERNAL_HID" -eq 1 ] && rebuild_args+=(--allow-internal-hid)
  "$TOOL_DEST" "${rebuild_args[@]}"

  if [ "$ASSUME_YES" -ne 1 ]; then
    if [ ! -t 0 ]; then
      echo "[ERROR] 非対話環境で USBGuard を有効化する場合は --yes を明示指定してください。" >&2
      exit 1
    fi
    echo ""
    echo "--- 生成された /etc/usbguard/rules.conf ---"
    cat /etc/usbguard/rules.conf
    read -r -p "このルールで usbguard.service を有効化・起動しますか？ [y/N]: " ans
    if [[ ! "$ans" =~ ^[yY]$ ]]; then
      echo "中断しました（ルールのみ生成済み、usbguard.service は停止のまま）。"
      exit 0
    fi
  fi

  echo "[4/4] usbguard.service を有効化・起動しています..."
  systemctl enable usbguard.service
  systemctl restart usbguard.service
  # USBGuard 再起動直後の USB 再認識・自動マウント完了を待機（直後の監査レポート USB 出力安定化）
  udevadm settle --timeout=10 2>/dev/null || true
  sleep 2
  echo ""
  echo "[完了] USBGuard を有効化しました。承認 USB の追加・失効は 'sudo cleangate-usbguard enroll/revoke' を使用してください。"
}

cmd_disable() {
  require_root
  if [ -x "$TOOL_DEST" ]; then
    "$TOOL_DEST" emergency-disable
  else
    systemctl disable --now usbguard.service 2>/dev/null || true
    systemctl disable --now usbguard-dbus.service 2>/dev/null || true
    for p in /sys/bus/usb/devices/usb*/authorized_default; do
      [ -w "$p" ] && echo 1 > "$p" 2>/dev/null || true
    done
    for p in /sys/bus/usb/devices/*/authorized; do
      [ -w "$p" ] && echo 1 > "$p" 2>/dev/null || true
    done
  fi
}

cmd_status() {
  if [ -x "$TOOL_DEST" ]; then
    "$TOOL_DEST" status
  else
    bash "$TOOL_SRC" status
  fi
}

SUBCMD="${1:-}"
shift || true

while [ $# -gt 0 ]; do
  case "$1" in
    --allow-internal-hid) ALLOW_INTERNAL_HID=1; shift ;;
    --enroll-connected) ENROLL_CONNECTED=1; shift ;;
    --yes) ASSUME_YES=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[ERROR] 不明なオプション: $1" >&2; usage; exit 1 ;;
  esac
done

case "$SUBCMD" in
  dry-run) cmd_dry_run ;;
  enable) cmd_enable ;;
  disable) cmd_disable ;;
  status) cmd_status ;;
  -h|--help|help|"") usage ;;
  *) echo "[ERROR] 不明なサブコマンド: $SUBCMD" >&2; usage; exit 1 ;;
esac
