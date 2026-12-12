#!/usr/bin/env bash
# AI CleanGate 評価機用：FTCS1000 タッチパッド 2本指スクロール恒久対策スクリプト
# - I2C ランタイム省電力 (autosuspend) の無効化 (udev)
# - スリープ復帰時の i2c_hid_acpi 自動リロード (systemd-sleep)
# - 起動時の自動リロードサービス有効化
# Usage: sudo bash fix-touchpad-permanently.sh

set -u

if [ "$(id -u)" -ne 0 ]; then
  echo "[ERROR] root 権限が必要です。sudo bash $0 で実行してください。" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "[1/4] udev ルールを配置しています (FTCS1000 の省電力 autosuspend を無効化)..."
cat > /etc/udev/rules.d/99-ftcs1000-no-autosuspend.rules << 'EOF'
# AI CleanGate: Prevent FTCS1000 touchpad from dropping multitouch mode on runtime PM
ACTION=="add|change", SUBSYSTEM=="i2c", KERNEL=="i2c-FTCS1000*", TEST=="power/control", ATTR{power/control}="on"
ACTION=="add|change", SUBSYSTEM=="hid", KERNEL=="*:2808:0102.*", TEST=="power/control", ATTR{power/control}="on"
EOF

echo "[2/4] スリープ復帰フックを配置しています..."
mkdir -p /usr/lib/systemd/system-sleep
cat > /usr/lib/systemd/system-sleep/reload-touchpad << 'EOF'
#!/bin/sh
case "$1" in
  post)
    modprobe -r i2c_hid_acpi 2>/dev/null || true
    sleep 1
    modprobe i2c_hid_acpi 2>/dev/null || true
    ;;
esac
EOF
chmod +x /usr/lib/systemd/system-sleep/reload-touchpad

echo "[3/4] 起動時リロードサービスを確認・有効化しています..."
if [ -f "$SCRIPT_DIR/reload-touchpad.service" ]; then
  cp "$SCRIPT_DIR/reload-touchpad.service" /etc/systemd/system/reload-touchpad.service
  systemctl daemon-reload
  systemctl enable reload-touchpad.service >/dev/null 2>&1 || true
fi

echo "[4/4] 設定を即時反映しています..."
udevadm control --reload-rules
udevadm trigger --subsystem-match=i2c --subsystem-match=hid 2>/dev/null || true

# 現在接続中の FTCS1000 にも即時 power/control=on を書き込み
for p in /sys/bus/i2c/devices/i2c-FTCS1000*/power/control /sys/bus/hid/devices/*2808:0102*/power/control; do
  if [ -w "$p" ]; then
    echo on > "$p" 2>/dev/null || true
  fi
done

modprobe -r i2c_hid_acpi 2>/dev/null || true
sleep 1
modprobe i2c_hid_acpi

echo ""
echo "[完了] タッチパッド省電力無効化＋スリープ復帰リロードを設定しました。"
