#!/usr/bin/env bash
# AI CleanGate: デスクトップ Dock（サイドバー）へアイコンを設置するスクリプト

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
BIN_DIR="$HOME/.local/bin"
APP_DIR="$HOME/.local/share/applications"

mkdir -p "$BIN_DIR" "$APP_DIR"

# ランチャー配置
for script_name in launch-cleangate-ui.sh cleangate-power-menu.sh; do
  cp "$SCRIPT_DIR/$script_name" "$BIN_DIR/$script_name"
  if command -v dos2unix >/dev/null 2>&1; then
    dos2unix "$BIN_DIR/$script_name" >/dev/null 2>&1 || true
  fi
  chmod +x "$BIN_DIR/$script_name"
done

# .desktop 配置（$HOME 展開）
for desk_name in cleangate-ui.desktop cleangate-shutdown.desktop; do
  sed "s|/home/\$USER|$HOME|g" "$SCRIPT_DIR/desktop/$desk_name" > "$APP_DIR/$desk_name"
  if command -v dos2unix >/dev/null 2>&1; then
    dos2unix "$APP_DIR/$desk_name" >/dev/null 2>&1 || true
  fi
  chmod +x "$APP_DIR/$desk_name"
done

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

echo "[完了] サイドバー（Dock）に「AI CleanGate」と「電源オフ / 再起動」を登録しました。"
