#!/usr/bin/env bash
# AI CleanGate 評価検証機用：通信遮断・自動更新停止 切り替えスクリプト
# Usage: sudo ./cleangate-airgap.sh {on|off|status}

set -euo pipefail

BLACKLIST_CONF="/etc/modprobe.d/blacklist-cleangate-net.conf"
_AIRGAP_TMP_BLACKLIST=""

_cleanup_airgap_tmp() {
  if [ -n "${_AIRGAP_TMP_BLACKLIST:-}" ] && [ -e "$_AIRGAP_TMP_BLACKLIST" ]; then
    rm -f "$_AIRGAP_TMP_BLACKLIST" || true
  fi
  _AIRGAP_TMP_BLACKLIST=""
}
trap _cleanup_airgap_tmp EXIT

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

rebuild_initramfs_safe() {
  if command -v dracut >/dev/null 2>&1; then
    local running_kver
    running_kver="$(uname -r)"
    local kvers
    kvers="$(python3 - "$running_kver" <<'PYEOF'
from pathlib import Path
import sys

running = sys.argv[1]
boot = Path("/boot")
mods = Path("/lib/modules")
valid = []
if mods.is_dir():
    for d in sorted(mods.iterdir()):
        if not d.is_dir():
            continue
        k = d.name
        if (boot / f"vmlinuz-{k}").is_file() and (d / "modules.dep").is_file():
            valid.append(k)
if running in valid:
    valid.remove(running)
    valid.insert(0, running)
for k in valid:
    print(k)
PYEOF
)"
    if [ -n "$kvers" ]; then
      local built_count=0
      local running_built=0
      local kver rc
      while IFS= read -r kver; do
        [ -z "$kver" ] && continue
        echo "      dracut で initramfs を再生成しています: /boot/initrd.img-${kver}"
        rc=0
        dracut --force "/boot/initrd.img-${kver}" "$kver" || rc=$?
        if [ "$rc" -eq 0 ]; then
          built_count=$((built_count + 1))
          if [ "$kver" = "$running_kver" ]; then
            running_built=1
          fi
        else
          if [ "$kver" = "$running_kver" ]; then
            echo "[ERROR] 稼働中カーネル ($kver) の dracut initramfs 再生成に失敗しました (rc=$rc)。" >&2
            return 1
          fi
          echo "[WARN] 旧カーネル ($kver) の dracut initramfs 再生成に失敗しました（稼働カーネル: $running_kver）。" >&2
        fi
      done <<< "$kvers"
      if [ "$built_count" -eq 0 ] || { [ -n "$running_kver" ] && [ "$running_built" -eq 0 ]; }; then
        echo "[ERROR] 稼働中カーネル ($running_kver) の initramfs を再生成できませんでした。" >&2
        return 1
      fi
      return 0
    fi
  fi
  if ! command -v update-initramfs >/dev/null 2>&1; then
    echo "[ERROR] dracut / update-initramfs のいずれも利用できません。" >&2
    return 1
  fi
  update-initramfs -u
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
  install -d -o root -g root -m 0755 "$(dirname "$BLACKLIST_CONF")"
  _AIRGAP_TMP_BLACKLIST="$(mktemp "$(dirname "$BLACKLIST_CONF")/.blacklist-cleangate-net.XXXXXX")"
  {
    echo "# AI CleanGate: 評価機 通信完全遮断（自動生成）"
    for mod in "${NET_MODULES[@]}"; do
      echo "blacklist $mod"
    done
  } > "$_AIRGAP_TMP_BLACKLIST"
  chmod 0644 "$_AIRGAP_TMP_BLACKLIST"
  mv -f "$_AIRGAP_TMP_BLACKLIST" "$BLACKLIST_CONF"
  _AIRGAP_TMP_BLACKLIST=""

  for mod in "${NET_MODULES[@]}"; do
    modprobe -r "$mod" 2>/dev/null || true
  done

  echo "[5/5] initramfs およびファイアウォールを更新しています..."
  rebuild_initramfs_safe

  # キオスク用 nftables ルールが設定されていればループバック限定ルールを再適用
  if command -v nft >/dev/null 2>&1 && [ -f /etc/nftables.conf ] && grep -q 'table inet cleangate_kiosk' /etc/nftables.conf 2>/dev/null; then
    nft -f /etc/nftables.conf 2>/dev/null || true
    systemctl enable --now nftables.service 2>/dev/null || true
  fi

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
  rebuild_initramfs_safe

  # 保守時の一時オンライン接続を阻害しないよう、キオスク用 nftables を一時停止・無効化（再起動後も通信可）
  if command -v nft >/dev/null 2>&1 && nft list table inet cleangate_kiosk >/dev/null 2>&1; then
    nft delete table inet cleangate_kiosk 2>/dev/null || true
    systemctl disable --now nftables.service 2>/dev/null || true
    echo "      [INFO] 保守オンライン接続のため nftables (cleangate_kiosk) を一時解放・無効化しました（airgap on で自動復元されます）。"
  elif [ -f /etc/nftables.conf ] && grep -q 'table inet cleangate_kiosk' /etc/nftables.conf 2>/dev/null; then
    systemctl disable --now nftables.service 2>/dev/null || true
  fi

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
  ip -br addr || true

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
