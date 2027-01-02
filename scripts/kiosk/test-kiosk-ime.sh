#!/usr/bin/env bash
# AI CleanGate キオスク端末 (cg-admin 保守専用): 日本語入力 (IBus / Mozc) 1 語診断・USB 自動保存・切替テストスクリプト
#
# - 評価機上で長い診断コマンドを手打ちせず、1 語コマンド (sudo cleangate-ime-test diag) で
#   GNOME Shell 50 / IBus / Mozc / dconf の差分ログを全収集し、1 画面要約表示＋接続中 USB へ自動保存する。
# - USB を焼き直さずに GNOME Shell 50 切り分けモード (s1〜s5) および従来の Chrome/IBus パターン (p1〜p8) を
#   安全に切替・検証し、原本復元 (restore) を行う。
# - 配置先: /opt/ai-cleangate/scripts/kiosk/test-kiosk-ime.sh および /usr/local/sbin/cleangate-ime-test
#
# Usage:
#   sudo cleangate-ime-test diag [--usb-dir <path>]
#   sudo cleangate-ime-test s1|s2|s3|s4|s5
#   sudo cleangate-ime-test p1|p2|p3|p4|p5|p6|p7|p8
#   sudo cleangate-ime-test restore
#   bash scripts/kiosk/test-kiosk-ime.sh render p1..p8|s1..s5

set -euo pipefail

SESSION_SCRIPT="/usr/local/libexec/cleangate-kiosk/session.sh"
KIOSK_MODE_FILE="/usr/share/gnome-shell/modes/cleangate-kiosk.json"
KIOSK_DCONF_CONF="/etc/dconf/db/cleangate-kiosk.d/10-cleangate-kiosk-lockdown"
KIOSK_DCONF_LOCKS="/etc/dconf/db/cleangate-kiosk.d/locks/10-cleangate-kiosk-lockdown"
BACKUP_DIR="/etc/cleangate/backups"
BACKUP_FILE="$BACKUP_DIR/session.sh.ime-test.orig"
BACKUP_MODE_FILE="$BACKUP_DIR/cleangate-kiosk.json.ime-test.orig"
BACKUP_DCONF_CONF="$BACKUP_DIR/10-cleangate-kiosk-lockdown.ime-test.orig"
BACKUP_DCONF_LOCKS="$BACKUP_DIR/10-cleangate-kiosk-lockdown.locks.ime-test.orig"
REPORT_DIR="/var/lib/cleangate/reports"
DIAG_OUT="$REPORT_DIR/cleangate-ime-diag.txt"
KIOSK_USER="cleangate"
ADMIN_USER="cg-admin"
USB_DIR=""
TMP_SESSION=""
TMP_DIAG=""
TMP_AUX_FILES=()

cleanup_tmp() {
  if [ -n "${TMP_SESSION:-}" ] && [ -f "$TMP_SESSION" ]; then
    rm -f "$TMP_SESSION"
  fi
  if [ -n "${TMP_DIAG:-}" ] && [ -f "$TMP_DIAG" ]; then
    rm -f "$TMP_DIAG"
  fi
  local f
  for f in ${TMP_AUX_FILES[@]+"${TMP_AUX_FILES[@]}"}; do
    if [ -n "$f" ] && [ -f "$f" ]; then
      rm -f "$f"
    fi
  done
}
trap cleanup_tmp EXIT

usage() {
  cat <<'EOF'
AI CleanGate キオスク日本語入力 1 語診断・切替テストツール (cleangate-ime-test)

使い方:
  sudo cleangate-ime-test diag [--usb-dir <path>]
      直前のキオスク起動ログ・gnome-shell/IBus/dconf 差分を 1 語コマンドで全自動収集し、
      1 画面要約表示＋/var/lib/cleangate/reports 保存＋接続中 USB (KIOSK_IME_REPORT/) へ自動コピー

  --- GNOME Shell 50 (cleangate-kiosk) 切り分けモード ---
  sudo cleangate-ime-test s1   s1 (shell-base-mode): cleangate-kiosk.json から components=[] / panel 削減を外して切り分け
  sudo cleangate-ime-test s2   s2 (shell-unlock-is): s1 + dconf の input-sources ロックのみ解除して切り分け
  sudo cleangate-ime-test s3   s3 (shell-dual-sources): s2 + input-sources を cg-admin 同一の [('ibus','mozc-jp'),('xkb','jp')] へ設定
  sudo cleangate-ime-test s4   s4 (shell-no-kiosk-flag): s2 + Chrome --kiosk を --start-fullscreen へ変更して切り分け
  sudo cleangate-ime-test s5   s5 (shell-hardened-unlock): 堅牢 cleangate-kiosk.json を維持し dconf input-sources ロックのみ解除＋2 件構成で切り分け

  --- 従来 Chrome / IBus 連携パターン (p1〜p8) ---
  sudo cleangate-ime-test p1..p8    Chrome フラグ / IBus 経路パターン適用
  sudo cleangate-ime-test restore   session.sh / cleangate-kiosk.json / dconf をテスト前原本へ復元
  bash test-kiosk-ime.sh render p5  指定パターンの session.sh を標準出力へドライラン出力 (非 root 可)

手順例 (cg-admin 端末):
  sudo cleangate-ime-test diag
  sudo cleangate-ime-test s1
  # 正鍵 USB を挿した状態で:
  sudo cleangate-exit-maintenance
  sudo reboot
EOF
}

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください。" >&2
    exit 1
  fi
}

normalize_mode() {
  case "${1:-}" in
    p1|x11-ibus-addr) echo "p1" ;;
    p2|wayland-gtk3-ibus) echo "p2" ;;
    p3|wayland-gtk3-noflag) echo "p3" ;;
    p4|x11-gtk3-xim) echo "p4" ;;
    p5|x11-xrefresh-sync) echo "p5" ;;
    p6|x11-xim-sync) echo "p6" ;;
    p7|x11-xim-only) echo "p7" ;;
    p8|wayland-gtk3-v3) echo "p8" ;;
    *) return 1 ;;
  esac
}

render_session_script() {
  local mode="$1"
  local mode_label=""
  local pre_chrome_block=""
  local chrome_env_line='  chrome_env=(GTK_IM_MODULE="ibus" QT_IM_MODULE="ibus" XMODIFIERS="@im=ibus")'
  local chrome_flags_block=""

  case "$mode" in
    p1)
      mode_label="p1:x11-ibus-addr"
      chrome_flags_block='    --ozone-platform=x11 \
    --gtk-version=3 \'
      ;;
    p2)
      mode_label="p2:wayland-gtk3-ibus"
      chrome_flags_block='    --ozone-platform=wayland \
    --gtk-version=3 \
    --enable-wayland-ime \'
      ;;
    p3)
      mode_label="p3:wayland-gtk3-noflag"
      chrome_flags_block='    --ozone-platform=wayland \
    --gtk-version=3 \'
      ;;
    p4)
      mode_label="p4:x11-gtk3-xim"
      pre_chrome_block='  # XWayland 先行起動および ibus-x11 (XIM) 補完（gnome-kiosk 本体の ibus-daemon は置換しない）
  if command -v xrefresh >/dev/null 2>&1; then
    xrefresh >/dev/null 2>&1 || true
  fi
  if [ -n "$IBUS_ADDR" ] && [ -x /usr/libexec/ibus-x11 ]; then
    if ! pgrep -u "$(id -u)" -x ibus-x11 >/dev/null 2>&1; then
      IBUS_ADDRESS="$IBUS_ADDR" /usr/libexec/ibus-x11 >/dev/null 2>&1 &
      sleep 0.3
    fi
  fi'
      chrome_flags_block='    --ozone-platform=x11 \
    --gtk-version=3 \'
      ;;
    p5)
      mode_label="p5:x11-xrefresh-sync"
      pre_chrome_block='  # XWayland 先行起動のみ実施（ibus-x11 は起動せず GTK3 im-ibus.so 単一経路＋IBus 同期モード）
  if command -v xrefresh >/dev/null 2>&1; then
    xrefresh >/dev/null 2>&1 || true
    sleep 0.3
  fi'
      chrome_env_line='  chrome_env=(GTK_IM_MODULE="ibus" QT_IM_MODULE="ibus" IBUS_ENABLE_SYNC_MODE="1")'
      chrome_flags_block='    --ozone-platform=x11 \
    --gtk-version=3 \'
      ;;
    p6)
      mode_label="p6:x11-xim-sync"
      pre_chrome_block='  # XWayland 先行起動および ibus-x11 (XIM) を同期モードで補完（gnome-kiosk 本体の ibus-daemon は置換しない）
  if command -v xrefresh >/dev/null 2>&1; then
    xrefresh >/dev/null 2>&1 || true
  fi
  if [ -n "$IBUS_ADDR" ] && [ -x /usr/libexec/ibus-x11 ]; then
    if ! pgrep -u "$(id -u)" -x ibus-x11 >/dev/null 2>&1; then
      IBUS_ENABLE_SYNC_MODE="1" IBUS_ADDRESS="$IBUS_ADDR" /usr/libexec/ibus-x11 >/dev/null 2>&1 &
    fi
  fi
  sleep 0.3'
      chrome_env_line='  chrome_env=(GTK_IM_MODULE="ibus" QT_IM_MODULE="ibus" XMODIFIERS="@im=ibus" IBUS_ENABLE_SYNC_MODE="1")'
      chrome_flags_block='    --ozone-platform=x11 \
    --gtk-version=3 \'
      ;;
    p7)
      mode_label="p7:x11-xim-only"
      pre_chrome_block='  # XWayland 先行起動および ibus-x11 (XIM) を同期モードで補完し、Chrome 側は GTK_IM_MODULE=xim へ単一化
  if command -v xrefresh >/dev/null 2>&1; then
    xrefresh >/dev/null 2>&1 || true
  fi
  if [ -n "$IBUS_ADDR" ] && [ -x /usr/libexec/ibus-x11 ]; then
    if ! pgrep -u "$(id -u)" -x ibus-x11 >/dev/null 2>&1; then
      IBUS_ENABLE_SYNC_MODE="1" IBUS_ADDRESS="$IBUS_ADDR" /usr/libexec/ibus-x11 >/dev/null 2>&1 &
    fi
  fi
  sleep 0.3'
      chrome_env_line='  chrome_env=(GTK_IM_MODULE="xim" QT_IM_MODULE="ibus" XMODIFIERS="@im=ibus" IBUS_ENABLE_SYNC_MODE="1")'
      chrome_flags_block='    --ozone-platform=x11 \
    --gtk-version=3 \'
      ;;
    p8)
      mode_label="p8:wayland-gtk3-v3"
      chrome_env_line='  chrome_env=(IBUS_ENABLE_SYNC_MODE="1")'
      chrome_flags_block='    --ozone-platform=wayland \
    --gtk-version=3 \
    --enable-wayland-ime \
    --wayland-text-input-version=3 \'
      ;;
    *)
      echo "[ERROR] 不明なテストモード: $mode" >&2
      return 1
      ;;
  esac

  cat <<EOF
#!/usr/bin/env bash
# AI CleanGate GNOME Kiosk Wayland セッション起動スクリプト (IME テストモード: ${mode_label})
# 配置先: /usr/local/libexec/cleangate-kiosk/session.sh (root:root 0755・cleangate 書換不可)

set -u

unset GTK_IM_MODULE QT_IM_MODULE XMODIFIERS
export LANG="\${LANG:-ja_JP.UTF-8}"

IME_TEST_MODE="${mode_label}"
EOF

  cat <<'EOF'
URL="http://127.0.0.1:8501"
HEALTH_URL="http://127.0.0.1:8501/_stcore/health"
RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
PROFILE_DIR="${RUNTIME_DIR}/cleangate-chrome-profile"
RUNTIME_LOG="$HOME/.cache/cleangate-ime-runtime.log"

# 1. 日本語入力ソースを ('ibus', 'mozc-jp') 単独へ整合（非破壊）
if command -v gsettings >/dev/null 2>&1; then
  current_sources="$(gsettings get org.gnome.desktop.input-sources sources 2>/dev/null || true)"
  if [ "$current_sources" != "[('ibus', 'mozc-jp')]" ]; then
    gsettings set org.gnome.desktop.input-sources sources "[('ibus', 'mozc-jp')]" >/dev/null 2>&1 || true
  fi
  current_mru="$(gsettings get org.gnome.desktop.input-sources mru-sources 2>/dev/null || true)"
  if [ "$current_mru" != "[('ibus', 'mozc-jp')]" ]; then
    gsettings set org.gnome.desktop.input-sources mru-sources "[('ibus', 'mozc-jp')]" >/dev/null 2>&1 || true
  fi
  current_pw="$(gsettings get org.gnome.desktop.input-sources per-window 2>/dev/null || true)"
  if [ "$current_pw" != "false" ]; then
    gsettings set org.gnome.desktop.input-sources per-window false >/dev/null 2>&1 || true
  fi
fi

# 2. Streamlit バックエンドの起動完了を待機（最大 45 秒）
python3 - "$HEALTH_URL" "$URL" <<'PYEOF'
import sys
import time
import urllib.request

urls = sys.argv[1:3]
deadline = time.monotonic() + 45.0
while time.monotonic() < deadline:
    for target in urls:
        try:
            with urllib.request.urlopen(target, timeout=1.0) as resp:
                if 200 <= resp.status < 500:
                    sys.exit(0)
        except Exception:
            pass
    time.sleep(0.5)
PYEOF

# 3. gnome-kiosk 本体の IBus 初期化を読み取り専用で待機（最大 5 秒）
if command -v ibus >/dev/null 2>&1; then
  for _i in $(seq 1 25); do
    if [ "$(ibus engine 2>/dev/null || true)" = "mozc-jp" ]; then
      break
    fi
    sleep 0.2
  done
  if [ "$(ibus engine 2>/dev/null || true)" != "mozc-jp" ]; then
    if ibus list-engine 2>/dev/null | grep -qE '(^|[[:space:]])mozc-jp([[:space:]]|$)'; then
      ibus engine mozc-jp >/dev/null 2>&1 || true
    fi
  fi
fi

resolve_ibus_address() {
  local addr="" fallback_addr="" f cand pid
  if command -v ibus >/dev/null 2>&1; then
    addr="$(ibus address 2>/dev/null | tr -d '\r' || true)"
    case "$addr" in
      unix:*|tcp:*) printf '%s' "$addr"; return 0 ;;
      *) addr="" ;;
    esac
  fi
  if [ -d "$HOME/.config/ibus/bus" ]; then
    local candidates=()
    if [ -n "${WAYLAND_DISPLAY:-}" ]; then
      candidates+=("$HOME/.config/ibus/bus"/*-unix-"${WAYLAND_DISPLAY}")
    fi
    candidates+=("$HOME/.config/ibus/bus"/*-unix-wayland-* "$HOME/.config/ibus/bus"/*-unix-*)
    for f in "${candidates[@]}"; do
      [ -r "$f" ] || continue
      cand="$(grep -m1 '^IBUS_ADDRESS=' "$f" 2>/dev/null | cut -d= -f2- | tr -d '\r"' | sed "s/^'//; s/'$//" || true)"
      case "$cand" in
        unix:*|tcp:*) ;;
        *) continue ;;
      esac
      [ -z "$fallback_addr" ] && fallback_addr="$cand"
      pid="$(grep -m1 '^IBUS_DAEMON_PID=' "$f" 2>/dev/null | cut -d= -f2- | tr -dc '0-9' || true)"
      if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
        printf '%s' "$cand"
        return 0
      fi
    done
  fi
  printf '%s' "$fallback_addr"
}

# 4. 監視ループ
while true; do
  if [ -f /run/cleangate-maintenance-mode ]; then
    exit 0
  fi

  rm -rf "$PROFILE_DIR"
  mkdir -p "$PROFILE_DIR"
  chmod 0700 "$PROFILE_DIR"

  IBUS_ADDR="$(resolve_ibus_address)"
EOF

  if [ -n "$pre_chrome_block" ]; then
    printf '%s\n' "$pre_chrome_block"
  fi

  cat <<'EOF'

  # 診断用ランタイム記録（個人情報・機密を含まない環境値のみ）
  mkdir -p "$HOME/.cache" 2>/dev/null || true
  if [ ! -L "$RUNTIME_LOG" ]; then
    {
      printf 'mode=%s\n' "$IME_TEST_MODE"
      printf 'time=%s\n' "$(date '+%Y-%m-%d %H:%M:%S' 2>/dev/null || echo unknown)"
      printf 'DISPLAY=%s\n' "${DISPLAY:-}"
      printf 'WAYLAND_DISPLAY=%s\n' "${WAYLAND_DISPLAY:-}"
      printf 'IBUS_ADDRESS=%s\n' "$IBUS_ADDR"
      printf 'ibus_engine=%s\n' "$(ibus engine 2>/dev/null || echo unknown)"
      printf 'bus_files=%s\n' "$(ls -1 "$HOME/.config/ibus/bus" 2>/dev/null | tr '\n' ',' || true)"
      printf 'ibus_x11=%s\n' "$(pgrep -u "$(id -u)" -x ibus-x11 >/dev/null 2>&1 && echo running || echo stopped)"
    } > "$RUNTIME_LOG" 2>/dev/null || true
    chmod 0600 "$RUNTIME_LOG" 2>/dev/null || true
  fi

EOF

  printf '%s\n' "$chrome_env_line"

  cat <<'EOF'
  if [ -n "$IBUS_ADDR" ]; then
    chrome_env+=(IBUS_ADDRESS="$IBUS_ADDR")
  fi

  env "${chrome_env[@]}" google-chrome-stable \
    --kiosk \
    --no-first-run \
    --no-default-browser-check \
    --password-store=basic \
    --disable-session-crashed-bubble \
    --disable-infobars \
    --disable-translate \
    --disable-features=TranslateUI \
EOF

  printf '%s\n' "$chrome_flags_block"

  cat <<'EOF'
    --user-data-dir="$PROFILE_DIR" \
    "$URL" \
    >/dev/null 2>&1 || true

  if [ -f /run/cleangate-maintenance-mode ]; then
    exit 0
  fi
  sleep 1
done
EOF
}

read_kiosk_runtime_log_safe() {
  local rt_log="$1"
  # シンボリックリンク経由の root 任意ファイル読取を構造的に防止するため
  # $KIOSK_USER 権限へ降格し O_NOFOLLOW + S_ISREG + 8192 バイト上限で読み取る
  sudo -H -u "$KIOSK_USER" python3 - "$rt_log" <<'PYEOF' 2>/dev/null || echo "(未記録または読取不可)"
import errno
import os
import stat
import sys

path = sys.argv[1]
flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
try:
    fd = os.open(path, flags)
except OSError as exc:
    if exc.errno == errno.ENOENT:
        print("(未記録: 1 回キオスク起動した後に記録されます)")
    elif exc.errno == errno.ELOOP:
        print("(拒否: シンボリックリンクのため読取をスキップしました)")
    else:
        print("(読取不可)")
    sys.exit(0)

try:
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        print("(拒否: 通常ファイルではありません)")
        sys.exit(0)
    data = os.read(fd, 8192)
finally:
    os.close(fd)

sys.stdout.write(data.decode("utf-8", errors="replace"))
if data and not data.endswith(b"\n"):
    sys.stdout.write("\n")
PYEOF
}

normalize_shell_mode() {
  case "${1:-}" in
    s1|shell-base-mode) echo "s1" ;;
    s2|shell-unlock-is) echo "s2" ;;
    s3|shell-dual-sources) echo "s3" ;;
    s4|shell-no-kiosk-flag) echo "s4" ;;
    s5|shell-hardened-unlock) echo "s5" ;;
    *) return 1 ;;
  esac
}

backup_originals_once() {
  install -d -o root -g root -m 0700 "$BACKUP_DIR"
  if [ -f "$SESSION_SCRIPT" ] && [ ! -f "$BACKUP_FILE" ]; then
    cp -p "$SESSION_SCRIPT" "$BACKUP_FILE"
    chmod 0600 "$BACKUP_FILE"
    echo "[退避] 原本を保存しました: $BACKUP_FILE"
  fi
  if [ -f "$KIOSK_MODE_FILE" ] && [ ! -f "$BACKUP_MODE_FILE" ]; then
    cp -p "$KIOSK_MODE_FILE" "$BACKUP_MODE_FILE"
    chmod 0600 "$BACKUP_MODE_FILE"
    echo "[退避] 原本を保存しました: $BACKUP_MODE_FILE"
  fi
  if [ -f "$KIOSK_DCONF_CONF" ] && [ ! -f "$BACKUP_DCONF_CONF" ]; then
    cp -p "$KIOSK_DCONF_CONF" "$BACKUP_DCONF_CONF"
    chmod 0600 "$BACKUP_DCONF_CONF"
    echo "[退避] 原本を保存しました: $BACKUP_DCONF_CONF"
  fi
  if [ -f "$KIOSK_DCONF_LOCKS" ] && [ ! -f "$BACKUP_DCONF_LOCKS" ]; then
    cp -p "$KIOSK_DCONF_LOCKS" "$BACKUP_DCONF_LOCKS"
    chmod 0600 "$BACKUP_DCONF_LOCKS"
    echo "[退避] 原本を保存しました: $BACKUP_DCONF_LOCKS"
  fi
}

render_shell_test_mode_json() {
  cat <<'EOF'
{
  "parentMode": "user",
  "hasOverview": false,
  "hasRunDialog": false,
  "hasWorkspaces": false,
  "allowExtensions": false,
  "enabledExtensions": []
}
EOF
}

render_shell_test_session_script() {
  local smode="$1"
  local chrome_window_flag="--kiosk"
  local sources_val="[('ibus', 'mozc-jp')]"
  if [ "$smode" = "s3" ] || [ "$smode" = "s5" ]; then
    sources_val="[('ibus', 'mozc-jp'), ('xkb', 'jp')]"
  fi
  if [ "$smode" = "s4" ]; then
    chrome_window_flag="--start-fullscreen"
  fi

  cat <<EOF
#!/usr/bin/env bash
# AI CleanGate GNOME Shell 50 キオスク IME 切り分けスクリプト (モード: ${smode})
set -u

unset GTK_IM_MODULE QT_IM_MODULE XMODIFIERS
export LANG="\${LANG:-ja_JP.UTF-8}"

IME_TEST_MODE="${smode}"
TARGET_SOURCES="${sources_val}"
CHROME_WIN_FLAG="${chrome_window_flag}"
EOF

  cat <<'EOF'
URL="http://127.0.0.1:8501"
HEALTH_URL="http://127.0.0.1:8501/_stcore/health"
RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
PROFILE_DIR="${RUNTIME_DIR}/cleangate-chrome-profile"
RUNTIME_LOG="$HOME/.cache/cleangate-ime-runtime.log"

if command -v gsettings >/dev/null 2>&1; then
  current_sources="$(gsettings get org.gnome.desktop.input-sources sources 2>/dev/null || true)"
  if [ "$current_sources" != "$TARGET_SOURCES" ]; then
    gsettings set org.gnome.desktop.input-sources sources "$TARGET_SOURCES" >/dev/null 2>&1 || true
  fi
  current_mru="$(gsettings get org.gnome.desktop.input-sources mru-sources 2>/dev/null || true)"
  if [ "$current_mru" != "$TARGET_SOURCES" ]; then
    gsettings set org.gnome.desktop.input-sources mru-sources "$TARGET_SOURCES" >/dev/null 2>&1 || true
  fi
  current_pw="$(gsettings get org.gnome.desktop.input-sources per-window 2>/dev/null || true)"
  if [ "$current_pw" != "false" ]; then
    gsettings set org.gnome.desktop.input-sources per-window false >/dev/null 2>&1 || true
  fi
fi

python3 - "$HEALTH_URL" "$URL" <<'PYEOF'
import sys, time, urllib.request
urls = sys.argv[1:3]
deadline = time.monotonic() + 45.0
while time.monotonic() < deadline:
    for target in urls:
        try:
            with urllib.request.urlopen(target, timeout=1.0) as resp:
                if 200 <= resp.status < 500:
                    sys.exit(0)
        except Exception:
            pass
    time.sleep(0.5)
PYEOF

if command -v ibus >/dev/null 2>&1; then
  for _i in $(seq 1 25); do
    if [ "$(ibus engine 2>/dev/null || true)" = "mozc-jp" ]; then
      break
    fi
    sleep 0.2
  done
  if [ "$(ibus engine 2>/dev/null || true)" != "mozc-jp" ]; then
    if ibus list-engine 2>/dev/null | grep -qE '(^|[[:space:]])mozc-jp([[:space:]]|$)'; then
      ibus engine mozc-jp >/dev/null 2>&1 || true
    fi
  fi
fi

while true; do
  if [ -f /run/cleangate-maintenance-mode ]; then
    exit 0
  fi

  rm -rf "$PROFILE_DIR"
  mkdir -p "$PROFILE_DIR"
  chmod 0700 "$PROFILE_DIR"

  mkdir -p "$HOME/.cache" 2>/dev/null || true
  if [ ! -L "$RUNTIME_LOG" ]; then
    {
      printf 'mode=%s\n' "$IME_TEST_MODE"
      printf 'time=%s\n' "$(date '+%Y-%m-%d %H:%M:%S' 2>/dev/null || echo unknown)"
      printf 'XDG_CURRENT_DESKTOP=%s\n' "${XDG_CURRENT_DESKTOP:-}"
      printf 'XDG_SESSION_TYPE=%s\n' "${XDG_SESSION_TYPE:-}"
      printf 'DCONF_PROFILE=%s\n' "${DCONF_PROFILE:-}"
      printf 'DISPLAY=%s\n' "${DISPLAY:-}"
      printf 'WAYLAND_DISPLAY=%s\n' "${WAYLAND_DISPLAY:-}"
      printf 'IBUS_ADDRESS=%s\n' "$(ibus address 2>/dev/null | tr -d '\r' || true)"
      printf 'ibus_engine=%s\n' "$(ibus engine 2>/dev/null || echo unknown)"
      printf 'gsettings_sources=%s\n' "$(gsettings get org.gnome.desktop.input-sources sources 2>/dev/null || echo unknown)"
      printf 'gsettings_mru=%s\n' "$(gsettings get org.gnome.desktop.input-sources mru-sources 2>/dev/null || echo unknown)"
      printf 'mozc_running=%s\n' "$(pgrep -u "$(id -u)" -x mozc_server >/dev/null 2>&1 && echo yes || echo no)"
    } > "$RUNTIME_LOG" 2>/dev/null || true
    chmod 0600 "$RUNTIME_LOG" 2>/dev/null || true
  fi

  google-chrome-stable \
    "$CHROME_WIN_FLAG" \
    --no-first-run \
    --no-default-browser-check \
    --password-store=basic \
    --disable-session-crashed-bubble \
    --disable-infobars \
    --disable-translate \
    --disable-features=TranslateUI \
    --ozone-platform=wayland \
    --gtk-version=3 \
    --enable-wayland-ime \
    --user-data-dir="$PROFILE_DIR" \
    "$URL" \
    >/dev/null 2>&1 || true

  if [ -f /run/cleangate-maintenance-mode ]; then
    exit 0
  fi
  sleep 1
done
EOF
}

sync_kiosk_user_input_sources() {
  local target_sources="$1"
  if ! command -v dbus-run-session >/dev/null 2>&1 || ! command -v gsettings >/dev/null 2>&1; then
    return 0
  fi
  sudo -H -u "$KIOSK_USER" env -u DBUS_SESSION_BUS_ADDRESS -u XDG_RUNTIME_DIR -u DCONF_PROFILE \
    dbus-run-session -- gsettings set org.gnome.desktop.input-sources sources "$target_sources" >/dev/null 2>&1 || true
  sudo -H -u "$KIOSK_USER" env -u DBUS_SESSION_BUS_ADDRESS -u XDG_RUNTIME_DIR -u DCONF_PROFILE \
    dbus-run-session -- gsettings set org.gnome.desktop.input-sources mru-sources "$target_sources" >/dev/null 2>&1 || true
  sudo -H -u "$KIOSK_USER" env -u DBUS_SESSION_BUS_ADDRESS -u XDG_RUNTIME_DIR -u DCONF_PROFILE \
    dbus-run-session -- gsettings reset org.gnome.desktop.input-sources current >/dev/null 2>&1 || true
}

cmd_apply_shell() {
  require_root
  local smode
  if ! smode="$(normalize_shell_mode "${1:-}")"; then
    echo "[ERROR] 不明なパターンです: ${1:-}（s1〜s5 のいずれかを指定してください）" >&2
    exit 1
  fi
  if [ ! -f "$SESSION_SCRIPT" ] || [ ! -f "$KIOSK_MODE_FILE" ]; then
    echo "[ERROR] $SESSION_SCRIPT または $KIOSK_MODE_FILE が見つかりません。v1.37 以降のキオスク設定を適用してください。" >&2
    exit 1
  fi

  backup_originals_once

  # 1) モード JSON の適用（s5: 堅牢原本維持 / s1〜s4: 最小化構成で親継承切り分け）
  if [ "$smode" = "s5" ]; then
    if [ -f "$BACKUP_MODE_FILE" ]; then
      python3 -m json.tool "$BACKUP_MODE_FILE" >/dev/null
      install -o root -g root -m 0644 "$BACKUP_MODE_FILE" "$KIOSK_MODE_FILE"
    fi
  else
    local tmp_mode
    tmp_mode="$(mktemp)"
    TMP_AUX_FILES+=("$tmp_mode")
    render_shell_test_mode_json > "$tmp_mode"
    python3 -m json.tool "$tmp_mode" >/dev/null
    install -o root -g root -m 0644 "$tmp_mode" "$KIOSK_MODE_FILE"
  fi

  # 2) dconf の input-sources ロック制御（s1: 原本保持 / s2〜s5: input-sources のみロック解除）
  if [ -f "$BACKUP_DCONF_CONF" ] && [ -f "$BACKUP_DCONF_LOCKS" ]; then
    if [ "$smode" = "s1" ]; then
      install -o root -g root -m 0644 "$BACKUP_DCONF_CONF" "$KIOSK_DCONF_CONF"
      install -o root -g root -m 0644 "$BACKUP_DCONF_LOCKS" "$KIOSK_DCONF_LOCKS"
    else
      local tmp_dc tmp_dl
      tmp_dc="$(mktemp)"
      tmp_dl="$(mktemp)"
      TMP_AUX_FILES+=("$tmp_dc" "$tmp_dl")
      python3 - "$BACKUP_DCONF_CONF" "$tmp_dc" <<'PYEOF'
from pathlib import Path
import sys
lines = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
out, skip = [], False
for ln in lines:
    st = ln.strip()
    if st.startswith("[") and st.endswith("]"):
        skip = (st == "[org/gnome/desktop/input-sources]")
    if not skip:
        out.append(ln)
Path(sys.argv[2]).write_text("".join(out), encoding="utf-8", newline="\n")
PYEOF
      grep -v '^/org/gnome/desktop/input-sources/' "$BACKUP_DCONF_LOCKS" > "$tmp_dl" || true
      install -o root -g root -m 0644 "$tmp_dc" "$KIOSK_DCONF_CONF"
      install -o root -g root -m 0644 "$tmp_dl" "$KIOSK_DCONF_LOCKS"
    fi
    command -v dconf >/dev/null 2>&1 && dconf update
  fi

  # 3) session.sh を s1〜s5 用へ適用
  TMP_SESSION="$(mktemp)"
  render_shell_test_session_script "$smode" > "$TMP_SESSION"
  bash -n "$TMP_SESSION"
  install -o root -g root -m 0755 "$TMP_SESSION" "$SESSION_SCRIPT"
  rm -f "$TMP_SESSION"
  TMP_SESSION=""

  # ユーザー dconf 側もテスト間汚染を防ぐため対象モードの input-sources へ整合
  if [ "$smode" = "s3" ] || [ "$smode" = "s5" ]; then
    sync_kiosk_user_input_sources "[('ibus', 'mozc-jp'), ('xkb', 'jp')]"
  else
    sync_kiosk_user_input_sources "[('ibus', 'mozc-jp')]"
  fi

  echo "[完了] GNOME Shell 50 切り分けモード ($smode) を適用しました。"
  grep -m 4 -E '^(IME_TEST_MODE|TARGET_SOURCES|CHROME_WIN_FLAG)=' "$SESSION_SCRIPT" || true
  echo ""
  echo "次の手順（正鍵 USB を挿した状態で実行）:"
  echo "  sudo cleangate-exit-maintenance"
  echo "  sudo reboot"
}

cmd_apply() {
  require_root
  local mode
  if ! mode="$(normalize_mode "${1:-}")"; then
    echo "[ERROR] 不明なパターンです: ${1:-}（p1〜p8 または s1〜s5 のいずれかを指定してください）" >&2
    exit 1
  fi
  if [ ! -f "$SESSION_SCRIPT" ]; then
    echo "[ERROR] $SESSION_SCRIPT が見つかりません。キオスク設定が完了しているか確認してください。" >&2
    exit 1
  fi

  backup_originals_once

  TMP_SESSION="$(mktemp)"
  render_session_script "$mode" > "$TMP_SESSION"
  bash -n "$TMP_SESSION"
  install -o root -g root -m 0755 "$TMP_SESSION" "$SESSION_SCRIPT"
  rm -f "$TMP_SESSION"
  TMP_SESSION=""

  echo "[完了] キオスク IME テストモード ($mode) を $SESSION_SCRIPT へ適用しました。"
  grep -m 10 -E 'IME_TEST_MODE=|chrome_env=|--ozone-platform=|--gtk-version=|--enable-wayland-ime|--wayland-text-input-version=' "$SESSION_SCRIPT" || true
  echo ""
  echo "次の手順（正鍵 USB を挿した状態で実行）:"
  echo "  sudo cleangate-exit-maintenance"
  echo "  sudo reboot"
}

cmd_restore() {
  require_root
  if [ ! -f "$BACKUP_FILE" ]; then
    echo "[WARN] テスト前バックアップ ($BACKUP_FILE) が見つかりません。" >&2
    echo "       標準の session.sh へ戻すには以下を実行してください:" >&2
    echo "         sudo bash /opt/ai-cleangate/scripts/kiosk/setup-gnome-kiosk.sh enable --defer-autologin" >&2
    exit 1
  fi
  bash -n "$BACKUP_FILE"
  install -o root -g root -m 0755 "$BACKUP_FILE" "$SESSION_SCRIPT"
  if [ -f "$BACKUP_MODE_FILE" ]; then
    python3 -m json.tool "$BACKUP_MODE_FILE" >/dev/null
    install -o root -g root -m 0644 "$BACKUP_MODE_FILE" "$KIOSK_MODE_FILE"
  fi
  if [ -f "$BACKUP_DCONF_CONF" ] && [ -f "$BACKUP_DCONF_LOCKS" ]; then
    install -o root -g root -m 0644 "$BACKUP_DCONF_CONF" "$KIOSK_DCONF_CONF"
    install -o root -g root -m 0644 "$BACKUP_DCONF_LOCKS" "$KIOSK_DCONF_LOCKS"
    command -v dconf >/dev/null 2>&1 && dconf update
  fi
  sync_kiosk_user_input_sources "[('ibus', 'mozc-jp'), ('xkb', 'jp')]"
  echo "[完了] session.sh / cleangate-kiosk.json / dconf をテスト前原本から復元しました。"
}

detect_usb_dir() {
  if [ -n "$USB_DIR" ]; then
    printf '%s' "$USB_DIR"
    return 0
  fi
  local base d
  for base in /run/cleangate-usb "/run/media/${SUDO_USER:-${USER:-root}}" "/media/${SUDO_USER:-${USER:-root}}"; do
    if [ -d "$base" ]; then
      for d in "$base"/*; do
        if [ -d "$d" ] && [ -w "$d" ] && [ "$(basename -- "$d")" != "CG_BOOTKEY" ] && mountpoint -q "$d" 2>/dev/null; then
          printf '%s' "$d"
          return 0
        fi
      done
    fi
  done
  return 1
}

cmd_diag() {
  require_root
  while [ $# -gt 0 ]; do
    case "$1" in
      --usb-dir)
        if [ $# -lt 2 ] || [ -z "${2:-}" ]; then
          echo "[ERROR] --usb-dir には保存先ディレクトリパスを指定してください。" >&2
          exit 1
        fi
        USB_DIR="$2"
        shift 2
        ;;
      *) echo "[ERROR] diag の不明なオプション: $1" >&2; exit 1 ;;
    esac
  done

  if [ -n "$USB_DIR" ]; then
    if [ "$(basename -- "$USB_DIR")" = "CG_BOOTKEY" ]; then
      echo "[ERROR] 起動鍵 USB (CG_BOOTKEY) への保存は禁止されています。" >&2
      exit 1
    fi
    if [ ! -d "$USB_DIR" ] || [ ! -w "$USB_DIR" ]; then
      echo "[ERROR] 指定された --usb-dir が存在しないか書き込み不可です: $USB_DIR" >&2
      exit 1
    fi
  fi

  local kiosk_home kiosk_uid rt_log rt_content shell_log_head shell_log_tail gdm_log
  local kiosk_gs_eff admin_gs_eff kiosk_lock_cmd acct_session usb_target usb_saved=0
  kiosk_home="$(getent passwd "$KIOSK_USER" | cut -d: -f6 || true)"
  kiosk_uid="$(id -u "$KIOSK_USER" 2>/dev/null || echo 1000)"
  rt_log="${kiosk_home:-/home/cleangate}/.cache/cleangate-ime-runtime.log"
  rt_content="$(read_kiosk_runtime_log_safe "$rt_log")"

  shell_log_head="$(journalctl -b "_UID=${kiosk_uid}" --no-pager 2>/dev/null | grep -iE 'gnome-shell|js error|ibus|mozc|dconf|input|keyboard|cleangate-kiosk' | head -n 30 || true)"
  shell_log_tail="$(journalctl -b "_UID=${kiosk_uid}" --no-pager 2>/dev/null | grep -iE 'gnome-shell|js error|ibus|mozc|dconf|input|keyboard|cleangate-kiosk' | tail -n 30 || true)"
  if [ -z "$shell_log_head" ]; then
    shell_log_head="$(journalctl -b -1 "_UID=${kiosk_uid}" --no-pager 2>/dev/null | grep -iE 'gnome-shell|js error|ibus|mozc|dconf|input|keyboard|cleangate-kiosk' | head -n 30 || true)"
    shell_log_tail="$(journalctl -b -1 "_UID=${kiosk_uid}" --no-pager 2>/dev/null | grep -iE 'gnome-shell|js error|ibus|mozc|dconf|input|keyboard|cleangate-kiosk' | tail -n 30 || true)"
  fi

  gdm_log="$(journalctl -b -u gdm -u gdm3 --no-pager 2>/dev/null | tail -n 15 || true)"
  acct_session="$(grep -E '^(Session|SessionType)=' "/var/lib/AccountsService/users/${KIOSK_USER}" 2>/dev/null | tr '\n' ' ' || echo '(未取得)')"
  kiosk_gs_eff="$(sudo -H -u "$KIOSK_USER" env -u DBUS_SESSION_BUS_ADDRESS -u XDG_RUNTIME_DIR DCONF_PROFILE=cleangate-kiosk \
    dbus-run-session -- gsettings list-recursively org.gnome.desktop.input-sources 2>/dev/null || echo '(取得失敗)')"
  kiosk_lock_cmd="$(sudo -H -u "$KIOSK_USER" env -u DBUS_SESSION_BUS_ADDRESS -u XDG_RUNTIME_DIR DCONF_PROFILE=cleangate-kiosk \
    dbus-run-session -- gsettings get org.gnome.desktop.lockdown disable-command-line 2>/dev/null || echo '(取得失敗)')"
  admin_gs_eff="$(sudo -H -u "$ADMIN_USER" env -u DBUS_SESSION_BUS_ADDRESS -u XDG_RUNTIME_DIR \
    dbus-run-session -- gsettings list-recursively org.gnome.desktop.input-sources 2>/dev/null || echo '(取得失敗)')"

  install -d -o root -g root -m 0700 "$REPORT_DIR"
  TMP_DIAG="$(mktemp)"
  {
    echo "=== AI CleanGate IME 診断レポート ($(date '+%Y-%m-%d %H:%M:%S')) ==="
    echo "--- AccountsService (${KIOSK_USER}) ---"
    echo "$acct_session"
    echo "--- session.sh 適用モード ---"
    grep -m1 '^IME_TEST_MODE=' "$SESSION_SCRIPT" 2>/dev/null || echo "mode=standard (テストスクリプト未適用)"
    echo "--- cleangate-kiosk.json ---"
    cat "$KIOSK_MODE_FILE" 2>/dev/null || echo "(未配置)"
    echo "--- cleangate ランタイム記録 ($rt_log) ---"
    printf '%s\n' "$rt_content"
    echo "--- cleangate 実効 input-sources (DCONF_PROFILE=cleangate-kiosk) ---"
    printf '%s\n' "$kiosk_gs_eff"
    echo "disable-command-line=${kiosk_lock_cmd}"
    echo "--- ${ADMIN_USER} 実効 input-sources (比較基準) ---"
    printf '%s\n' "$admin_gs_eff"
    echo "--- UID ${kiosk_uid} gnome-shell/ibus/mozc/dconf ログ (冒頭30行) ---"
    printf '%s\n' "${shell_log_head:-(該当ログなし)}"
    echo "--- UID ${kiosk_uid} gnome-shell/ibus/mozc/dconf ログ (末尾30行) ---"
    printf '%s\n' "${shell_log_tail:-(該当ログなし)}"
    echo "--- gdm / gdm3 ログ (末尾15行) ---"
    printf '%s\n' "${gdm_log:-(該当ログなし)}"
  } > "$TMP_DIAG"
  install -o root -g root -m 0600 "$TMP_DIAG" "$DIAG_OUT"
  rm -f "$TMP_DIAG"
  TMP_DIAG=""

  usb_target="$(detect_usb_dir || true)"
  if [ -n "$usb_target" ]; then
    if [ ! -L "$usb_target/KIOSK_IME_REPORT" ] && [ ! -L "$usb_target/KIOSK_IME_REPORT/cleangate-ime-diag.txt" ] && \
       mkdir -p "$usb_target/KIOSK_IME_REPORT" 2>/dev/null && \
       cp -f "$DIAG_OUT" "$usb_target/KIOSK_IME_REPORT/cleangate-ime-diag.txt" 2>/dev/null; then
      sync
      usb_saved=1
    else
      echo "[WARN] USB への自動保存に失敗しました（ローカル保存済: $DIAG_OUT）" >&2
    fi
  fi

  echo "=== IME 診断サマリー (詳細: $DIAG_OUT) ==="
  echo "AccountsService: ${acct_session}"
  grep -m1 '^IME_TEST_MODE=' "$SESSION_SCRIPT" 2>/dev/null || echo "mode=standard"
  printf '%s\n' "$rt_content" | sed -n '1,12p'
  echo "--- cleangate 実効 sources (DCONF_PROFILE=cleangate-kiosk) ---"
  printf '%s\n' "$kiosk_gs_eff" | grep -E ' (sources|mru-sources|per-window) ' || true
  echo "--- UID ${kiosk_uid} 主要ログ (先頭5行) ---"
  printf '%s\n' "${shell_log_head:-(該当ログなし)}" | sed -n '1,5p'
  if [ "$usb_saved" -eq 1 ]; then
    echo "[USB 保存済] $usb_target/KIOSK_IME_REPORT/cleangate-ime-diag.txt"
  fi
}

SUBCMD="${1:-}"
shift || true

case "$SUBCMD" in
  s1|s2|s3|s4|s5|shell-base-mode|shell-unlock-is|shell-dual-sources|shell-no-kiosk-flag|shell-hardened-unlock)
    cmd_apply_shell "$SUBCMD"
    ;;
  p1|p2|p3|p4|p5|p6|p7|p8|x11-ibus-addr|wayland-gtk3-ibus|wayland-gtk3-noflag|x11-gtk3-xim|x11-xrefresh-sync|x11-xim-sync|x11-xim-only|wayland-gtk3-v3)
    cmd_apply "$SUBCMD"
    ;;
  diag)
    cmd_diag "$@"
    ;;
  restore)
    cmd_restore
    ;;
  render)
    if smode="$(normalize_shell_mode "${1:-}" 2>/dev/null)"; then
      render_shell_test_session_script "$smode"
    elif mode="$(normalize_mode "${1:-}" 2>/dev/null)"; then
      render_session_script "$mode"
    else
      echo "[ERROR] render には p1〜p8 または s1〜s5 を指定してください。" >&2
      exit 1
    fi
    ;;
  -h|--help|help|"")
    usage
    ;;
  *)
    echo "[ERROR] 不明なサブコマンド: $SUBCMD" >&2
    usage
    exit 1
    ;;
esac
