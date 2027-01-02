#!/usr/bin/env bash
# AI CleanGate 評価機用：FTCS1000 タッチパッド 2本指スクロール恒久対策スクリプト
# - 共通リロードコマンド /usr/local/sbin/reload-touchpad の設置
#   (i2c_hid_acpi / i2c_hid / hid_multitouch の完全リロード＋power/control=on 再設定)
# - I2C ランタイム省電力 (autosuspend) の無効化 (udev)
# - サスペンド／ハイバネート復帰時の遅延自動リロードサービス有効化
# - 起動時の自動リロードサービス有効化
# Usage: sudo bash fix-touchpad-permanently.sh [--force]

set -euo pipefail

FORCE_APPLY=0
if [ "${1:-}" = "--force" ]; then
  FORCE_APPLY=1
fi

if [ "$(id -u)" -ne 0 ]; then
  echo "[ERROR] root 権限が必要です。sudo bash $0 で実行してください。" >&2
  exit 1
fi

# 対象ハードウェア (FTCS1000 / 2808:0102) 非搭載機への不要なドライバ再読込を防止
has_ftcs1000_device() {
  compgen -G "/sys/bus/i2c/devices/i2c-FTCS1000*" >/dev/null 2>&1 \
    || compgen -G "/sys/bus/hid/devices/*2808:0102*" >/dev/null 2>&1
}

if [ "$FORCE_APPLY" -ne 1 ] && ! has_ftcs1000_device; then
  echo "[SKIP] FTCS1000 (2808:0102) タッチパッドが検出されないため適用をスキップしました（強制適用は --force を指定）。"
  exit 0
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "[1/5] 共通リロードコマンド (/usr/local/sbin/reload-touchpad) を配置しています..."
cat > /usr/local/sbin/reload-touchpad << 'EOF'
#!/usr/bin/env bash
# AI CleanGate: FTCS1000 タッチパッド 2本指スクロール完全リロード
set -euo pipefail

DELAY="${1:-0}"
if [[ "$DELAY" =~ ^[0-9]+$ ]] && [ "$DELAY" -gt 0 ]; then
  sleep "$DELAY"
fi

if ! compgen -G "/sys/bus/i2c/devices/i2c-FTCS1000*" >/dev/null 2>&1 \
   && ! compgen -G "/sys/bus/hid/devices/*2808:0102*" >/dev/null 2>&1; then
  logger -t reload-touchpad "FTCS1000 device not present; skipping reload"
  exit 0
fi

logger -t reload-touchpad "Reloading i2c_hid_acpi / i2c_hid / hid_multitouch (delay=${DELAY}s)"
for mod in i2c_hid_acpi i2c_hid hid_multitouch; do
  modprobe -r "$mod" 2>/dev/null || true
done
sleep 1

if modprobe hid_multitouch && modprobe i2c_hid_acpi; then
  for p in /sys/bus/i2c/devices/i2c-FTCS1000*/power/control /sys/bus/hid/devices/*2808:0102*/power/control; do
    if [ -w "$p" ]; then
      echo on > "$p" 2>/dev/null || true
    fi
  done
  logger -t reload-touchpad "Touchpad reload succeeded"
else
  logger -t reload-touchpad "Touchpad reload failed"
  exit 1
fi
EOF
chmod 755 /usr/local/sbin/reload-touchpad

echo "[2/5] udev ルールを配置しています (FTCS1000 の省電力 autosuspend を無効化)..."
cat > /etc/udev/rules.d/99-ftcs1000-no-autosuspend.rules << 'EOF'
# AI CleanGate: Prevent FTCS1000 touchpad from dropping multitouch mode on runtime PM
ACTION=="add|change", SUBSYSTEM=="i2c", KERNEL=="i2c-FTCS1000*", TEST=="power/control", ATTR{power/control}="on"
ACTION=="add|change", SUBSYSTEM=="hid", KERNEL=="*:2808:0102.*", TEST=="power/control", ATTR{power/control}="on"
EOF

echo "[3/5] サスペンド／ハイバネート復帰時の自動リロードサービスを配置しています..."
# 二重実行を避けるため旧 systemd-sleep フックを削除
rm -f /usr/lib/systemd/system-sleep/reload-touchpad

cat > /etc/systemd/system/reload-touchpad-resume.service << 'EOF'
[Unit]
Description=Reload FTCS1000 TouchPad after suspend/hibernate
After=suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/reload-touchpad 2

[Install]
WantedBy=suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target
EOF

echo "[4/5] 起動時・復帰時サービスを有効化しています..."
if [ -f "$SCRIPT_DIR/reload-touchpad.service" ]; then
  cp "$SCRIPT_DIR/reload-touchpad.service" /etc/systemd/system/reload-touchpad.service
fi
systemctl daemon-reload
systemctl enable reload-touchpad.service >/dev/null 2>&1 || true
systemctl enable reload-touchpad-resume.service >/dev/null 2>&1 || true

echo "[5/5] 設定を即時反映しています..."
udevadm control --reload-rules
udevadm trigger --subsystem-match=i2c --subsystem-match=hid 2>/dev/null || true
/usr/local/sbin/reload-touchpad 0

echo ""
echo "[完了] タッチパッド省電力無効化＋起動時＆サスペンド復帰時（2秒遅延）完全リロードを設定しました。"
echo "※手動で復旧したい場合は 'sudo reload-touchpad' で実行できます。"
echo "※復帰時の実行ログは 'journalctl -t reload-touchpad -n 20 --no-pager' で確認できます。"
