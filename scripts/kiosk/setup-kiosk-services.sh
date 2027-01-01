#!/usr/bin/env bash
# AI CleanGate キオスク化 (M4): cleangate-privd および cleangate-app.service 配置・起動・疎通検証スクリプト
#
# - /usr/local/libexec/cleangate-privd/cleangate-privd.py 配置 (root:root 0755)
# - /etc/systemd/system/cleangate-privd.service 配置・起動
# - /etc/systemd/system/cleangate-app.service 配置・起動
# - ヘルスチェック（ソケット権限・http://127.0.0.1:8501 応答・systemd-analyze security スコア表示）
#
# Usage:
#   sudo bash scripts/kiosk/setup-kiosk-services.sh enable
#   sudo bash scripts/kiosk/setup-kiosk-services.sh disable
#   sudo bash scripts/kiosk/setup-kiosk-services.sh status

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PRIVD_DEST_DIR="/usr/local/libexec/cleangate-privd"
PRIVD_DEST="$PRIVD_DEST_DIR/cleangate-privd.py"
PRIVD_UNIT="/etc/systemd/system/cleangate-privd.service"
APP_UNIT="/etc/systemd/system/cleangate-app.service"
PRIVD_SOCK="/run/cleangate-privd/control.sock"

usage() {
  cat <<'EOF'
AI CleanGate systemd サービス構築スクリプト (setup-kiosk-services.sh)

使い方:
  sudo bash scripts/kiosk/setup-kiosk-services.sh enable
      cleangate-privd.service と cleangate-app.service を配置・起動し、疎通・露出スコアを検証する。

  sudo bash scripts/kiosk/setup-kiosk-services.sh disable
      両サービスを停止・無効化し、ユニットファイルを撤去する。

  sudo bash scripts/kiosk/setup-kiosk-services.sh status
      両サービスの稼働状態・ソケット・露出スコアを表示する。
EOF
}

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください。" >&2
    exit 1
  fi
}

cmd_enable() {
  require_root

  if ! id streamlit-svc >/dev/null 2>&1; then
    echo "[ERROR] streamlit-svc ユーザーが存在しません。先に setup-kiosk-accounts.sh init を実行してください。" >&2
    exit 1
  fi
  if [ ! -x /opt/ai-cleangate/.venv/bin/streamlit ]; then
    echo "[ERROR] /opt/ai-cleangate/.venv/bin/streamlit が見つかりません。先に setup-kiosk-accounts.sh init を実行してください。" >&2
    exit 1
  fi

  # 2 回目以降の再実行時にも確実に最新コード・ユニットで起動できるよう既存サービスを停止
  systemctl stop cleangate-app.service cleangate-privd.service 2>/dev/null || true
  pkill -f "streamlit run.*app\.py" 2>/dev/null || true
  sleep 1

  echo "[1/4] cleangate-privd 本体 ($PRIVD_DEST) を配置しています..."
  install -d -o root -g root -m 0755 "$PRIVD_DEST_DIR"
  local tmp_py
  tmp_py="$(mktemp)"
  tr -d '\r' < "$SCRIPT_DIR/cleangate-privd.py" > "$tmp_py"
  install -o root -g root -m 0755 "$tmp_py" "$PRIVD_DEST"
  rm -f "$tmp_py"

  # 既存の時刻校正スクリプトも配置されていなければ配置
  if [ ! -x /usr/local/sbin/cleangate-set-time ] && [ -f "$SCRIPT_DIR/../cleangate-set-time.sh" ]; then
    local tmp_clk
    tmp_clk="$(mktemp)"
    tr -d '\r' < "$SCRIPT_DIR/../cleangate-set-time.sh" > "$tmp_clk"
    install -o root -g root -m 0755 "$tmp_clk" /usr/local/sbin/cleangate-set-time
    rm -f "$tmp_clk"
  fi

  echo "[2/4] systemd ユニット (cleangate-privd / cleangate-app) を配置しています..."
  install -o root -g root -m 0644 "$SCRIPT_DIR/cleangate-privd.service" "$PRIVD_UNIT"
  install -o root -g root -m 0644 "$SCRIPT_DIR/cleangate-app.service" "$APP_UNIT"
  systemctl daemon-reload

  echo "[3/4] サービスを有効化・再起動しています..."
  systemctl enable cleangate-privd.service cleangate-app.service
  systemctl restart cleangate-privd.service
  systemctl restart cleangate-app.service

  echo "[4/4] ヘルスチェックを実行しています..."
  local sock_ok=0
  for _ in $(seq 1 20); do
    if [ -S "$PRIVD_SOCK" ]; then
      sock_ok=1
      break
    fi
    sleep 0.25
  done
  if [ "$sock_ok" -ne 1 ]; then
    echo "[ERROR] $PRIVD_SOCK が作成されませんでした。journalctl -u cleangate-privd.service を確認してください。" >&2
    journalctl -u cleangate-privd.service -n 20 --no-pager >&2 || true
    exit 1
  fi
  echo "  [OK] cleangate-privd ソケット検出: $(stat -c '%U:%G %a' "$PRIVD_SOCK")"

  local app_ok=0
  if python3 - <<'PYEOF'
import subprocess
import sys
import time
import urllib.request

urls = ("http://127.0.0.1:8501/_stcore/health", "http://127.0.0.1:8501")
deadline = time.monotonic() + 30.0
while time.monotonic() < deadline:
    for u in urls:
        try:
            with urllib.request.urlopen(u, timeout=1.0) as resp:
                if 200 <= resp.status < 500:
                    sys.exit(0)
        except Exception:
            pass
    st = subprocess.run(["systemctl", "is-active", "cleangate-app.service"], capture_output=True)
    if st.returncode != 0:
        sys.exit(1)
    time.sleep(0.5)
sys.exit(1)
PYEOF
  then
    app_ok=1
  fi
  if [ "$app_ok" -ne 1 ]; then
    echo "[ERROR] cleangate-app.service (http://127.0.0.1:8501) が応答しませんでした。" >&2
    echo "        MemoryDenyWriteExecute=yes や SystemCallFilter=@system-service との干渉が疑われる場合は、" >&2
    echo "        'sudo systemctl edit cleangate-app.service' で切り分けを行ってください。" >&2
    journalctl -u cleangate-app.service -n 30 --no-pager >&2 || true
    exit 1
  fi
  echo "  [OK] cleangate-app.service 疎通確認 PASS (http://127.0.0.1:8501)"

  if command -v systemd-analyze >/dev/null 2>&1; then
    echo ""
    echo "--- systemd-analyze security cleangate-app.service (要約) ---"
    LC_ALL=C systemd-analyze security cleangate-app.service --no-pager 2>/dev/null | tail -n 5 || true
  fi

  echo ""
  echo "[完了] cleangate-privd.service および cleangate-app.service の構築・起動確認が完了しました。"
}

cmd_disable() {
  require_root
  systemctl disable --now cleangate-app.service 2>/dev/null || true
  systemctl disable --now cleangate-privd.service 2>/dev/null || true
  rm -f "$APP_UNIT" "$PRIVD_UNIT" "$PRIVD_DEST"
  systemctl daemon-reload
  echo "[完了] cleangate-privd / cleangate-app サービスを停止・撤去しました。"
}

cmd_status() {
  echo "=== AI CleanGate キオスクサービス ステータス ==="
  for svc in cleangate-privd.service cleangate-app.service; do
    printf "  %-26s enabled=%-10s active=%s\n" \
      "$svc" \
      "$(systemctl is-enabled "$svc" 2>/dev/null || echo 'not-found')" \
      "$(systemctl is-active "$svc" 2>/dev/null || echo 'inactive')"
  done
  if [ -S "$PRIVD_SOCK" ]; then
    printf "  %-26s %s\n" "$PRIVD_SOCK" "$(stat -c '%U:%G %a' "$PRIVD_SOCK")"
  else
    printf "  %-26s (未作成)\n" "$PRIVD_SOCK"
  fi
  if command -v systemd-analyze >/dev/null 2>&1 && [ -f "$APP_UNIT" ]; then
    LC_ALL=C systemd-analyze security cleangate-app.service --no-pager 2>/dev/null | tail -n 3 || true
  fi
}

case "${1:-}" in
  enable) cmd_enable ;;
  disable) cmd_disable ;;
  status) cmd_status ;;
  -h|--help|help|"") usage ;;
  *) echo "[ERROR] 不明なサブコマンド: $1" >&2; usage; exit 1 ;;
esac
