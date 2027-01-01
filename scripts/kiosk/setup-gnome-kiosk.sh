#!/usr/bin/env bash
# AI CleanGate キオスク化 (M3): GNOME Kiosk Wayland セッション・Chrome 監視ループ・保守切替セットアップ
#
# - Ubuntu 26.04 / GNOME 50 公式構成 ＋ root 改ざん根本防止の両立:
#   * AccountsService: cleangate -> gnome-kiosk-script-wayland（公式セッション）/ cg-admin -> ubuntu
#   * /usr/local/libexec/cleangate-kiosk/session.sh (root:root 0755)
#   * /etc/systemd/user/org.gnome.Kiosk.Script.service.d/override.conf (root:root 0644)
#     で org.gnome.Kiosk.Script.service の ExecStart を root 所有の session.sh へ差し替え
# - GDM3: AutomaticLoginEnable=true, AutomaticLogin=cleangate, WaylandEnable=true
# - 保守入退出コマンド配置:
#   * /usr/local/sbin/cleangate-enter-maintenance（GDM 自動ログイン一時 OFF + セッション終了 + GDM3 再起動）
#   * /usr/local/sbin/cleangate-exit-maintenance （GDM 自動ログイン復元 + 通常キオスク復帰）
#
# Usage:
#   sudo bash scripts/kiosk/setup-gnome-kiosk.sh enable [--kiosk-user cleangate] [--admin-user cg-admin]
#   sudo bash scripts/kiosk/setup-gnome-kiosk.sh disable [--kiosk-user cleangate]
#   sudo bash scripts/kiosk/setup-gnome-kiosk.sh status [--kiosk-user cleangate] [--admin-user cg-admin]

set -euo pipefail

GDM_CONF="/etc/gdm3/custom.conf"
BACKUP_DIR="/etc/cleangate/backups"
ACCOUNTS_DIR="/var/lib/AccountsService/users"
SESSION_LIBEXEC_DIR="/usr/local/libexec/cleangate-kiosk"
SESSION_SCRIPT="$SESSION_LIBEXEC_DIR/session.sh"
SYSTEMD_USER_DROPIN_DIR="/etc/systemd/user/org.gnome.Kiosk.Script.service.d"
SYSTEMD_USER_OVERRIDE="$SYSTEMD_USER_DROPIN_DIR/override.conf"
ENTER_MAINT_BIN="/usr/local/sbin/cleangate-enter-maintenance"
EXIT_MAINT_BIN="/usr/local/sbin/cleangate-exit-maintenance"
MAINT_MARKER="/run/cleangate-maintenance-mode"

KIOSK_USER="cleangate"
ADMIN_USER="cg-admin"
KIOSK_SESSION="gnome-kiosk-script-wayland"
ADMIN_SESSION="ubuntu"
DEFER_AUTOLOGIN=0

usage() {
  cat <<'EOF'
AI CleanGate GNOME Kiosk Wayland セットアップスクリプト (setup-gnome-kiosk.sh)

使い方:
  sudo bash scripts/kiosk/setup-gnome-kiosk.sh enable [--kiosk-user cleangate] [--admin-user cg-admin] [--defer-autologin]
      GNOME 50 公式セッション (gnome-kiosk-script-wayland) ＋ /etc/systemd/user drop-in 経由の
      root 管理監視ループ・GDM3 設定・保守入退出コマンドを設定する。
      --defer-autologin 指定時は Stage 2 で cg-admin が確実に直接ログインできるよう
      GDM3 自動ログインを一時 OFF (AutomaticLoginEnable=false) のまま終了する。

  sudo bash scripts/kiosk/setup-gnome-kiosk.sh disable [--kiosk-user cleangate]
      cleangate のセッションを ubuntu へ戻し、systemd user drop-in・session.sh・保守コマンドを撤去する。

  sudo bash scripts/kiosk/setup-gnome-kiosk.sh status [--kiosk-user cleangate] [--admin-user cg-admin]
      現在の GNOME Kiosk / AccountsService / systemd drop-in / GDM3 設定を表示する。
EOF
}

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください。" >&2
    exit 1
  fi
}

update_gdm_autologin() {
  local mode="$1"
  local user="$2"
  if [ ! -f "$GDM_CONF" ]; then
    echo "[ERROR] $GDM_CONF が見つかりません。" >&2
    exit 1
  fi
  install -d -o root -g root -m 0700 "$BACKUP_DIR"
  [ ! -f "$BACKUP_DIR/gdm3-custom.conf.orig" ] && cp -p "$GDM_CONF" "$BACKUP_DIR/gdm3-custom.conf.orig"

  python3 - "$GDM_CONF" "$mode" "$user" <<'PYEOF'
from pathlib import Path
import re
import sys

conf_path = Path(sys.argv[1])
mode, user = sys.argv[2], sys.argv[3]
lines = conf_path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)

def emit():
    if mode == "enable":
        return [
            "WaylandEnable=true\n",
            "AutomaticLoginEnable=true\n",
            f"AutomaticLogin={user}\n",
        ]
    return [
        "WaylandEnable=true\n",
        "AutomaticLoginEnable=false\n",
    ]

out = []
in_daemon = False
daemon_found = False
wrote = False

for raw in lines:
    st = raw.strip()
    if st.startswith("[") and st.endswith("]"):
        if in_daemon and not wrote:
            out.extend(emit())
            wrote = True
        in_daemon = (st.lower() == "[daemon]")
        if in_daemon:
            daemon_found = True
        out.append(raw)
        continue
    if in_daemon and re.match(r"^\s*#?\s*(AutomaticLogin(Enable)?|WaylandEnable)\s*=", raw):
        if not wrote:
            out.extend(emit())
            wrote = True
        continue
    out.append(raw)

if in_daemon and not wrote:
    out.extend(emit())
if not daemon_found:
    out.append("\n[daemon]\n")
    out.extend(emit())

conf_path.write_text("".join(out), encoding="utf-8", newline="\n")
PYEOF
}

set_accounts_service_session() {
  local user="$1"
  local session_name="$2"
  install -d -o root -g root -m 0755 "$ACCOUNTS_DIR"
  local user_file="$ACCOUNTS_DIR/$user"
  python3 - "$user_file" "$session_name" <<'PYEOF'
from pathlib import Path
import re
import sys

path = Path(sys.argv[1])
session = sys.argv[2]

if path.is_file():
    text = path.read_text(encoding="utf-8", errors="replace")
else:
    text = "[User]\nSystemAccount=false\n"

if "[User]" not in text:
    text = "[User]\n" + text

# 旧 XSession 行が残っていると Wayland セッション選択と干渉するため整理する
text = re.sub(r"^\s*XSession\s*=.*\n?", "", text, flags=re.MULTILINE)

if re.search(r"^\s*Session\s*=.*$", text, re.MULTILINE):
    text = re.sub(r"^\s*Session\s*=.*$", f"Session={session}", text, count=1, flags=re.MULTILINE)
else:
    text = re.sub(r"(\[User\]\n)", rf"\1Session={session}\n", text, count=1)

if re.search(r"^\s*SessionType\s*=.*$", text, re.MULTILINE):
    text = re.sub(r"^\s*SessionType\s*=.*$", "SessionType=wayland", text, count=1, flags=re.MULTILINE)
else:
    text = re.sub(r"(^Session=[^\n]*\n)", r"\1SessionType=wayland\n", text, count=1, flags=re.MULTILINE)

path.write_text(text.rstrip("\n") + "\n", encoding="utf-8", newline="\n")
PYEOF
  chown root:root "$user_file"
  chmod 0600 "$user_file"
  systemctl try-restart accounts-daemon.service 2>/dev/null || true
}

install_kiosk_session_files() {
  local kiosk_home
  kiosk_home="$(getent passwd "$KIOSK_USER" | cut -d: -f6)"

  # 旧通常デスクトップ自動起動は二重起動防止のため退避
  if [ -n "$kiosk_home" ] && [ -f "$kiosk_home/.config/autostart/cleangate-ui-autostart.desktop" ]; then
    install -d -o root -g root -m 0700 "$BACKUP_DIR"
    mv "$kiosk_home/.config/autostart/cleangate-ui-autostart.desktop" \
       "$BACKUP_DIR/cleangate-ui-autostart.desktop.bak"
  fi
  # ユーザー領域の古い・不正なキオスク起動スクリプトおよび systemd ユーザー上書きを掃除
  if [ -n "$kiosk_home" ]; then
    rm -f "$kiosk_home/.local/bin/gnome-kiosk-script"
    rm -rf "$kiosk_home/.config/systemd/user/org.gnome.Kiosk.Script.service" \
           "$kiosk_home/.config/systemd/user/org.gnome.Kiosk.Script.service.d"
  fi
  # 旧バージョンの非公式 desktop があれば掃除
  rm -f /usr/share/wayland-sessions/cleangate-kiosk.desktop

  install -d -o root -g root -m 0755 "$SESSION_LIBEXEC_DIR" "$SYSTEMD_USER_DROPIN_DIR"

  local tmp_sh tmp_ovr
  tmp_sh="$(mktemp)"
  tmp_ovr="$(mktemp)"

  cat > "$tmp_sh" <<'EOF'
#!/usr/bin/env bash
# AI CleanGate GNOME Kiosk Wayland セッション起動スクリプト
# 配置先: /usr/local/libexec/cleangate-kiosk/session.sh (root:root 0755・cleangate 書換不可)

set -u

# gnome-kiosk 50 本体が起動する正規の ibus-daemon (unix-wayland-0) と
# Chrome Wayland + GTK3 IME への干渉を避けるため、レガシー IM 環境変数を解除する
unset GTK_IM_MODULE QT_IM_MODULE XMODIFIERS
export LANG="${LANG:-ja_JP.UTF-8}"

URL="http://127.0.0.1:8501"
HEALTH_URL="http://127.0.0.1:8501/_stcore/health"
RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
PROFILE_DIR="${RUNTIME_DIR}/cleangate-chrome-profile"

# 1. 日本語入力ソース (IBus / Mozc) を ('ibus', 'mozc-jp') 単独 1 件へ整合（非破壊）
#    - GNOME Kiosk 50 本体が自前で正規の ibus-daemon（パネル有効）を起動し
#      KioskInputSourcesManager 経由で SetGlobalEngine("mozc-jp") を実行するため、
#      session.sh 側で ibus-daemon を手動起動・置換 (-r) してはいけない。
#    - ('xkb', 'jp') を混在させると Super+Space なしでは半角/全角が効かなくなるため
#      JIS 配列と直接入力/ひらがな切替を内包する ('ibus', 'mozc-jp') 単独に固定する。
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

# 2. Streamlit バックエンド (cleangate-app.service) の起動完了を待機（Python 3 標準ライブラリ使用・最大 45 秒）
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

# 3. gnome-kiosk 自身の IBus 初期化 (SetGlobalEngine) 完了を読み取り専用で待機（最大 5 秒）
#    起動直後に ibus engine を書き込むと gnome-kiosk の SetGlobalEngine と競合して
#    "Set global engine failed: 操作がキャンセルされました" を起こすため、
#    待機完了後も mozc-jp に切り替わっていない場合のみ 1 回だけフォールバック切替する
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

# 4. 監視ループ（Chrome が強制終了・Alt+F4 されても即座にクリーン状態で再起動）
while true; do
  if [ -f /run/cleangate-maintenance-mode ]; then
    exit 0
  fi

  # 毎回揮発プロファイルを初期化し、履歴・キャッシュ・クラッシュ復元バブルの残留を完全排除
  rm -rf "$PROFILE_DIR"
  mkdir -p "$PROFILE_DIR"
  chmod 0700 "$PROFILE_DIR"

  # --kiosk と URL 直接指定に統一（--app 併用による二重ウィンドウ抑止）
  # --password-store=basic で自動ログイン時の Unlock Login Keyring ダイアログを抑止
  # --ozone-platform=wayland --gtk-version=3 --enable-wayland-ime で
  #   1) Chrome 135+ Linux GTK4 IME 不良 (Chromium Issue #408449463) を GTK3 で回避
  #   2) gnome-kiosk 50 の Wayland 用 IBus バス (*-unix-wayland-0) へ直接接続（テスト E 実機実証済）
  google-chrome-stable \
    --kiosk \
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

  cat > "$tmp_ovr" <<EOF
# AI CleanGate: GNOME 50 公式 org.gnome.Kiosk.Script.service の実行対象を
# root 所有の /usr/local/libexec/cleangate-kiosk/session.sh へ固定する（ホーム配下改ざん防止）
[Service]
ExecStart=
ExecStart=${SESSION_SCRIPT}
EOF

  install -o root -g root -m 0755 "$tmp_sh" "$SESSION_SCRIPT"
  install -o root -g root -m 0644 "$tmp_ovr" "$SYSTEMD_USER_OVERRIDE"
  rm -f "$tmp_sh" "$tmp_ovr"
}

install_maintenance_switch_commands() {
  local tmp_enter tmp_exit
  tmp_enter="$(mktemp)"
  tmp_exit="$(mktemp)"

  cat > "$tmp_enter" <<EOF
#!/usr/bin/env bash
# AI CleanGate: キオスク画面を終了し、保守管理者 (${ADMIN_USER}) でログイン可能な状態へ切り替える
set -euo pipefail

if [ "\$(id -u)" -ne 0 ]; then
  echo "[ERROR] root 権限が必要です。" >&2
  exit 1
fi

touch "${MAINT_MARKER}"
chmod 0644 "${MAINT_MARKER}"

# GDM3 自動ログインを確実に無効化（ファイル書換後に GDM3 を再起動して設定を再読込させる）
python3 - "${GDM_CONF}" <<'PYEOF'
from pathlib import Path
import re
import sys

p = Path(sys.argv[1])
if not p.is_file():
    sys.exit(0)
txt = p.read_text(encoding="utf-8", errors="replace")
if re.search(r"^\s*AutomaticLoginEnable\s*=", txt, re.MULTILINE):
    txt = re.sub(r"^\s*AutomaticLoginEnable\s*=.*$", "AutomaticLoginEnable=false", txt, flags=re.MULTILINE)
else:
    txt = txt.replace("[daemon]\n", "[daemon]\nAutomaticLoginEnable=false\n", 1)
p.write_text(txt, encoding="utf-8", newline="\n")
PYEOF

logger -t cleangate-maintenance "Entering maintenance mode (disabling GDM autologin and restarting display-manager)" 2>/dev/null || true

loginctl terminate-user "${KIOSK_USER}" 2>/dev/null || true
sleep 1
systemctl restart display-manager.service 2>/dev/null || systemctl restart gdm3.service 2>/dev/null || true
EOF

  cat > "$tmp_exit" <<EOF
#!/usr/bin/env bash
# AI CleanGate: 保守作業完了後、キオスク自動ログイン (${KIOSK_USER}) を復元する
set -euo pipefail

if [ "\$(id -u)" -ne 0 ]; then
  echo "[ERROR] root 権限が必要です。sudo cleangate-exit-maintenance を実行してください。" >&2
  exit 1
fi

rm -f "${MAINT_MARKER}"

python3 - "${GDM_CONF}" "${KIOSK_USER}" <<'PYEOF'
from pathlib import Path
import re
import sys

p = Path(sys.argv[1])
kiosk_user = sys.argv[2]
if not p.is_file():
    sys.exit(1)
txt = p.read_text(encoding="utf-8", errors="replace")
if re.search(r"^\s*AutomaticLoginEnable\s*=", txt, re.MULTILINE):
    txt = re.sub(r"^\s*AutomaticLoginEnable\s*=.*$", "AutomaticLoginEnable=true", txt, flags=re.MULTILINE)
else:
    txt = txt.replace("[daemon]\n", f"[daemon]\nAutomaticLoginEnable=true\nAutomaticLogin={kiosk_user}\n", 1)
if not re.search(r"^\s*AutomaticLogin\s*=", txt, re.MULTILINE):
    txt = txt.replace("AutomaticLoginEnable=true\n", f"AutomaticLoginEnable=true\nAutomaticLogin={kiosk_user}\n", 1)
p.write_text(txt, encoding="utf-8", newline="\n")
PYEOF

logger -t cleangate-maintenance "Exiting maintenance mode (restored GDM autologin for ${KIOSK_USER})" 2>/dev/null || true
echo "[完了] キオスク自動ログイン (${KIOSK_USER}) を復元しました。"
echo "  外部通信遮断を確認（sudo cleangate-airgap status）のうえ、sudo reboot でキオスク画面へ戻ってください。"
EOF

  install -o root -g root -m 0755 "$tmp_enter" "$ENTER_MAINT_BIN"
  install -o root -g root -m 0755 "$tmp_exit" "$EXIT_MAINT_BIN"
  rm -f "$tmp_enter" "$tmp_exit"
}

configure_kiosk_input_sources() {
  # 初回起動 1 秒目から Super+Space なしで半角/全角による日本語切替が効くよう
  # ('ibus', 'mozc-jp') 単独 1 件に事前整合する
  if ! command -v dbus-run-session >/dev/null 2>&1 || ! command -v gsettings >/dev/null 2>&1; then
    return 0
  fi
  sudo -H -u "$KIOSK_USER" env -u DBUS_SESSION_BUS_ADDRESS -u XDG_RUNTIME_DIR \
    dbus-run-session -- bash -s <<'EOS' >/dev/null 2>&1 || true
cur_src="$(gsettings get org.gnome.desktop.input-sources sources 2>/dev/null || true)"
if [ "$cur_src" != "[('ibus', 'mozc-jp')]" ]; then
  gsettings set org.gnome.desktop.input-sources sources "[('ibus', 'mozc-jp')]"
fi
cur_mru="$(gsettings get org.gnome.desktop.input-sources mru-sources 2>/dev/null || true)"
if [ "$cur_mru" != "[('ibus', 'mozc-jp')]" ]; then
  gsettings set org.gnome.desktop.input-sources mru-sources "[('ibus', 'mozc-jp')]"
fi
cur_pw="$(gsettings get org.gnome.desktop.input-sources per-window 2>/dev/null || true)"
if [ "$cur_pw" != "false" ]; then
  gsettings set org.gnome.desktop.input-sources per-window false
fi
EOS
}

cmd_enable() {
  require_root
  if [ ! -f "/usr/share/wayland-sessions/${KIOSK_SESSION}.desktop" ]; then
    echo "[ERROR] /usr/share/wayland-sessions/${KIOSK_SESSION}.desktop が見つかりません。" >&2
    echo "        gnome-kiosk / gnome-kiosk-script-session パッケージを導入してください。" >&2
    exit 1
  fi
  if ! command -v google-chrome-stable >/dev/null 2>&1; then
    echo "[ERROR] google-chrome-stable が導入されていません。" >&2
    exit 1
  fi
  if ! id "$KIOSK_USER" >/dev/null 2>&1; then
    echo "[ERROR] キオスクユーザー $KIOSK_USER が存在しません。" >&2
    exit 1
  fi

  echo "[1/4] root 管理下のキオスク起動スクリプト ($SESSION_SCRIPT) と systemd drop-in ($SYSTEMD_USER_OVERRIDE) を配置しています..."
  install_kiosk_session_files
  configure_kiosk_input_sources

  echo "[2/4] AccountsService セッションを設定しています ($KIOSK_USER=$KIOSK_SESSION)..."
  set_accounts_service_session "$KIOSK_USER" "$KIOSK_SESSION"
  if id "$ADMIN_USER" >/dev/null 2>&1; then
    set_accounts_service_session "$ADMIN_USER" "$ADMIN_SESSION"
  fi

  if [ "$DEFER_AUTOLOGIN" -eq 1 ]; then
    echo "[3/4] GDM3 設定 ($GDM_CONF) を更新しています（--defer-autologin: cg-admin 直接ログイン待機のため自動ログイン一時 OFF）..."
    update_gdm_autologin "disable" "$KIOSK_USER"
  else
    echo "[3/4] GDM3 自動ログイン ($GDM_CONF) を設定しています..."
    update_gdm_autologin "enable" "$KIOSK_USER"
  fi

  echo "[4/4] 保守モード入退出コマンドを配置しています..."
  install_maintenance_switch_commands

  echo ""
  echo "[完了] GNOME Kiosk Wayland セッション設定が完了しました。"
  echo "  セッション名     : $KIOSK_SESSION (GNOME 50 公式)"
  echo "  systemd drop-in  : $SYSTEMD_USER_OVERRIDE (root:root 0644)"
  echo "  監視スクリプト   : $SESSION_SCRIPT (root:root 0755)"
  echo "  保守切替コマンド : $ENTER_MAINT_BIN / $EXIT_MAINT_BIN"
}

cmd_disable() {
  require_root
  set_accounts_service_session "$KIOSK_USER" "$ADMIN_SESSION"
  update_gdm_autologin "disable" "$KIOSK_USER"
  rm -f "$SYSTEMD_USER_OVERRIDE" "$SESSION_SCRIPT" "$ENTER_MAINT_BIN" "$EXIT_MAINT_BIN" "$MAINT_MARKER"
  rmdir "$SYSTEMD_USER_DROPIN_DIR" 2>/dev/null || true
  echo "[完了] GNOME Kiosk 設定を解除し、$KIOSK_USER を通常 Ubuntu セッション（手動ログイン）へ戻しました。"
}

cmd_status() {
  echo "=== AI CleanGate GNOME Kiosk ステータス ==="
  printf "  公式 session 定義    : %s\n" \
    "$([ -f "/usr/share/wayland-sessions/${KIOSK_SESSION}.desktop" ] && echo "存在 ($KIOSK_SESSION)" || echo "未導入")"
  printf "  systemd user drop-in : %s\n" \
    "$([ -f "$SYSTEMD_USER_OVERRIDE" ] && stat -c '%U:%G %a (%n)' "$SYSTEMD_USER_OVERRIDE" || echo "未配置")"
  printf "  session.sh           : %s\n" \
    "$([ -f "$SESSION_SCRIPT" ] && stat -c '%U:%G %a (%n)' "$SESSION_SCRIPT" || echo "未配置")"
  for u in "$KIOSK_USER" "$ADMIN_USER"; do
    if [ -r "$ACCOUNTS_DIR/$u" ]; then
      printf "  AccountsService %-10s: %s\n" "$u" "$(grep -E '^Session=' "$ACCOUNTS_DIR/$u" || echo '(未指定)')"
    else
      printf "  AccountsService %-10s: (未配置または要 sudo)\n" "$u"
    fi
  done
  printf "  保守切替コマンド     : enter=%s exit=%s\n" \
    "$([ -x "$ENTER_MAINT_BIN" ] && echo "OK" || echo "未配置")" \
    "$([ -x "$EXIT_MAINT_BIN" ] && echo "OK" || echo "未配置")"
  if [ -r "$GDM_CONF" ]; then
    echo "--- $GDM_CONF ---"
    grep -E '^\s*(WaylandEnable|AutomaticLogin)' "$GDM_CONF" || echo "(未設定)"
  fi
}

SUBCMD="${1:-}"
shift || true

while [ $# -gt 0 ]; do
  case "$1" in
    --kiosk-user) KIOSK_USER="${2:-}"; shift 2 ;;
    --admin-user) ADMIN_USER="${2:-}"; shift 2 ;;
    --defer-autologin) DEFER_AUTOLOGIN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[ERROR] 不明なオプション: $1" >&2; usage; exit 1 ;;
  esac
done

case "$SUBCMD" in
  enable) cmd_enable ;;
  disable) cmd_disable ;;
  status) cmd_status ;;
  -h|--help|help|"") usage ;;
  *) echo "[ERROR] 不明なサブコマンド: $SUBCMD" >&2; usage; exit 1 ;;
esac
