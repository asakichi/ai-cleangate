#!/usr/bin/env bash
# AI CleanGate: USB バンドルからのワンコマンド更新・テスト・Streamlit 安全停止スクリプト
# Usage: bash ~/ai-cleangate/scripts/update-cleangate.sh

set -euo pipefail

REPO_DIR="$HOME/ai-cleangate-repo"
APP_DIR="$HOME/ai-cleangate"

# 1. USB 内の ai-cleangate.bundle を自動検出
BUNDLE_PATH=""
for base in "/run/media/$USER" "/media/$USER"; do
  if [ -d "$base" ]; then
    found=$(find "$base" -maxdepth 3 -type f -name "ai-cleangate.bundle" 2>/dev/null | head -n 1 || true)
    if [ -n "$found" ]; then
      BUNDLE_PATH="$found"
      break
    fi
  fi
done

if [ -z "$BUNDLE_PATH" ]; then
  echo "[ERROR] USB 内に UPDATE/ai-cleangate.bundle が見つかりません。" >&2
  echo "USB を挿入し、マウントされた状態でもう一度実行してください。" >&2
  exit 1
fi

echo "[1/4] バンドルを検出しました: $BUNDLE_PATH"
if [ -d "$REPO_DIR/.git" ]; then
  git -C "$REPO_DIR" pull "$BUNDLE_PATH" master
else
  git clone "$BUNDLE_PATH" "$REPO_DIR"
fi

echo "[2/4] 最新コードを $APP_DIR へ反映しています（.venv と DATA は保持）..."
mkdir -p "$APP_DIR"
for target in app.py src config scripts tests pyproject.toml .streamlit; do
  if [ -e "$REPO_DIR/$target" ]; then
    cp -r "$REPO_DIR/$target" "$APP_DIR/"
  fi
done

# 念のためスクリプト類の改行コード・実行権限を整える
if command -v dos2unix >/dev/null 2>&1; then
  dos2unix "$APP_DIR/scripts/"*.sh >/dev/null 2>&1 || true
fi
chmod +x "$APP_DIR/scripts/"*.sh 2>/dev/null || true

# デスクトップアイコン・ランチャーが設置済みなら最新へ同期
if [ -d "$HOME/.local/share/applications" ] && [ -f "$APP_DIR/scripts/install-desktop-shortcuts.sh" ]; then
  bash "$APP_DIR/scripts/install-desktop-shortcuts.sh" >/dev/null 2>&1 || true
fi

echo "[3/4] 起動中の AI CleanGate (Streamlit) を安全に停止しています..."
pkill -f "streamlit run.*app\.py" 2>/dev/null || true

echo "[4/4] ユニットテストを実行しています..."
if [ -x "$APP_DIR/.venv/bin/python" ]; then
  (cd "$APP_DIR" && .venv/bin/python -m pytest -v)
else
  echo "[WARN] $APP_DIR/.venv が見つからないためテストをスキップしました。"
fi

echo ""
echo "[完了] 最新コードへの更新が完了しました！"
echo "サイドバーの「AI CleanGate」アイコンをクリックして起動してください。"
