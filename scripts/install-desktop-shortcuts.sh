#!/usr/bin/env bash
# AI CleanGate: デスクトップ Dock（サイドバー）へ「安全にシャットダウン」アイコンを設置するスクリプト

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_DIR="$HOME/.local/share/applications"

mkdir -p "$APP_DIR"

# .desktop 配置
cp "$SCRIPT_DIR/desktop/cleangate-shutdown.desktop" "$APP_DIR/cleangate-shutdown.desktop"
if command -v dos2unix >/dev/null 2>&1; then
  dos2unix "$APP_DIR/cleangate-shutdown.desktop" >/dev/null 2>&1 || true
fi
chmod +x "$APP_DIR/cleangate-shutdown.desktop"

# GNOME Dock（お気に入り）の末尾へ追加
python3 - << 'PYEOF'
import ast
import subprocess

cur_raw = subprocess.check_output(
    ["gsettings", "get", "org.gnome.shell", "favorite-apps"],
    text=True,
).strip()
if cur_raw.startswith("@as"):
    cur_raw = cur_raw[3:].strip()
cur = ast.literal_eval(cur_raw)
if "cleangate-shutdown.desktop" not in cur:
    cur.append("cleangate-shutdown.desktop")
subprocess.run(
    ["gsettings", "set", "org.gnome.shell", "favorite-apps", repr(cur)],
    check=True,
)
print("Dock updated:", cur)
PYEOF

echo "[完了] サイドバー（Dock）に「安全にシャットダウン」を追加しました。"
