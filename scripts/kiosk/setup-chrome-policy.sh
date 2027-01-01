#!/usr/bin/env bash
# AI CleanGate キオスク化 (M3): Google Chrome マネージドポリシー一元設定スクリプト
#
# - /etc/opt/chrome/policies/managed/cleangate-kiosk.json を単一 JSON で強制適用
# - DevTools / ダウンロード / 印刷 / OSファイル選択ダイアログ / パスワード保存 /
#   履歴 / カメラ・マイク・WebUSB・Bluetooth / 任意URL遷移をすべて強制遮断
# - URLAllowlist は http://127.0.0.1:8501 および ws://127.0.0.1:8501 のみ許可
#
# Usage:
#   sudo bash scripts/kiosk/setup-chrome-policy.sh enable
#   sudo bash scripts/kiosk/setup-chrome-policy.sh disable
#   sudo bash scripts/kiosk/setup-chrome-policy.sh status

set -euo pipefail

POLICY_DIR="/etc/opt/chrome/policies/managed"
POLICY_FILE="/etc/opt/chrome/policies/managed/cleangate-kiosk.json"
TMP_POLICY=""

cleanup_tmp_policy() {
  if [ -n "${TMP_POLICY:-}" ] && [ -f "$TMP_POLICY" ]; then
    rm -f "$TMP_POLICY"
  fi
}
trap cleanup_tmp_policy EXIT

usage() {
  cat <<'EOF'
AI CleanGate Google Chrome マネージドポリシー設定スクリプト (setup-chrome-policy.sh)

使い方:
  sudo bash scripts/kiosk/setup-chrome-policy.sh enable
      /etc/opt/chrome/policies/managed/cleangate-kiosk.json を検証・配置する。

  sudo bash scripts/kiosk/setup-chrome-policy.sh disable
      マネージドポリシー JSON を削除する。

  sudo bash scripts/kiosk/setup-chrome-policy.sh status
      配置状態と JSON 整合性を表示する。
EOF
}

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください。" >&2
    exit 1
  fi
}

render_chrome_policy_json() {
  cat <<'EOF'
{
  "DeveloperToolsAvailability": 2,
  "DownloadRestrictions": 3,
  "PrintingEnabled": false,
  "AllowFileSelectionDialogs": false,
  "EditBookmarksEnabled": false,
  "BookmarkBarEnabled": false,
  "FullscreenAllowed": true,
  "PasswordManagerEnabled": false,
  "AutofillAddressEnabled": false,
  "AutofillCreditCardEnabled": false,
  "SavingBrowserHistoryDisabled": true,
  "IncognitoModeAvailability": 1,
  "BrowserAddPersonEnabled": false,
  "BrowserGuestModeEnabled": false,
  "BrowserSignin": 0,
  "DefaultNotificationsSetting": 2,
  "DefaultGeolocationSetting": 2,
  "DefaultWebUsbGuardSetting": 2,
  "DefaultWebBluetoothGuardSetting": 2,
  "VideoCaptureAllowed": false,
  "AudioCaptureAllowed": false,
  "TranslateEnabled": false,
  "SearchSuggestEnabled": false,
  "SpellCheckServiceEnabled": false,
  "MetricsReportingEnabled": false,
  "SafeBrowsingProtectionLevel": 0,
  "BackgroundModeEnabled": false,
  "RestoreOnStartup": 4,
  "RestoreOnStartupURLs": [
    "http://127.0.0.1:8501"
  ],
  "HomepageLocation": "http://127.0.0.1:8501",
  "HomepageIsNewTabPage": false,
  "NewTabPageLocation": "http://127.0.0.1:8501",
  "URLBlocklist": [
    "*",
    "chrome://*",
    "file://*",
    "view-source:*",
    "javascript:*"
  ],
  "URLAllowlist": [
    "http://127.0.0.1:8501",
    "ws://127.0.0.1:8501"
  ]
}
EOF
}

cmd_enable() {
  require_root
  TMP_POLICY="$(mktemp)"
  render_chrome_policy_json > "$TMP_POLICY"
  python3 -m json.tool "$TMP_POLICY" >/dev/null

  install -d -o root -g root -m 0755 "$POLICY_DIR"
  install -o root -g root -m 0644 "$TMP_POLICY" "$POLICY_FILE"
  rm -f "$TMP_POLICY"
  TMP_POLICY=""

  echo "[完了] Google Chrome マネージドポリシーを配置しました: $POLICY_FILE"
}

cmd_disable() {
  require_root
  rm -f "$POLICY_FILE"
  echo "[完了] Google Chrome マネージドポリシーを削除しました: $POLICY_FILE"
}

cmd_status() {
  echo "=== AI CleanGate Google Chrome ポリシー ステータス ==="
  if command -v google-chrome-stable >/dev/null 2>&1; then
    printf "  Chrome バージョン : %s\n" "$(google-chrome-stable --version 2>/dev/null || echo '?')"
  else
    echo "  Chrome バージョン : (未導入)"
  fi
  if [ -f "$POLICY_FILE" ]; then
    printf "  ポリシーファイル  : %s\n" "$(stat -c '%U:%G %a' "$POLICY_FILE")"
    if python3 -m json.tool "$POLICY_FILE" >/dev/null 2>&1; then
      echo "  JSON 構文検証     : PASS"
    else
      echo "  JSON 構文検証     : FAIL"
    fi
  else
    echo "  ポリシーファイル  : (未配置)"
  fi
}

case "${1:-}" in
  enable) cmd_enable ;;
  disable) cmd_disable ;;
  status) cmd_status ;;
  -h|--help|help|"") usage ;;
  *) echo "[ERROR] 不明なサブコマンド: $1" >&2; usage; exit 1 ;;
esac
