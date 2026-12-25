#!/usr/bin/env bash
# AI CleanGate 評価検証機用：通信遮断・自動更新停止 切り替えスクリプト
# Usage: sudo ./cleangate-airgap.sh {on|off|status}

set -u

BLACKLIST_CONF="/etc/modprobe.d/blacklist-cleangate-net.conf"

NET_SERVICES=(
  "NetworkManager.service"
  "wpa_supplicant.service"
  "bluetooth.service"
  "ModemManager.service"
)

UPDATE_SERVICES=(
  "apt-daily.timer"
  "apt-daily-upgrade.timer"
  "unattended-upgrades.service"
)

# src/network_status.py の LINUX_NET_MODULES と完全同期（全 21 種）
NET_MODULES=(
  "iwlmvm"
  "iwlwifi"
  "btusb"
  "btrtl"
  "btintel"
  "btbcm"
  "bluetooth"
  "r8169"
  "e1000e"
  "igc"
  "igb"
  "tg3"
  "realtek"
  "rtw88_core"
  "rtw89_core"
  "ath10k_core"
  "ath11k"
  "mt7921e"
  "cdc_ether"
  "r8152"
  "rndis_host"
)

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください。" >&2
    exit 1
  fi
}

enable_airgap() {
  require_root
  echo "=== AI CleanGate: エアギャップ（通信完全遮断・自動更新停止）モードを有効化します ==="

  echo "[1/5] 無線インターフェースをブロックしています (rfkill)..."
  rfkill block all 2>/dev/null || true

  echo "[2/5] 自動更新サービス・タイマーを停止・マスクしています..."
  for svc in "${UPDATE_SERVICES[@]}"; do
    systemctl disable --now "$svc" 2>/dev/null || true
    systemctl mask "$svc" 2>/dev/null || true
  done
  if command -v snap >/dev/null 2>&1; then
    snap refresh --hold=forever 2>/dev/null || true
  fi

  echo "[3/5] ネットワーク関連サービスを停止・マスクしています..."
  for svc in "${NET_SERVICES[@]}"; do
    systemctl disable --now "$svc" 2>/dev/null || true
    systemctl mask "$svc" 2>/dev/null || true
  done

  echo "[4/5] 通信カーネルモジュールを blacklist 化しています..."
  {
    echo "# AI CleanGate: 評価機 通信完全遮断（自動生成）"
    for mod in "${NET_MODULES[@]}"; do
      echo "blacklist $mod"
    done
  } > "$BLACKLIST_CONF"

  for mod in "${NET_MODULES[@]}"; do
    modprobe -r "$mod" 2>/dev/null || true
  done

  echo "[5/5] initramfs を更新しています..."
  update-initramfs -u

  echo ""
  echo "[完了] エアギャップモードを有効化しました。"
  echo "念のため 'sudo reboot' 後に 'sudo $0 status' で完全遮断を確認してください。"
}

disable_airgap() {
  require_root
  echo "=== AI CleanGate: エアギャップを解除（オンライン検証モードへ復帰）します ==="

  echo "[1/5] 通信カーネルモジュールの blacklist を解除しています..."
  rm -f "$BLACKLIST_CONF"

  echo "[2/5] initramfs を更新しています..."
  update-initramfs -u

  echo "[3/5] 無線ブロックを解除し、モジュールを再ロードしています..."
  rfkill unblock all 2>/dev/null || true
  for mod in "${NET_MODULES[@]}"; do
    modprobe "$mod" 2>/dev/null || true
  done

  echo "[4/5] ネットワーク関連サービスを復帰しています..."
  for svc in "${NET_SERVICES[@]}"; do
    systemctl unmask "$svc" 2>/dev/null || true
    systemctl enable --now "$svc" 2>/dev/null || true
  done

  echo "[5/5] 自動更新サービス・タイマーのマスクを解除しています..."
  for svc in "${UPDATE_SERVICES[@]}"; do
    systemctl unmask "$svc" 2>/dev/null || true
    systemctl enable --now "$svc" 2>/dev/null || true
  done
  if command -v snap >/dev/null 2>&1; then
    snap refresh --unhold 2>/dev/null || true
  fi

  echo ""
  echo "[完了] オンラインモードへ復帰しました（Wi-Fi 等が認識されない場合は 'sudo reboot' してください）。"
}

show_status() {
  echo "=== AI CleanGate 通信・更新ステータス ==="
  if [ -f "$BLACKLIST_CONF" ]; then
    echo "モード推定: [AIRGAP ON] ($BLACKLIST_CONF が存在)"
  else
    echo "モード推定: [ONLINE / AIRGAP OFF] ($BLACKLIST_CONF なし)"
  fi

  echo ""
  echo "--- ネットワークインターフェース (ip -br addr) ---"
  ip -br addr

  echo ""
  echo "--- ロード中の通信モジュール ---"
  local mod_regex loaded
  mod_regex="^($(IFS='|'; echo "${NET_MODULES[*]}"))\\b"
  loaded=$(lsmod | grep -E "$mod_regex" || true)
  if [ -z "$loaded" ]; then
    echo "(なし：完全遮断状態)"
  else
    echo "$loaded"
  fi

  echo ""
  echo "--- サービス状態 ---"
  for svc in "${NET_SERVICES[@]}" "${UPDATE_SERVICES[@]}"; do
    local active enabled
    active=$(systemctl is-active "$svc" 2>/dev/null || true)
    enabled=$(systemctl is-enabled "$svc" 2>/dev/null || true)
    printf "  %-30s active=%-10s enabled=%s\n" "$svc" "$active" "$enabled"
  done

  echo ""
  echo "--- rfkill ---"
  rfkill list 2>/dev/null || echo "(rfkill 出力なし)"
}

case "${1:-}" in
  on)
    enable_airgap
    ;;
  off)
    disable_airgap
    ;;
  status)
    show_status
    ;;
  *)
    echo "Usage: sudo $0 {on|off|status}" >&2
    exit 1
    ;;
esac
