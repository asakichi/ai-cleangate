#!/usr/bin/env bash
# AI CleanGate: Firefox 公式エンタープライズポリシー配置スクリプト
# - /etc/firefox/policies/policies.json を root:root (0644) で配置（Snap 版 / deb 版共通）
# - パスワード自動生成（「安全に生成されたパスワードを使用」）・パスワード保存・フォーム入力履歴を
#   locked ステータスで無効化し、一般利用者の誤操作による設定変更を防止する
# Usage: sudo bash ~/ai-cleangate/scripts/setup-firefox-policy.sh

set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "[ERROR] root 権限が必要です。sudo bash $0 で実行してください。" >&2
  exit 1
fi

POLICY_DIR="/etc/firefox/policies"
POLICY_DEST="$POLICY_DIR/policies.json"

TMP_POLICY="$(mktemp)"
trap 'rm -f "$TMP_POLICY"' EXIT

echo "[1/3] Firefox ポリシー JSON を生成・構文検証しています..."
cat > "$TMP_POLICY" << 'EOF'
{
  "policies": {
    "PasswordManagerEnabled": false,
    "OfferToSaveLogins": false,
    "OfferToSaveLoginsDefault": false,
    "DisableFormHistory": true,
    "DisableFirefoxAccounts": true,
    "Preferences": {
      "signon.generation.enabled": {
        "Value": false,
        "Status": "locked"
      },
      "signon.rememberSignons": {
        "Value": false,
        "Status": "locked"
      },
      "signon.autofillForms": {
        "Value": false,
        "Status": "locked"
      },
      "signon.management.page.breach-alerts.enabled": {
        "Value": false,
        "Status": "locked"
      },
      "browser.formfill.enable": {
        "Value": false,
        "Status": "locked"
      }
    }
  }
}
EOF

if command -v python3 >/dev/null 2>&1; then
  if ! python3 -m json.tool "$TMP_POLICY" >/dev/null; then
    echo "[ERROR] 生成したポリシー JSON の構文検証に失敗しました。" >&2
    exit 1
  fi
fi

echo "[2/3] 配置先ディレクトリ ($POLICY_DIR) を準備しています..."
install -d -o root -g root -m 0755 "$POLICY_DIR"

if [ -f "$POLICY_DEST" ] && ! cmp -s "$TMP_POLICY" "$POLICY_DEST"; then
  BACKUP_PATH="${POLICY_DEST}.bak.$(date +%Y%m%d_%H%M%S)"
  cp -p "$POLICY_DEST" "$BACKUP_PATH"
  echo "      既存の $POLICY_DEST を $BACKUP_PATH へ退避しました。"
fi

echo "[3/3] $POLICY_DEST を適用しています..."
install -o root -g root -m 0644 "$TMP_POLICY" "$POLICY_DEST"

echo ""
echo "[完了] Firefox のパスワード自動生成・保存・フォーム履歴をポリシーでロック無効化しました。"
echo "  配置先   : $POLICY_DEST (root:root 0644)"
echo "  反映方法 : 起動中の Firefox を一度終了し、再起動してください。"
echo "  確認方法 : Firefox のアドレスバーで about:policies を開いて適用状態を確認できます。"
