#!/usr/bin/env bash
# AI CleanGate: Streamlit ローカル Web UI 起動ランチャー（Firefox で開く）

set -u

if [ "${1:-}" = "--autostart" ]; then
  # ログイン直後の GNOME / Wayland セッション初期化完了を待ってから起動する
  sleep 3
fi

APP_DIR="${CLEANGATE_APP_DIR:-$HOME/ai-cleangate}"
VENV_STREAMLIT="$APP_DIR/.venv/bin/streamlit"
URL="http://127.0.0.1:8501"
LOG_FILE="$APP_DIR/DATA/02_Processing/streamlit.log"

if [ ! -x "$VENV_STREAMLIT" ]; then
  if command -v zenity >/dev/null 2>&1; then
    zenity --error --title="AI CleanGate 起動エラー" --text="仮想環境が見つかりません:\n$VENV_STREAMLIT" --width=360 2>/dev/null || true
  fi
  echo "[ERROR] $VENV_STREAMLIT が見つかりません。" >&2
  exit 1
fi

mkdir -p "$(dirname "$LOG_FILE")"

# すでに 8501 で起動中か確認（未起動ならバックグラウンド起動）
if ! curl -s -o /dev/null "$URL"; then
  cd "$APP_DIR" || exit 1
  nohup "$VENV_STREAMLIT" run "$APP_DIR/app.py" \
    --server.address 127.0.0.1 \
    --server.port 8501 \
    --server.headless true \
    --browser.gatherUsageStats false \
    >"$LOG_FILE" 2>&1 &

  # 起動待ち（最大 20 秒・待機中の多重クリック防止のため進捗表示）
  if command -v zenity >/dev/null 2>&1; then
    (
      for _ in $(seq 1 40); do
        if curl -s -o /dev/null "$URL"; then
          break
        fi
        sleep 0.5
      done
    ) | zenity --progress \
      --title="AI CleanGate" \
      --text="AI CleanGate を起動しています。しばらくお待ちください…" \
      --pulsate --auto-close --no-cancel --width=360 2>/dev/null || true
  else
    for _ in $(seq 1 40); do
      if curl -s -o /dev/null "$URL"; then
        break
      fi
      sleep 0.5
    done
  fi
fi

# Firefox でローカル専用ウィンドウを開く
firefox --new-window "$URL" >/dev/null 2>&1 &
