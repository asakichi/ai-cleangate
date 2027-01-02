#!/usr/bin/env bash
# AI CleanGate キオスク化 (M2/M4): streamlit-svc 専用セキュア USB 自動マウント構築スクリプト
#
# - /etc/tmpfiles.d/cleangate-kiosk.conf で /run/cleangate-usb を作成
# - /usr/local/sbin/cleangate-usb-mount で承認済み USB を /run/cleangate-usb/<SAFE_LABEL> へ
#   noexec,nosuid,nodev,uid=streamlit-svc,gid=streamlit-svc,fmask=0077,dmask=0077 でマウント
# - 起動鍵 USB (LABEL=CG_BOOTKEY) は一切マウントしない
# - /etc/udev/rules.d/98-cleangate-usb-automount.rules で UDISKS_IGNORE="1" を付与し
#   キオスク表示ユーザー (cleangate) 側の自動マウント・直接閲覧を遮断
#
# Usage:
#   sudo bash scripts/kiosk/setup-usb-automount.sh enable [--svc-user streamlit-svc]
#   sudo bash scripts/kiosk/setup-usb-automount.sh disable
#   sudo bash scripts/kiosk/setup-usb-automount.sh status

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=scripts/kiosk/lib-kiosk.sh
source "$SCRIPT_DIR/lib-kiosk.sh"

MOUNT_BASE="/run/cleangate-usb"
TMPFILES_CONF="/etc/tmpfiles.d/cleangate-kiosk.conf"
MOUNT_HELPER="/usr/local/sbin/cleangate-usb-mount"
USB_CLI_BIN="/usr/local/sbin/cleangate-usb"
LEGACY_SYSUSB_BIN="/usr/local/sbin/cleangate-sysusb"
SYSTEMD_TEMPLATE="/etc/systemd/system/cleangate-usb-mount@.service"
UDEV_RULE="/etc/udev/rules.d/98-cleangate-usb-automount.rules"
SVC_USER="streamlit-svc"

usage() {
  cat <<'EOF'
AI CleanGate セキュア USB 自動マウント構築スクリプト (setup-usb-automount.sh)

使い方:
  sudo bash scripts/kiosk/setup-usb-automount.sh enable [--svc-user streamlit-svc]
      udev + systemd テンプレートにより、USB ストレージを /run/cleangate-usb/<LABEL> へ
      streamlit-svc 専用権限 (noexec,nosuid,nodev,fmask=0077,dmask=0077) で自動マウントする。

  sudo bash scripts/kiosk/setup-usb-automount.sh disable
      自動マウント udev ルール・systemd テンプレート・ヘルパーを撤去する。

  sudo bash scripts/kiosk/setup-usb-automount.sh status
      自動マウント設定と現在の /run/cleangate-usb 配下マウント状況を表示する。
EOF
}

write_mount_helper() {
  local svc_uid svc_gid tmp
  svc_uid="$(id -u "$SVC_USER")"
  svc_gid="$(id -g "$SVC_USER")"
  kiosk_mktemp tmp

  cat > "$tmp" <<EOF
#!/usr/bin/env bash
# AI CleanGate: streamlit-svc 専用セキュア USB マウントヘルパー
# Usage: cleangate-usb-mount {add|remove} <devname>

set -euo pipefail

ACTION="\${1:-}"
DEVNAME="\${2:-}"
MOUNT_BASE="${MOUNT_BASE}"
SVC_UID="${svc_uid}"
SVC_GID="${svc_gid}"
STATE_DIR="/run/cleangate-usb/.state"

if ! [[ "\$DEVNAME" =~ ^[A-Za-z0-9_.-]+\$ ]]; then
  echo "[ERROR] 不正なデバイス名です: \$DEVNAME" >&2
  exit 1
fi
DEVPATH="/dev/\$DEVNAME"

sanitize_label() {
  local raw="\$1"
  local safe
  safe="\$(printf '%s' "\$raw" | tr -cd 'A-Za-z0-9._-' | sed 's/^\.*//')"
  if [ -z "\$safe" ]; then
    safe="\$DEVNAME"
  fi
  printf '%s' "\${safe:0:48}"
}

cmd_add() {
  if [ ! -b "\$DEVPATH" ]; then
    exit 0
  fi
  local fs_type fs_label
  fs_type="\$(blkid -o value -s TYPE "\$DEVPATH" 2>/dev/null || true)"
  fs_label="\$(blkid -o value -s LABEL "\$DEVPATH" 2>/dev/null || true)"

  # 起動鍵 USB はマウント対象外（ラベル CG_BOOTKEY および起動鍵台帳のシリアル双方で遮断）
  if [ "\$fs_label" = "CG_BOOTKEY" ]; then
    exit 0
  fi
  local dev_serial=""
  dev_serial="\$(udevadm info --query=property --name="\$DEVPATH" 2>/dev/null | sed -n 's/^ID_SERIAL_SHORT=//p' | head -n 1 || true)"
  if [ -z "\$dev_serial" ] && command -v lsblk >/dev/null 2>&1; then
    dev_serial="\$(lsblk -no SERIAL "\$DEVPATH" 2>/dev/null | head -n 1 | tr -d '[:space:]' || true)"
  fi
  if [ -n "\$dev_serial" ] && [ -f /etc/cleangate/bootkey-slots.json ] && command -v python3 >/dev/null 2>&1; then
    if python3 - /etc/cleangate/bootkey-slots.json "\$dev_serial" <<'PYEOF'
import json, sys
from pathlib import Path
try:
    data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
except Exception:
    sys.exit(1)
target = sys.argv[2].strip()
slots_obj = data.get("slots") if isinstance(data, dict) else None
entries = slots_obj.values() if isinstance(slots_obj, dict) else (slots_obj if isinstance(slots_obj, list) else [])
for slot in entries:
    if isinstance(slot, dict):
        ser = str(slot.get("usb_serial") or slot.get("serial") or "").strip()
        if ser and ser == target:
            sys.exit(0)
sys.exit(1)
PYEOF
    then
      logger -t cleangate-usb-mount "Bootkey USB serial matched ledger; mount skipped: dev=\$DEVPATH" 2>/dev/null || true
      exit 0
    fi
  fi
  if [ -z "\$fs_type" ]; then
    exit 0
  fi

  mkdir -p "\$MOUNT_BASE" "\$STATE_DIR"
  chown root:"${SVC_USER}" "\$MOUNT_BASE"
  chmod 0750 "\$MOUNT_BASE"
  chmod 0700 "\$STATE_DIR"

  # 既にマウント済みなら何もしない
  if findmnt -rn -S "\$DEVPATH" >/dev/null 2>&1; then
    exit 0
  fi

  local base_name target_dir
  base_name="\$(sanitize_label "\$fs_label")"
  target_dir="\$MOUNT_BASE/\$base_name"
  if [ -d "\$target_dir" ] && mountpoint -q "\$target_dir" 2>/dev/null; then
    target_dir="\$MOUNT_BASE/\${base_name}_\${DEVNAME}"
  fi
  mkdir -p "\$target_dir"

  case "\$fs_type" in
    exfat)
      mount -t exfat -o "noexec,nosuid,nodev,uid=\${SVC_UID},gid=\${SVC_GID},fmask=0077,dmask=0077,iocharset=utf8" "\$DEVPATH" "\$target_dir"
      ;;
    vfat)
      mount -t vfat -o "noexec,nosuid,nodev,uid=\${SVC_UID},gid=\${SVC_GID},fmask=0077,dmask=0077,utf8=1" "\$DEVPATH" "\$target_dir"
      ;;
    ntfs|ntfs3)
      mount -o "noexec,nosuid,nodev,uid=\${SVC_UID},gid=\${SVC_GID},fmask=0077,dmask=0077" "\$DEVPATH" "\$target_dir"
      ;;
    *)
      rmdir "\$target_dir" 2>/dev/null || true
      logger -t cleangate-usb-mount "Unsupported filesystem skipped (exFAT/vFAT/NTFS only): dev=\$DEVPATH type=\$fs_type" 2>/dev/null || true
      exit 0
      ;;
  esac

  printf '%s\n' "\$target_dir" > "\$STATE_DIR/\${DEVNAME}.path"
  logger -t cleangate-usb-mount "Mounted \$DEVPATH (\$fs_type) -> \$target_dir (uid=\$SVC_UID)" 2>/dev/null || true
}

cmd_remove() {
  local state_file="\$STATE_DIR/\${DEVNAME}.path"
  local target_dir=""
  if [ -f "\$state_file" ]; then
    target_dir="\$(cat "\$state_file" 2>/dev/null || true)"
    rm -f "\$state_file"
  fi
  if [ -z "\$target_dir" ]; then
    target_dir="\$(findmnt -rn -S "\$DEVPATH" -o TARGET 2>/dev/null | head -n 1 || true)"
  fi
  if [ -n "\$target_dir" ] && [[ "\$target_dir" == "\$MOUNT_BASE/"* ]]; then
    if mountpoint -q "\$target_dir" 2>/dev/null; then
      umount -l "\$target_dir" 2>/dev/null || true
    fi
    rmdir "\$target_dir" 2>/dev/null || true
    logger -t cleangate-usb-mount "Unmounted \$DEVPATH from \$target_dir" 2>/dev/null || true
  fi
}

case "\$ACTION" in
  add) cmd_add ;;
  remove) cmd_remove ;;
  *) echo "Usage: \$0 {add|remove} <devname>" >&2; exit 1 ;;
esac
EOF

  install -o root -g root -m 0755 "$tmp" "$MOUNT_HELPER"
  rm -f "$tmp"
}

cmd_enable() {
  require_root
  if ! id "$SVC_USER" >/dev/null 2>&1; then
    echo "[ERROR] サービスユーザー $SVC_USER が存在しません。先に setup-kiosk-accounts.sh init を実行してください。" >&2
    exit 1
  fi

  echo "[1/4] tmpfiles.d ($TMPFILES_CONF) で $MOUNT_BASE (0750 root:$SVC_USER) を定義しています..."
  local tmp_tf
  kiosk_mktemp tmp_tf
  cat > "$tmp_tf" <<EOF
d ${MOUNT_BASE} 0750 root ${SVC_USER} -
EOF
  install -o root -g root -m 0644 "$tmp_tf" "$TMPFILES_CONF"
  rm -f "$tmp_tf"
  systemd-tmpfiles --create "$TMPFILES_CONF" 2>/dev/null || install -d -o root -g "$SVC_USER" -m 0750 "$MOUNT_BASE"
  chown root:"$SVC_USER" "$MOUNT_BASE"
  chmod 0750 "$MOUNT_BASE"

  echo "[2/4] マウントヘルパー ($MOUNT_HELPER) ＆ 保守用 USB 管理コマンド ($USB_CLI_BIN) を配置しています..."
  write_mount_helper
  if [ -f "$SCRIPT_DIR/cleangate-usb.sh" ]; then
    install -o root -g root -m 0755 "$SCRIPT_DIR/cleangate-usb.sh" "$USB_CLI_BIN"
  fi
  rm -f "$LEGACY_SYSUSB_BIN"

  echo "[3/4] systemd テンプレート ($SYSTEMD_TEMPLATE) を配置しています..."
  local tmp_svc
  kiosk_mktemp tmp_svc
  cat > "$tmp_svc" <<EOF
[Unit]
Description=AI CleanGate Secure USB Automount (%i)
BindsTo=dev-%i.device
After=dev-%i.device

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=${MOUNT_HELPER} add %i
ExecStop=${MOUNT_HELPER} remove %i
EOF
  install -o root -g root -m 0644 "$tmp_svc" "$SYSTEMD_TEMPLATE"
  rm -f "$tmp_svc"
  systemctl daemon-reload

  echo "[4/4] udev ルール ($UDEV_RULE) を配置・反映しています..."
  local tmp_udev
  kiosk_mktemp tmp_udev
  cat > "$tmp_udev" <<'EOF'
# AI CleanGate Kiosk: 承認済み USB ストレージを streamlit-svc 専用領域 (/run/cleangate-usb) へ自動マウント
# 起動鍵 USB (CG_BOOTKEY) は 99-cleangate-bootkey.rules に委ねて除外し、udisks2 側の一般マウントを抑止する
ACTION=="add", SUBSYSTEM=="block", ENV{ID_BUS}=="usb", ENV{ID_FS_USAGE}=="filesystem", ENV{ID_FS_LABEL}!="CG_BOOTKEY", ENV{UDISKS_IGNORE}="1", TAG+="systemd", ENV{SYSTEMD_WANTS}+="cleangate-usb-mount@%k.service"
ACTION=="change", SUBSYSTEM=="block", ENV{ID_BUS}=="usb", ENV{ID_FS_USAGE}=="filesystem", ENV{ID_FS_LABEL}!="CG_BOOTKEY", ENV{UDISKS_IGNORE}="1"
ACTION=="remove", SUBSYSTEM=="block", ENV{ID_BUS}=="usb", RUN+="/usr/local/sbin/cleangate-usb-mount remove %k"
EOF
  install -o root -g root -m 0644 "$tmp_udev" "$UDEV_RULE"
  rm -f "$tmp_udev"
  udevadm control --reload-rules

  echo ""
  echo "[完了] streamlit-svc 専用 USB 自動マウントを設定しました（マウント先: $MOUNT_BASE/<LABEL>）。"
}

cmd_disable() {
  require_root
  rm -f "$UDEV_RULE" "$SYSTEMD_TEMPLATE" "$MOUNT_HELPER" "$USB_CLI_BIN" "$LEGACY_SYSUSB_BIN" "$TMPFILES_CONF"
  udevadm control --reload-rules 2>/dev/null || true
  systemctl daemon-reload 2>/dev/null || true
  echo "[完了] セキュア USB 自動マウント設定を解除しました。"
}

cmd_status() {
  echo "=== AI CleanGate セキュア USB 自動マウント ステータス ==="
  printf "  udev ルール    : %s\n" "$([ -f "$UDEV_RULE" ] && echo "配置済み" || echo "未配置")"
  printf "  systemd 定義   : %s\n" "$([ -f "$SYSTEMD_TEMPLATE" ] && echo "配置済み" || echo "未配置")"
  printf "  ヘルパー       : %s\n" "$([ -x "$MOUNT_HELPER" ] && echo "配置済み" || echo "未配置")"
  printf "  USB管理コマンド: %s\n" "$([ -x "$USB_CLI_BIN" ] && echo "配置済み" || echo "未配置")"
  echo ""
  echo "--- $MOUNT_BASE 配下のマウント ---"
  if [ -d "$MOUNT_BASE" ]; then
    local mounts_out=""
    mounts_out="$(findmnt -rn -o TARGET,SOURCE,FSTYPE,OPTIONS 2>/dev/null | awk -v base="${MOUNT_BASE}/" 'index($1, base) == 1' || true)"
    if [ -n "$mounts_out" ]; then
      printf '%s\n' "$mounts_out"
    else
      echo "(マウント中の USB なし)"
    fi
  else
    echo "($MOUNT_BASE 未作成)"
  fi
}

SUBCMD="${1:-}"
shift || true

while [ $# -gt 0 ]; do
  case "$1" in
    --svc-user) require_opt_arg "$1" "$#"; SVC_USER="$2"; validate_username "$SVC_USER" "サービスユーザー名" --no-root; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[ERROR] 不明なオプション: $1" >&2; usage; exit 1 ;;
  esac
done

case "$SUBCMD" in
  enable) cmd_enable ;;
  disable) cmd_disable ;;
  status) cmd_status ;;
  -h|--help|help|"") usage ;;
  *) echo "[ERROR] 不明なサブコマンド: $SUBCMD" >&2; usage; exit 1 ;;
esac
