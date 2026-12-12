#!/usr/bin/env bash
# AI CleanGate: デスクトップ Dock（サイドバー）へアイコンを設置するスクリプト

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
BIN_DIR="$HOME/.local/bin"
APP_DIR="$HOME/.local/share/applications"

mkdir -p "$BIN_DIR" "$APP_DIR"

# ランチャー配置
cp "$SCRIPT_DIR/launch-cleangate-ui.sh" "$BIN_DIR/launch-cleangate-ui.sh"
if command -v dos2unix >/dev/null 2>&1; then
  dos2unix "$BIN_DIR/launch-cleangate-ui.sh" >/dev/null 2>&1 || true
fi
chmod +x "$BIN_DIR/launch-cleangate-ui.sh"

# .desktop 配置
sed "s|/home/\$USER|$HOME|g" "$SCRIPT_DIR/desktop/cleangate-ui.desktop" > "$APP_DIR/cleangate-ui.desktop"
cp "$SCRIPT_DIR/desktop/cleangate-shutdown.desktop" "$APP_DIR/cleangate-shutdown.desktop"
if command -v dos2unix >/dev/null 2>&1; then
  dos2unix "$APP_DIR/cleangate-ui.desktop" "$APP_DIR/cleangate-shutdown.desktop" >/dev/null 2>&1 || true
fi
chmod +x "$APP_DIR/cleangate-ui.desktop" "$APP_DIR/cleangate-shutdown.desktop"

# GNOME Dock（お気に入り）へ追加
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
for app in ["cleangate-ui.desktop", "cleangate-shutdown.desktop"]:
    if app not in cur:
        cur.append(app)
subprocess.run(
    ["gsettings", "set", "org.gnome.shell", "favorite-apps", repr(cur)],
    check=True,
)
print("Dock updated:", cur)
PYEOF

echo "[完了] サイドバー（Dock）に「AI CleanGate」と「安全にシャットダウン」を登録しました。"
