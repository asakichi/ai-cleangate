#!/usr/bin/env bash
# AI CleanGate: 後方互換ラッパー（本体はリポジトリ直下の cleangate-install.sh）
# Usage: bash ~/ai-cleangate/cleangate-install.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

if [ -f "$ROOT_DIR/cleangate-install.sh" ]; then
  exec bash "$ROOT_DIR/cleangate-install.sh" "$@"
elif [ -f "$HOME/ai-cleangate-repo/cleangate-install.sh" ]; then
  exec bash "$HOME/ai-cleangate-repo/cleangate-install.sh" "$@"
fi

echo "[ERROR] cleangate-install.sh が見つかりません。" >&2
exit 1
