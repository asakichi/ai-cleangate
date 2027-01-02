#!/usr/bin/env bash
# AI CleanGate キオスク端末 (cg-admin 保守専用): 日本語入力 (IBus / Mozc) 読み取り専用 1 語診断・USB 自動保存スクリプト
#
# - 評価機・本番機上で長い診断コマンドを手打ちせず、1 語コマンド (sudo cleangate-ime-test diag) で
#   GNOME Shell 50 / IBus / Mozc / dconf の差分ログを全収集し、1 画面要約表示＋接続中 USB へ自動保存する。
# - 本番セキュリティ維持のため、設定書換・dconf ロック解除を伴う切替モード (s1〜s5 / p1〜p8) は持たない
#   読み取り専用診断ツールとして運用する（/usr/local/sbin/cleangate-ime-test へ単体配置するため自己完結構成）。
# - 配置先: /opt/ai-cleangate/scripts/kiosk/test-kiosk-ime.sh および /usr/local/sbin/cleangate-ime-test
#
# Usage:
#   sudo cleangate-ime-test diag [--usb-dir <path>]

set -euo pipefail

SESSION_SCRIPT="/usr/local/libexec/cleangate-kiosk/session.sh"
KIOSK_MODE_FILE="/usr/share/gnome-shell/modes/cleangate-kiosk.json"
REPORT_DIR="/var/lib/cleangate/reports"
DIAG_OUT="$REPORT_DIR/cleangate-ime-diag.txt"
KIOSK_USER="cleangate"
ADMIN_USER="cg-admin"
USB_DIR=""
TMP_DIAG=""

cleanup_tmp() {
  if [ -n "${TMP_DIAG:-}" ] && [ -f "$TMP_DIAG" ]; then
    rm -f "$TMP_DIAG"
  fi
}
trap cleanup_tmp EXIT

usage() {
  cat <<'EOF'
AI CleanGate キオスク日本語入力 読み取り専用 1 語診断ツール (cleangate-ime-test)

使い方:
  sudo cleangate-ime-test diag [--usb-dir <path>]
      直前のキオスク起動ログ・gnome-shell/IBus/dconf 差分を 1 語コマンドで全自動収集し、
      1 画面要約表示＋/var/lib/cleangate/reports 保存＋接続中 USB (KIOSK_IME_REPORT/) へ自動コピー

手順例 (cg-admin 端末):
  sudo cleangate-usb mount
  sudo cleangate-ime-test diag
  cd ~ && sudo cleangate-usb umount
EOF
}

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください。" >&2
    exit 1
  fi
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
    echo "--- session.sh 構成確認 ---"
    if [ -f "$SESSION_SCRIPT" ]; then
      grep -m1 '^IME_TEST_MODE=' "$SESSION_SCRIPT" 2>/dev/null || echo "mode=standard"
    else
      echo "(未配置: $SESSION_SCRIPT)"
    fi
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
  if [ -f "$SESSION_SCRIPT" ]; then
    grep -m1 '^IME_TEST_MODE=' "$SESSION_SCRIPT" 2>/dev/null || echo "mode=standard"
  else
    echo "mode=uninstalled"
  fi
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
  diag)
    cmd_diag "$@"
    ;;
  -h|--help|help|"")
    usage
    ;;
  *)
    echo "[ERROR] 未対応のサブコマンドです: $SUBCMD（本ツールは読み取り専用診断 diag のみ提供します）" >&2
    usage >&2
    exit 1
    ;;
esac
