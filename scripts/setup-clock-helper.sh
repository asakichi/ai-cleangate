#!/usr/bin/env bash
# AI CleanGate: オフライン時刻校正ヘルパーおよび sudoers 限定許可セットアップスクリプト
# - /usr/local/sbin/cleangate-set-time を root:root (0755) で配置
# - /etc/sudoers.d/cleangate-time を visudo 検証のうえ 0440 で配置
# Usage: sudo bash ~/ai-cleangate/scripts/setup-clock-helper.sh [target_user]

set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "[ERROR] root 権限が必要です。sudo bash $0 [対象ユーザー名] で実行してください。" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
HELPER_SRC="$SCRIPT_DIR/cleangate-set-time.sh"
HELPER_DEST="/usr/local/sbin/cleangate-set-time"
SUDOERS_DEST="/etc/sudoers.d/cleangate-time"

if [ ! -f "$HELPER_SRC" ]; then
  echo "[ERROR] ヘルパー元ファイルが見つかりません: $HELPER_SRC" >&2
  exit 1
fi

TARGET_USER="${1:-${SUDO_USER:-cleangate}}"
if [ -z "$TARGET_USER" ] || [ "$TARGET_USER" = "root" ]; then
  echo "[ERROR] 対象業務ユーザーを指定してください（例: sudo bash $0 cleangate）。" >&2
  exit 1
fi

if ! [[ "$TARGET_USER" =~ ^[a-z_][a-z0-9_-]*\$?$ ]]; then
  echo "[ERROR] ユーザー名の形式が不正です: $TARGET_USER" >&2
  exit 1
fi

if ! id "$TARGET_USER" >/dev/null 2>&1; then
  echo "[ERROR] 指定されたユーザーは OS に存在しません: $TARGET_USER" >&2
  exit 1
fi

echo "[1/3] 時刻校正ヘルパーを $HELPER_DEST へ配置しています..."
TMP_HELPER="$(mktemp)"
TMP_SUDOERS="$(mktemp)"
trap 'rm -f "$TMP_HELPER" "$TMP_SUDOERS"' EXIT

tr -d '\r' < "$HELPER_SRC" > "$TMP_HELPER"
install -o root -g root -m 0755 "$TMP_HELPER" "$HELPER_DEST"

echo "[2/3] sudoers 限定許可ファイル ($SUDOERS_DEST) を生成・検証しています (対象: $TARGET_USER)..."
cat > "$TMP_SUDOERS" << EOF
# AI CleanGate: オフライン時刻校正の最小権限許可（汎用 sudo を与えない）
${TARGET_USER} ALL=(root) NOPASSWD: ${HELPER_DEST}
EOF
chown root:root "$TMP_SUDOERS"
chmod 0440 "$TMP_SUDOERS"

if ! visudo -cf "$TMP_SUDOERS"; then
  echo "[ERROR] sudoers 構文検証に失敗したため適用を中止しました。" >&2
  exit 1
fi

echo "[3/3] $SUDOERS_DEST を適用しています..."
install -o root -g root -m 0440 "$TMP_SUDOERS" "$SUDOERS_DEST"

echo ""
echo "[完了] オフライン時刻校正ヘルパーのセットアップが完了しました。"
echo "  ヘルパー : $HELPER_DEST (root:root 0755)"
echo "  sudoers  : $SUDOERS_DEST (対象ユーザー: $TARGET_USER)"
echo "  動作確認 : sudo -l -U $TARGET_USER"
