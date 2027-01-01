#!/usr/bin/env bash
# AI CleanGate キオスク化 (M1〜M5 統合): マスターセットアップ＆ロールバックオーケストレータ
#
# 既存評価機（Ubuntu Desktop 26.04.1 LTS）からの非破壊移行、および外販納品機の標準構築の両対応。
# ロックアウト防止のため、アカウント権限剥奪のみ Stage 2 (finalize-lockdown) へ分離する。
#
# Usage:
#   sudo bash scripts/kiosk/setup-kiosk-all.sh preflight
#   sudo bash scripts/kiosk/setup-kiosk-all.sh install [--source-dir <path>] [--skip-grub] [--skip-usbguard] [--allow-internal-hid] [--disable-ollama] [--yes]
#   sudo bash scripts/kiosk/setup-kiosk-all.sh finalize-lockdown [--yes]
#   sudo bash scripts/kiosk/setup-kiosk-all.sh status
#   sudo bash scripts/kiosk/setup-kiosk-all.sh rollback

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
LOG_DIR="/var/log/cleangate-kiosk-setup"
TS="$(date +%Y%m%d_%H%M%S)"
LOG_FILE="$LOG_DIR/kiosk_setup_${TS}.log"

SOURCE_DIR=""
SKIP_GRUB=0
SKIP_USBGUARD=0
ALLOW_INTERNAL_HID=0
DISABLE_OLLAMA=0
SKIP_CLEANUP=0
ASSUME_YES=0
USB_DIR=""

REQUIRED_PKGS=(
  gnome-kiosk
  gnome-kiosk-script-session
  google-chrome-stable
  usbguard
  nftables
  auditd
  udisks2
)

usage() {
  cat <<'EOF'
AI CleanGate キオスク統合セットアップ (setup-kiosk-all.sh)

使い方:
  sudo bash scripts/kiosk/setup-kiosk-all.sh preflight
      必須パッケージ・Wayland セッション定義・アプリ配置の事前確認のみ実行する。

  sudo bash scripts/kiosk/setup-kiosk-all.sh install [オプション]
      Stage 1: 3 アカウント作成＆移行 → USB 自動マウント → cleangate-privd/app 起動 →
      Chrome ポリシー → GNOME Kiosk (GDM 自動ログイン一時 OFF) → OS 堅牢化 → GRUB 保護 → USBGuard → 定量監査を一気通貫適用する。
      ※再起動時に確実に GDM ログイン画面で停止し cg-admin で直接ログインできるよう、
        Stage 1 完了時点では GDM 自動ログインを保留 (--defer-autologin) します。

  sudo bash scripts/kiosk/setup-kiosk-all.sh finalize-lockdown [--skip-cleanup] [--yes]
      Stage 2: cg-admin 実ログイン＆ sudo 動作確認後に実行。
      cleangate の特権グループ全剥奪 → Firefox＆旧ファイル掃除 → GDM 自動ログイン (cleangate) 有効化 → 最終定量監査を実行する。

  sudo bash scripts/kiosk/setup-kiosk-all.sh status
      全キオスク構成モジュールの状態を一括表示する。

  sudo bash scripts/kiosk/setup-kiosk-all.sh rollback
      非常用：キオスク設定を逆順で一括解除し、通常デスクトップ構成へ切り戻す。

オプション:
  --source-dir <path>   移行元アプリディレクトリ（既定: 自動検出）
  --skip-grub           GRUB2 パスワード保護をスキップ（後で単独実行可）
  --skip-usbguard       USBGuard 有効化をスキップ（後で単独実行可）
  --allow-internal-hid  内蔵 USB キーボード／タッチパネル（hardwired HID）を許可（外販機向け）
  --disable-ollama      ollama.service も停止・無効化（外販機向け。評価機では省略推奨）
  --skip-cleanup        Stage 2 の Firefox アンインストール・不要ファイル掃除をスキップ
  --usb-dir <path>      実行ログコピー先 USB パスを明示指定
  --yes                 確認プロンプトを自動承認
  -h, --help            このヘルプを表示
EOF
}

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください。" >&2
    exit 1
  fi
}

setup_logging() {
  mkdir -p "$LOG_DIR"
  chmod 0700 "$LOG_DIR"
  exec > >(tee -a "$LOG_FILE") 2>&1
}

export_log_to_usb() {
  local target=""
  if [ -n "$USB_DIR" ] && [ -d "$USB_DIR" ] && [ -w "$USB_DIR" ]; then
    target="$USB_DIR"
  else
    for base in /run/cleangate-usb "/run/media/${SUDO_USER:-${USER:-root}}" "/media/${SUDO_USER:-${USER:-root}}"; do
      if [ -d "$base" ]; then
        for d in "$base"/*; do
          if [ -d "$d" ] && [ -w "$d" ] && [ "$(basename "$d")" != "CG_BOOTKEY" ] && mountpoint -q "$d" 2>/dev/null; then
            target="$d"
            break 2
          fi
        done
      fi
    done
  fi
  if [ -n "$target" ]; then
    mkdir -p "$target/KIOSK_SETUP_REPORT"
    cp -f "$LOG_FILE" "$target/KIOSK_SETUP_REPORT/" 2>/dev/null || true
    sync
    echo "[OK] セットアップ実行ログを USB へ保存しました: $target/KIOSK_SETUP_REPORT/$(basename "$LOG_FILE")"
  fi
}

cmd_preflight() {
  echo "=== AI CleanGate キオスク事前チェック (preflight) ==="
  local missing=0
  for pkg in "${REQUIRED_PKGS[@]}"; do
    if dpkg-query -W -f='${Status}\n' "$pkg" 2>/dev/null | grep -q "install ok installed"; then
      printf "  [OK]   %-30s 導入済\n" "$pkg"
    else
      printf "  [MISS] %-30s 未導入\n" "$pkg"
      missing=$((missing + 1))
    fi
  done
  if [ -f /usr/share/wayland-sessions/gnome-kiosk-script-wayland.desktop ]; then
    echo "  [OK]   gnome-kiosk-script-wayland.desktop 存在"
  else
    echo "  [MISS] gnome-kiosk-script-wayland.desktop 不在"
    missing=$((missing + 1))
  fi
  if [ "$missing" -gt 0 ]; then
    echo "[ERROR] 必須前提が ${missing} 件不足しています。先に scripts/kiosk-prep-eval.sh を実行してください。" >&2
    exit 1
  fi
  echo "[PASS] キオスク導入の前提条件をすべて満たしています。"
}

cmd_install() {
  require_root
  setup_logging
  trap 'export_log_to_usb' EXIT

  echo "========================================================================"
  echo " AI CleanGate キオスク統合セットアップ (Stage 1) - $(date '+%Y-%m-%d %H:%M:%S %z')"
  echo "========================================================================"

  cmd_preflight

  echo ""
  echo ">>> [Step 1/8] 3 アカウント分離 ＆ /opt/ai-cleangate 移行"
  local acct_args=(init)
  [ -n "$SOURCE_DIR" ] && acct_args+=(--source-dir "$SOURCE_DIR")
  [ "$ASSUME_YES" -eq 1 ] && acct_args+=(--yes)
  bash "$SCRIPT_DIR/setup-kiosk-accounts.sh" "${acct_args[@]}"

  echo ""
  echo ">>> [Step 2/8] streamlit-svc 専用セキュア USB 自動マウント構築"
  bash "$SCRIPT_DIR/setup-usb-automount.sh" enable

  echo ""
  echo ">>> [Step 3/8] cleangate-privd ＆ cleangate-app.service 配置・起動検証"
  bash "$SCRIPT_DIR/setup-kiosk-services.sh" enable

  echo ""
  echo ">>> [Step 4/8] Google Chrome マネージドポリシー配置"
  bash "$SCRIPT_DIR/setup-chrome-policy.sh" enable

  echo ""
  echo ">>> [Step 5/8] GNOME Kiosk Wayland セッション ＆ 保守切替コマンド配置（GDM 自動ログインは Stage 2 まで保留）"
  bash "$SCRIPT_DIR/setup-gnome-kiosk.sh" enable --defer-autologin

  echo ""
  echo ">>> [Step 6/8] OS・カーネル・VT・dconf・nftables・auditd 堅牢化"
  local hard_args=(enable)
  [ "$DISABLE_OLLAMA" -eq 1 ] && hard_args+=(--disable-ollama)
  bash "$SCRIPT_DIR/setup-os-hardening.sh" "${hard_args[@]}"

  echo ""
  if [ "$SKIP_GRUB" -eq 1 ]; then
    echo ">>> [Step 7/8] GRUB2 パスワード保護（--skip-grub 指定によりスキップ）"
  else
    echo ">>> [Step 7/8] GRUB2 パスワード保護 ＆ 認証付き保守非常口配置"
    bash "$SCRIPT_DIR/setup-grub-lock.sh" enable
  fi

  echo ""
  if [ "$SKIP_USBGUARD" -eq 1 ]; then
    echo ">>> [Step 8/8] USBGuard ホワイトリスト適用（--skip-usbguard 指定によりスキップ）"
  else
    echo ">>> [Step 8/8] USBGuard ホワイトリスト適用"
    local usbg_args=(enable --enroll-connected)
    [ "$ALLOW_INTERNAL_HID" -eq 1 ] && usbg_args+=(--allow-internal-hid)
    [ "$ASSUME_YES" -eq 1 ] && usbg_args+=(--yes)
    bash "$SCRIPT_DIR/setup-usbguard.sh" "${usbg_args[@]}"
  fi

  # Step 7/8 で生成された GRUB / USBGuard 設定を auditd 監視へ最終反映
  if command -v augenrules >/dev/null 2>&1; then
    augenrules --load >/dev/null 2>&1 || true
  fi

  echo ""
  echo ">>> [監査] Stage 1 完了後の定量自動監査を実行しています..."
  local audit_args=()
  [ -n "$USB_DIR" ] && audit_args+=(--usb-dir "$USB_DIR")
  bash "$SCRIPT_DIR/audit-kiosk.sh" "${audit_args[@]}" || true

  echo ""
  echo "========================================================================"
  echo " [Stage 1 完了] 次の手順で Stage 2（最終ロックダウン ＆ 不要ファイル掃除）を完了してください:"
  echo "   1. sudo reboot で再起動（GDM ログイン画面で停止します）"
  echo "   2. 保守管理者 cg-admin でログインし、端末で以下を実行:"
  echo "        sudo bash /opt/ai-cleangate/scripts/kiosk/setup-kiosk-all.sh finalize-lockdown"
  echo "   3. sudo cleangate-airgap status を確認後、sudo reboot で完成版キオスク起動！"
  echo "========================================================================"
}

cmd_finalize_lockdown() {
  require_root
  setup_logging
  trap 'export_log_to_usb' EXIT

  echo "========================================================================"
  echo " AI CleanGate キオスク最終ロックダウン (Stage 2) - $(date '+%Y-%m-%d %H:%M:%S %z')"
  echo "========================================================================"

  echo ">>> [1/4] キオスクユーザー (cleangate) の過剰特権を全剥奪しています..."
  local args=(revoke-kiosk-privs)
  [ "$ASSUME_YES" -eq 1 ] && args+=(--yes)
  bash "$SCRIPT_DIR/setup-kiosk-accounts.sh" "${args[@]}"

  echo ""
  if [ "$SKIP_CLEANUP" -eq 1 ]; then
    echo ">>> [2/4] 不要パッケージ（Firefox）＆旧ファイル掃除（--skip-cleanup 指定によりスキップ）"
  else
    echo ">>> [2/4] 不要パッケージ（Firefox）＆旧ファイルを掃除しています..."
    bash "$SCRIPT_DIR/cleanup-legacy-eval.sh" run --yes
  fi

  echo ""
  echo ">>> [3/4] GDM3 キオスク自動ログイン (cleangate) を有効化しています..."
  if [ -x /usr/local/sbin/cleangate-exit-maintenance ]; then
    /usr/local/sbin/cleangate-exit-maintenance
  else
    bash "$SCRIPT_DIR/setup-gnome-kiosk.sh" enable
  fi

  echo ""
  echo ">>> [4/4] 最終定量監査を実行しています..."
  local audit_args=()
  [ -n "$USB_DIR" ] && audit_args+=(--usb-dir "$USB_DIR")
  bash "$SCRIPT_DIR/audit-kiosk.sh" "${audit_args[@]}"

  echo ""
  echo "========================================================================"
  echo " [Stage 2 完了] 完成版キオスク端末の構成が確定しました。"
  echo "   sudo cleangate-airgap status で遮断を確認後、sudo reboot でキオスク起動を確認してください。"
  echo "========================================================================"
}

cmd_status() {
  bash "$SCRIPT_DIR/setup-kiosk-accounts.sh" status
  echo ""
  bash "$SCRIPT_DIR/setup-kiosk-services.sh" status
  echo ""
  bash "$SCRIPT_DIR/setup-chrome-policy.sh" status
  echo ""
  bash "$SCRIPT_DIR/setup-gnome-kiosk.sh" status
  echo ""
  bash "$SCRIPT_DIR/setup-usb-automount.sh" status
  echo ""
  bash "$SCRIPT_DIR/setup-usbguard.sh" status
  echo ""
  bash "$SCRIPT_DIR/setup-os-hardening.sh" status
  echo ""
  bash "$SCRIPT_DIR/setup-grub-lock.sh" status
  echo ""
  bash "$SCRIPT_DIR/cleanup-legacy-eval.sh" status
}

cmd_rollback() {
  require_root
  setup_logging
  echo "=== AI CleanGate キオスク構成ロールバック（逆順解除） ==="
  bash "$SCRIPT_DIR/setup-usbguard.sh" disable || true
  bash "$SCRIPT_DIR/setup-os-hardening.sh" disable || true
  bash "$SCRIPT_DIR/setup-gnome-kiosk.sh" disable || true
  bash "$SCRIPT_DIR/setup-chrome-policy.sh" disable || true
  bash "$SCRIPT_DIR/setup-kiosk-services.sh" disable || true
  bash "$SCRIPT_DIR/setup-usb-automount.sh" disable || true
  echo ""
  echo "[完了] キオスク設定を解除しました（GRUB 保護も解除する場合は 'sudo bash $SCRIPT_DIR/setup-grub-lock.sh disable' を実行）。"
  echo "       永続データ (/var/lib/cleangate/DATA) は一切削除していません。"
}

SUBCMD="${1:-}"
shift || true

while [ $# -gt 0 ]; do
  case "$1" in
    --source-dir) SOURCE_DIR="${2:-}"; shift 2 ;;
    --skip-grub) SKIP_GRUB=1; shift ;;
    --skip-usbguard) SKIP_USBGUARD=1; shift ;;
    --allow-internal-hid) ALLOW_INTERNAL_HID=1; shift ;;
    --disable-ollama) DISABLE_OLLAMA=1; shift ;;
    --skip-cleanup) SKIP_CLEANUP=1; shift ;;
    --usb-dir) USB_DIR="${2:-}"; shift 2 ;;
    --yes) ASSUME_YES=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[ERROR] 不明なオプション: $1" >&2; usage; exit 1 ;;
  esac
done

case "$SUBCMD" in
  preflight) cmd_preflight ;;
  install) cmd_install ;;
  finalize-lockdown) cmd_finalize_lockdown ;;
  status) cmd_status ;;
  rollback) cmd_rollback ;;
  -h|--help|help|"") usage ;;
  *) echo "[ERROR] 不明なサブコマンド: $SUBCMD" >&2; usage; exit 1 ;;
esac
