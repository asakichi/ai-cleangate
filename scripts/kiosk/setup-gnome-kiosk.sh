#!/usr/bin/env bash
# AI CleanGate キオスク化 (M3): ロックダウン済み GNOME Shell 50 Wayland キオスクセッション・Chrome 監視ループ・保守切替セットアップ
#
# - Ubuntu 26.04 / GNOME 50 ネイティブ systemd セッション構造 ＋ root 改ざん根本防止 ＋ 日本語入力 (IBus/Mozc) 完全両立:
#   * /usr/share/gnome-shell/modes/cleangate-kiosk.json (root:root 0644)
#     hasOverview=false / hasRunDialog=false / hasWorkspaces=false / allowExtensions=false /
#     panel={left:[], center:[], right:["keyboard"]} により Overview・トップバー操作・拡張機能を排除しつつ IBusManager を維持
#   * /usr/local/libexec/cleangate-kiosk/start-session.sh (root:root 0755) + /usr/share/wayland-sessions/cleangate-kiosk.desktop
#   * /etc/systemd/user/gnome-session@cleangate-kiosk.target.d/session.conf + /etc/systemd/user/cleangate-kiosk-app.service
#   * /etc/systemd/user-environment-generators/90-cleangate-kiosk-dconf.sh + /etc/dconf/profile/cleangate-kiosk +
#     /etc/dconf/db/cleangate-kiosk.d/ (cleangate 専用ロックダウン・cg-admin 通常環境へは非影響)
#   * /usr/local/libexec/cleangate-kiosk/session.sh (root:root 0755)
#   * AccountsService: cleangate -> cleangate-kiosk / cg-admin -> ubuntu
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

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=scripts/kiosk/lib-kiosk.sh
source "$SCRIPT_DIR/lib-kiosk.sh"

GDM_CONF="/etc/gdm3/custom.conf"
BACKUP_DIR="/etc/cleangate/backups"
ACCOUNTS_DIR="/var/lib/AccountsService/users"
SESSION_LIBEXEC_DIR="/usr/local/libexec/cleangate-kiosk"
SESSION_SCRIPT="$SESSION_LIBEXEC_DIR/session.sh"
START_SESSION_SCRIPT="$SESSION_LIBEXEC_DIR/start-session.sh"
WAYLAND_SESSIONS_DIR="/usr/share/wayland-sessions"
KIOSK_DESKTOP_FILE="$WAYLAND_SESSIONS_DIR/cleangate-kiosk.desktop"
GNOME_SESSIONS_DIR="/usr/share/gnome-session/sessions"
KIOSK_SESSION_FILE="$GNOME_SESSIONS_DIR/cleangate-kiosk.session"
GNOME_MODES_DIR="/usr/share/gnome-shell/modes"
KIOSK_MODE_FILE="$GNOME_MODES_DIR/cleangate-kiosk.json"
SYSTEMD_USER_DIR="/etc/systemd/user"
KIOSK_TARGET_DROPIN_DIR="$SYSTEMD_USER_DIR/gnome-session@cleangate-kiosk.target.d"
KIOSK_TARGET_CONF="$KIOSK_TARGET_DROPIN_DIR/session.conf"
KIOSK_SHELL_DROPIN_DIR="$SYSTEMD_USER_DIR/org.gnome.Shell@cleangate-kiosk.service.d"
KIOSK_SHELL_DCONF_CONF="$KIOSK_SHELL_DROPIN_DIR/dconf.conf"
KIOSK_APP_UNIT="$SYSTEMD_USER_DIR/cleangate-kiosk-app.service"
USER_ENV_GEN_DIR="/etc/systemd/user-environment-generators"
DCONF_ENV_GEN="$USER_ENV_GEN_DIR/90-cleangate-kiosk-dconf.sh"
RESTRICTED_PANEL_TOOLS=("/usr/lib/mozc/mozc_tool" "/usr/bin/gkbd-keyboard-display")
KIOSK_DCONF_PROFILE="/etc/dconf/profile/cleangate-kiosk"
KIOSK_DCONF_DB_DIR="/etc/dconf/db/cleangate-kiosk.d"
KIOSK_DCONF_LOCKS_DIR="$KIOSK_DCONF_DB_DIR/locks"
KIOSK_DCONF_CONF="$KIOSK_DCONF_DB_DIR/10-cleangate-kiosk-lockdown"
KIOSK_DCONF_LOCKS="$KIOSK_DCONF_LOCKS_DIR/10-cleangate-kiosk-lockdown"
LEGACY_KIOSK_DROPIN_DIR="$SYSTEMD_USER_DIR/org.gnome.Kiosk.Script.service.d"
LEGACY_KIOSK_OVERRIDE="$LEGACY_KIOSK_DROPIN_DIR/override.conf"
ENTER_MAINT_BIN="/usr/local/sbin/cleangate-enter-maintenance"
EXIT_MAINT_BIN="/usr/local/sbin/cleangate-exit-maintenance"
MAINT_MARKER="/run/cleangate-maintenance-mode"

KIOSK_USER="cleangate"
ADMIN_USER="cg-admin"
KIOSK_SESSION="cleangate-kiosk"
ADMIN_SESSION="ubuntu"
DEFER_AUTOLOGIN=0

usage() {
  cat <<'EOF'
AI CleanGate ロックダウン GNOME Shell Wayland キオスクセットアップスクリプト (setup-gnome-kiosk.sh)

使い方:
  sudo bash scripts/kiosk/setup-gnome-kiosk.sh enable [--kiosk-user cleangate] [--admin-user cg-admin] [--defer-autologin]
      GNOME 50 ロックダウン済みカスタムセッション (cleangate-kiosk) ＋ cleangate 専用 dconf ロック ＋
      root 管理監視ループ・GDM3 設定・保守入退出コマンドを設定する。
      --defer-autologin 指定時は Stage 2 で cg-admin が確実に直接ログインできるよう
      GDM3 自動ログインを一時 OFF (AutomaticLoginEnable=false) のまま終了する。

  sudo bash scripts/kiosk/setup-gnome-kiosk.sh disable [--kiosk-user cleangate]
      cleangate のセッションを ubuntu へ戻し、キオスクセッション定義・専用 dconf ロック・
      session.sh・保守コマンドを撤去する。

  sudo bash scripts/kiosk/setup-gnome-kiosk.sh status [--kiosk-user cleangate] [--admin-user cg-admin]
      現在のキオスクセッション・モード JSON・systemd ユニット・専用 dconf・GDM3 設定を表示する。
EOF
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
import os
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

def append_emit():
    if out and not out[-1].endswith("\n"):
        out[-1] += "\n"
    out.extend(emit())

for raw in lines:
    st = raw.strip()
    if st.startswith("[") and st.endswith("]"):
        if in_daemon and not wrote:
            append_emit()
            wrote = True
        in_daemon = (st.lower() == "[daemon]")
        if in_daemon:
            daemon_found = True
        out.append(raw)
        continue
    if in_daemon and re.match(r"^\s*#?\s*(AutomaticLogin(Enable)?|WaylandEnable)\s*=", raw):
        if not wrote:
            append_emit()
            wrote = True
        continue
    out.append(raw)

if in_daemon and not wrote:
    append_emit()
if not daemon_found:
    if out and not out[-1].endswith("\n"):
        out[-1] += "\n"
    out.append("\n[daemon]\n")
    out.extend(emit())

tmp_path = Path(f"{conf_path}.tmp.{os.getpid()}")
with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
    fh.write("".join(out))
    fh.flush()
    os.fsync(fh.fileno())
os.chmod(tmp_path, 0o644)
os.replace(tmp_path, conf_path)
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
  # ユーザー領域の古い・不正なキオスク起動スクリプトおよび systemd ユーザー上書きユニット（テンプレート含む）を徹底掃除
  if [ -n "$kiosk_home" ]; then
    rm -f "$kiosk_home/.local/bin/gnome-kiosk-script"
    rm -rf "$kiosk_home/.config/systemd/user/org.gnome.Kiosk.Script.service" \
           "$kiosk_home/.config/systemd/user/org.gnome.Kiosk.Script.service.d" \
           "$kiosk_home/.config/systemd/user/cleangate-kiosk-app.service" \
           "$kiosk_home/.config/systemd/user/cleangate-kiosk-app.service.d" \
           "$kiosk_home/.config/systemd/user/org.gnome.Shell@.service" \
           "$kiosk_home/.config/systemd/user/org.gnome.Shell@.service.d" \
           "$kiosk_home/.config/systemd/user/org.gnome.Shell@cleangate-kiosk.service" \
           "$kiosk_home/.config/systemd/user/org.gnome.Shell@cleangate-kiosk.service.d" \
           "$kiosk_home/.config/systemd/user/gnome-session@.target" \
           "$kiosk_home/.config/systemd/user/gnome-session@.target.d" \
           "$kiosk_home/.config/systemd/user/gnome-session@cleangate-kiosk.target" \
           "$kiosk_home/.config/systemd/user/gnome-session@cleangate-kiosk.target.d"
  fi
  # 旧 gnome-kiosk-script-wayland 時代の drop-in が残っていれば掃除
  rm -f "$LEGACY_KIOSK_OVERRIDE"
  rmdir "$LEGACY_KIOSK_DROPIN_DIR" 2>/dev/null || true

  install -d -o root -g root -m 0755 \
    "$SESSION_LIBEXEC_DIR" \
    "$WAYLAND_SESSIONS_DIR" \
    "$GNOME_SESSIONS_DIR" \
    "$GNOME_MODES_DIR" \
    "$SYSTEMD_USER_DIR" \
    "$KIOSK_TARGET_DROPIN_DIR" \
    "$KIOSK_SHELL_DROPIN_DIR" \
    "$USER_ENV_GEN_DIR"

  local tmp_mode tmp_desktop tmp_gsess tmp_start tmp_target tmp_shell_dconf tmp_app tmp_gen tmp_sh
  kiosk_mktemp tmp_mode
  kiosk_mktemp tmp_desktop
  kiosk_mktemp tmp_gsess
  kiosk_mktemp tmp_start
  kiosk_mktemp tmp_target
  kiosk_mktemp tmp_shell_dconf
  kiosk_mktemp tmp_app
  kiosk_mktemp tmp_gen
  kiosk_mktemp tmp_sh

  # 1) GNOME Shell 50 専用キオスクモード JSON
  #    - parentMode="user" からの危険コンポーネント (polkitAgent/keyring/autorunManager/automountManager) と
  #      設定・通知・WMメニュー・画面録画・ウェルカムダイアログの継承をすべて明示遮断する
  #    - panel は right に "keyboard" のみ維持し GNOME Shell の InputSourceManager / IBusManager を正常稼働させ、
  #      付随 GUI ツール (mozc_tool / gkbd-keyboard-display) は DAC 権限 (0750 root:sudo) で cleangate 実行を構造遮断する
  cat > "$tmp_mode" <<'EOF'
{
  "parentMode": "user",
  "hasOverview": false,
  "hasRunDialog": false,
  "hasWorkspaces": false,
  "hasNotifications": false,
  "hasWmMenus": false,
  "allowExtensions": false,
  "allowSettings": false,
  "allowScreencast": false,
  "showWelcomeDialog": false,
  "enabledExtensions": [],
  "components": [],
  "panel": {
    "left": [],
    "center": [],
    "right": ["keyboard"]
  }
}
EOF
  python3 -m json.tool "$tmp_mode" >/dev/null

  # 2) セッション起動ラッパー（gnome-session 起動前および既存 systemd --user へ cleangate 専用 dconf プロファイルを強制注入）
  cat > "$tmp_start" <<'EOF'
#!/usr/bin/env bash
# AI CleanGate: cleangate-kiosk セッション起動ラッパー (root:root 0755)
export DCONF_PROFILE="cleangate-kiosk"
systemctl --user set-environment DCONF_PROFILE=cleangate-kiosk 2>/dev/null || true
dbus-update-activation-environment --systemd DCONF_PROFILE=cleangate-kiosk 2>/dev/null || true
exec /usr/bin/gnome-session --session=cleangate-kiosk
EOF
  bash -n "$tmp_start"

  # 3) Wayland セッション定義 (/usr/share/wayland-sessions/cleangate-kiosk.desktop)
  cat > "$tmp_desktop" <<EOF
[Desktop Entry]
Name=AI CleanGate Kiosk
Comment=AI CleanGate Locked-down GNOME Shell Wayland Kiosk Session
Exec=${START_SESSION_SCRIPT}
Type=Application
DesktopNames=cleangate-kiosk;GNOME
EOF

  # 3b) GNOME 50 セッション定義 (/usr/share/gnome-session/sessions/cleangate-kiosk.session)
  #     gnome-session-service --session=%i が参照する必須定義（ubuntu.session と同型）
  cat > "$tmp_gsess" <<'EOF'
[GNOME Session]
Name=AI CleanGate Kiosk
EOF

  # 4) GNOME 50 systemd ユーザーセッション drop-in（ubuntu.session.conf と同型＋キオスク監視サービス連携）
  cat > "$tmp_target" <<'EOF'
[Unit]
Requires=gnome-session-services.target
Requires=org.gnome.Shell@cleangate-kiosk.service
Wants=cleangate-kiosk-app.service
EOF

  # 4b) org.gnome.Shell@cleangate-kiosk.service 専用 drop-in（非再起動切替時も DCONF_PROFILE を確実強制）
  cat > "$tmp_shell_dconf" <<'EOF'
[Service]
Environment=DCONF_PROFILE=cleangate-kiosk
EOF

  # 5) キオスク Chrome 監視サービス（root 管理・cleangate 限定・保守モード時は起動抑止）
  cat > "$tmp_app" <<EOF
[Unit]
Description=AI CleanGate Kiosk Browser Watchdog
PartOf=graphical-session.target
After=gnome-session-initialized.target
ConditionUser=${KIOSK_USER}
ConditionPathExists=!${MAINT_MARKER}

[Service]
Type=simple
ExecStart=${SESSION_SCRIPT}
Restart=on-failure
RestartSec=1
EOF

  # 6) systemd user-environment-generator（cleangate ユーザーのみ DCONF_PROFILE=cleangate-kiosk を適用し cg-admin へ非影響）
  cat > "$tmp_gen" <<EOF
#!/bin/sh
# AI CleanGate: キオスクユーザー (${KIOSK_USER}) のみに専用 dconf ロックダウンプロファイルを適用する
if [ "\$(/usr/bin/id -un 2>/dev/null || true)" = "${KIOSK_USER}" ]; then
  printf 'DCONF_PROFILE=cleangate-kiosk\n'
fi
EOF
  sh -n "$tmp_gen"

  # 7) Chrome 監視ループ本体（実機実証済みの Wayland + GTK3 + IBus/Mozc 構成）
  cat > "$tmp_sh" <<'EOF'
#!/usr/bin/env bash
# AI CleanGate ロックダウン GNOME Shell Wayland キオスク監視スクリプト
# 配置先: /usr/local/libexec/cleangate-kiosk/session.sh (root:root 0755・cleangate 書換不可)

set -u

# GNOME Shell 50 本体の Wayland IBusManager と Chrome Wayland + GTK3 IME への干渉を避けるため
# レガシー IM 環境変数を解除する
unset GTK_IM_MODULE QT_IM_MODULE XMODIFIERS
export LANG="${LANG:-ja_JP.UTF-8}"

URL="http://127.0.0.1:8501"
HEALTH_URL="http://127.0.0.1:8501/_stcore/health"
RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
PROFILE_DIR="${RUNTIME_DIR}/cleangate-chrome-profile"
RUNTIME_LOG="$HOME/.cache/cleangate-ime-runtime.log"

# 1. 日本語入力ソース (IBus / Mozc) を [('ibus', 'mozc-jp'), ('xkb', 'jp')]（mozc-jp 先頭の 2 件構成）へ整合（非破壊）
#    - GNOME Shell 50 本体が自前で正規の ibus-daemon を起動・制御するため、
#      session.sh 側で ibus-daemon を手動起動・置換 (-r) してはいけない。
#    - 評価機実機 A/B テスト（s2 単独 1 件=NG / s3 2 件構成=OK）により、GNOME Shell 50 Wayland + Mozc では
#      ('xkb', 'jp') 併置が必須であることを確認済み。mozc-jp を先頭に配置し起動直後から半角/全角切替を有効化する。
if command -v gsettings >/dev/null 2>&1; then
  current_sources="$(gsettings get org.gnome.desktop.input-sources sources 2>/dev/null || true)"
  if [ "$current_sources" != "[('ibus', 'mozc-jp'), ('xkb', 'jp')]" ]; then
    gsettings set org.gnome.desktop.input-sources sources "[('ibus', 'mozc-jp'), ('xkb', 'jp')]" >/dev/null 2>&1 || true
  fi
  current_mru="$(gsettings get org.gnome.desktop.input-sources mru-sources 2>/dev/null || true)"
  if [ "$current_mru" != "[('ibus', 'mozc-jp'), ('xkb', 'jp')]" ]; then
    gsettings set org.gnome.desktop.input-sources mru-sources "[('ibus', 'mozc-jp'), ('xkb', 'jp')]" >/dev/null 2>&1 || true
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

# 3. GNOME Shell 自身の IBus 初期化完了を読み取り専用で待機（最大 5 秒）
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

  # 保守診断用ランタイム環境記録（個人情報・機密を含まない環境値のみ、symlink 拒否・0600）
  mkdir -p "$HOME/.cache" 2>/dev/null || true
  if [ ! -L "$RUNTIME_LOG" ]; then
    {
      printf 'mode=standard:cleangate-kiosk\n'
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

  # --kiosk と URL 直接指定に統一（--app 併用による二重ウィンドウ抑止）
  # --password-store=basic で自動ログイン時の Unlock Login Keyring ダイアログを抑止
  # --ozone-platform=wayland --gtk-version=3 --enable-wayland-ime で
  #   GNOME Shell 50 (Wayland) 上での Chrome 159 + IBus/Mozc 日本語入力を正常動作させる（評価機実機実証済）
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
  bash -n "$tmp_sh"

  install -o root -g root -m 0644 "$tmp_mode" "$KIOSK_MODE_FILE"
  install -o root -g root -m 0755 "$tmp_start" "$START_SESSION_SCRIPT"
  install -o root -g root -m 0644 "$tmp_desktop" "$KIOSK_DESKTOP_FILE"
  install -o root -g root -m 0644 "$tmp_gsess" "$KIOSK_SESSION_FILE"
  install -o root -g root -m 0644 "$tmp_target" "$KIOSK_TARGET_CONF"
  install -o root -g root -m 0644 "$tmp_shell_dconf" "$KIOSK_SHELL_DCONF_CONF"
  install -o root -g root -m 0644 "$tmp_app" "$KIOSK_APP_UNIT"
  install -o root -g root -m 0755 "$tmp_gen" "$DCONF_ENV_GEN"
  install -o root -g root -m 0755 "$tmp_sh" "$SESSION_SCRIPT"

  # 旧バージョンの IME テスト原本バックアップが残っていると restore 時に先祖返りするためクリアする
  rm -f \
    "$BACKUP_DIR/session.sh.ime-test.orig" \
    "$BACKUP_DIR/cleangate-kiosk.json.ime-test.orig" \
    "$BACKUP_DIR/10-cleangate-kiosk-lockdown.ime-test.orig" \
    "$BACKUP_DIR/10-cleangate-kiosk-lockdown.locks.ime-test.orig"
}

restrict_panel_helper_tools() {
  # panel.right=["keyboard"] 経由で起動され得る GUI ツール (mozc_tool / gkbd-keyboard-display) を
  # root:sudo 0750 へ制限し、特権剥奪済みの cleangate からの起動を DAC レベルで構造遮断する（cg-admin は利用可）
  local bin
  if ! getent group sudo >/dev/null 2>&1; then
    return 0
  fi
  for bin in "${RESTRICTED_PANEL_TOOLS[@]}"; do
    if [ -f "$bin" ] && [ ! -L "$bin" ]; then
      if command -v dpkg-statoverride >/dev/null 2>&1; then
        dpkg-statoverride --force --update --add root sudo 0750 "$bin" >/dev/null 2>&1 || {
          chown root:sudo "$bin"
          chmod 0750 "$bin"
        }
      else
        chown root:sudo "$bin"
        chmod 0750 "$bin"
      fi
    fi
  done
}

restore_panel_helper_tools() {
  local bin
  for bin in "${RESTRICTED_PANEL_TOOLS[@]}"; do
    if command -v dpkg-statoverride >/dev/null 2>&1 && dpkg-statoverride --list "$bin" >/dev/null 2>&1; then
      dpkg-statoverride --remove "$bin" >/dev/null 2>&1 || true
    fi
    if [ -f "$bin" ] && [ ! -L "$bin" ]; then
      chown root:root "$bin"
      chmod 0755 "$bin"
    fi
  done
}

install_kiosk_dconf_lockdown() {
  # cleangate 専用 dconf プロファイル・DB・ロック（cg-admin の通常保守作業には一切影響しない）
  install -d -o root -g root -m 0755 /etc/dconf/profile "$KIOSK_DCONF_DB_DIR" "$KIOSK_DCONF_LOCKS_DIR"

  local tmp_prof tmp_cfg tmp_lock
  kiosk_mktemp tmp_prof
  kiosk_mktemp tmp_cfg
  kiosk_mktemp tmp_lock

  cat > "$tmp_prof" <<'EOF'
user-db:user
system-db:local
system-db:cleangate-kiosk
EOF

  cat > "$tmp_cfg" <<'EOF'
# AI CleanGate Kiosk (cleangate 専用): GNOME Shell 脱出経路・端末・拡張・ショートカット完全遮断
[org/gnome/desktop/lockdown]
disable-command-line=true
disable-log-out=true
disable-user-switching=true
disable-lock-screen=true
disable-printing=true
disable-print-setup=true
disable-save-to-disk=true
disable-application-handlers=true

[org/gnome/desktop/interface]
enable-hot-corners=false
toolkit-accessibility=false

[org/gnome/desktop/notifications]
show-banners=false

[org/gnome/desktop/media-handling]
automount=false
automount-open=false
autorun-never=true

[org/gnome/shell]
disable-user-extensions=true
enabled-extensions=@as []
favorite-apps=@as []
development-tools=false
welcome-dialog-last-shown-version='99.0'

[org/gnome/shell/keybindings]
toggle-overview=@as []
toggle-application-view=@as []
toggle-message-tray=@as []
toggle-quick-settings=@as []
focus-active-notification=@as []
show-screen-recording-ui=@as []
show-screenshot-ui=@as []
screenshot=@as []
screenshot-window=@as []

[org/gnome/settings-daemon/plugins/media-keys]
terminal=@as []
terminal-static=@as []
logout=@as []
logout-static=@as []
screensaver=@as []
screensaver-static=@as []
help=@as []
help-static=@as []
home=@as []
home-static=@as []
www=@as []
www-static=@as []
control-center=@as []
control-center-static=@as []
search=@as []
search-static=@as []
email=@as []
email-static=@as []
calculator=@as []
calculator-static=@as []
magnifier=@as []
magnifier-static=@as []
screenreader=@as []
screenreader-static=@as []
on-screen-keyboard=@as []
custom-keybindings=@as []

[org/gnome/desktop/wm/keybindings]
close=@as []
minimize=@as []
unmaximize=@as []
toggle-maximized=@as []
toggle-fullscreen=@as []
activate-window-menu=@as []
begin-move=@as []
begin-resize=@as []
switch-applications=@as []
switch-applications-backward=@as []
switch-windows=@as []
switch-windows-backward=@as []
switch-group=@as []
switch-group-backward=@as []
cycle-windows=@as []
cycle-windows-backward=@as []
cycle-group=@as []
cycle-group-backward=@as []
panel-main-menu=@as []
panel-run-dialog=@as []
show-desktop=@as []

[org/gnome/desktop/wm/preferences]
num-workspaces=1

[org/gnome/mutter]
overlay-key=''
edge-tiling=false
dynamic-workspaces=false

[org/gnome/mutter/keybindings]
toggle-tiled-left=@as []
toggle-tiled-right=@as []

[org/gnome/desktop/input-sources]
sources=[('ibus', 'mozc-jp'), ('xkb', 'jp')]
per-window=false
EOF

  cat > "$tmp_lock" <<'EOF'
/org/gnome/desktop/lockdown/disable-command-line
/org/gnome/desktop/lockdown/disable-log-out
/org/gnome/desktop/lockdown/disable-user-switching
/org/gnome/desktop/lockdown/disable-lock-screen
/org/gnome/desktop/lockdown/disable-printing
/org/gnome/desktop/lockdown/disable-print-setup
/org/gnome/desktop/lockdown/disable-save-to-disk
/org/gnome/desktop/lockdown/disable-application-handlers
/org/gnome/desktop/interface/enable-hot-corners
/org/gnome/desktop/interface/toolkit-accessibility
/org/gnome/desktop/notifications/show-banners
/org/gnome/desktop/media-handling/automount
/org/gnome/desktop/media-handling/automount-open
/org/gnome/desktop/media-handling/autorun-never
/org/gnome/shell/disable-user-extensions
/org/gnome/shell/enabled-extensions
/org/gnome/shell/favorite-apps
/org/gnome/shell/development-tools
/org/gnome/shell/welcome-dialog-last-shown-version
/org/gnome/shell/keybindings/toggle-overview
/org/gnome/shell/keybindings/toggle-application-view
/org/gnome/shell/keybindings/toggle-message-tray
/org/gnome/shell/keybindings/toggle-quick-settings
/org/gnome/shell/keybindings/focus-active-notification
/org/gnome/shell/keybindings/show-screen-recording-ui
/org/gnome/shell/keybindings/show-screenshot-ui
/org/gnome/shell/keybindings/screenshot
/org/gnome/shell/keybindings/screenshot-window
/org/gnome/settings-daemon/plugins/media-keys/terminal
/org/gnome/settings-daemon/plugins/media-keys/terminal-static
/org/gnome/settings-daemon/plugins/media-keys/logout
/org/gnome/settings-daemon/plugins/media-keys/logout-static
/org/gnome/settings-daemon/plugins/media-keys/screensaver
/org/gnome/settings-daemon/plugins/media-keys/screensaver-static
/org/gnome/settings-daemon/plugins/media-keys/help
/org/gnome/settings-daemon/plugins/media-keys/help-static
/org/gnome/settings-daemon/plugins/media-keys/home
/org/gnome/settings-daemon/plugins/media-keys/home-static
/org/gnome/settings-daemon/plugins/media-keys/www
/org/gnome/settings-daemon/plugins/media-keys/www-static
/org/gnome/settings-daemon/plugins/media-keys/control-center
/org/gnome/settings-daemon/plugins/media-keys/control-center-static
/org/gnome/settings-daemon/plugins/media-keys/search
/org/gnome/settings-daemon/plugins/media-keys/search-static
/org/gnome/settings-daemon/plugins/media-keys/email
/org/gnome/settings-daemon/plugins/media-keys/email-static
/org/gnome/settings-daemon/plugins/media-keys/calculator
/org/gnome/settings-daemon/plugins/media-keys/calculator-static
/org/gnome/settings-daemon/plugins/media-keys/magnifier
/org/gnome/settings-daemon/plugins/media-keys/magnifier-static
/org/gnome/settings-daemon/plugins/media-keys/screenreader
/org/gnome/settings-daemon/plugins/media-keys/screenreader-static
/org/gnome/settings-daemon/plugins/media-keys/on-screen-keyboard
/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings
/org/gnome/desktop/wm/keybindings/close
/org/gnome/desktop/wm/keybindings/minimize
/org/gnome/desktop/wm/keybindings/unmaximize
/org/gnome/desktop/wm/keybindings/toggle-maximized
/org/gnome/desktop/wm/keybindings/toggle-fullscreen
/org/gnome/desktop/wm/keybindings/activate-window-menu
/org/gnome/desktop/wm/keybindings/begin-move
/org/gnome/desktop/wm/keybindings/begin-resize
/org/gnome/desktop/wm/keybindings/switch-applications
/org/gnome/desktop/wm/keybindings/switch-applications-backward
/org/gnome/desktop/wm/keybindings/switch-windows
/org/gnome/desktop/wm/keybindings/switch-windows-backward
/org/gnome/desktop/wm/keybindings/switch-group
/org/gnome/desktop/wm/keybindings/switch-group-backward
/org/gnome/desktop/wm/keybindings/cycle-windows
/org/gnome/desktop/wm/keybindings/cycle-windows-backward
/org/gnome/desktop/wm/keybindings/cycle-group
/org/gnome/desktop/wm/keybindings/cycle-group-backward
/org/gnome/desktop/wm/keybindings/panel-main-menu
/org/gnome/desktop/wm/keybindings/panel-run-dialog
/org/gnome/desktop/wm/keybindings/show-desktop
/org/gnome/desktop/wm/preferences/num-workspaces
/org/gnome/mutter/overlay-key
/org/gnome/mutter/edge-tiling
/org/gnome/mutter/dynamic-workspaces
/org/gnome/mutter/keybindings/toggle-tiled-left
/org/gnome/mutter/keybindings/toggle-tiled-right
/org/gnome/desktop/input-sources/sources
/org/gnome/desktop/input-sources/per-window
EOF

  install -o root -g root -m 0644 "$tmp_prof" "$KIOSK_DCONF_PROFILE"
  install -o root -g root -m 0644 "$tmp_cfg" "$KIOSK_DCONF_CONF"
  install -o root -g root -m 0644 "$tmp_lock" "$KIOSK_DCONF_LOCKS"
  command -v dconf >/dev/null 2>&1 && dconf update
}

install_maintenance_switch_commands() {
  local tmp_enter tmp_exit
  kiosk_mktemp tmp_enter
  kiosk_mktemp tmp_exit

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

# GDM3 自動ログインを確実に無効化（セクション認識 INI 書換後に GDM3 を再起動して設定を再読込させる）
python3 - "${GDM_CONF}" <<'PYEOF'
import os
from pathlib import Path
import re
import sys

p = Path(sys.argv[1])
if not p.is_file():
    sys.exit(0)
lines = p.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
emit = ["WaylandEnable=true\n", "AutomaticLoginEnable=false\n"]
out = []
in_daemon = False
daemon_found = False
wrote = False

def append_emit():
    if out and not out[-1].endswith("\n"):
        out[-1] += "\n"
    out.extend(emit)

for raw in lines:
    st = raw.strip()
    if st.startswith("[") and st.endswith("]"):
        if in_daemon and not wrote:
            append_emit()
            wrote = True
        in_daemon = (st.lower() == "[daemon]")
        if in_daemon:
            daemon_found = True
        out.append(raw)
        continue
    if in_daemon and re.match(r"^\s*#?\s*(AutomaticLogin(Enable)?|WaylandEnable)\s*=", raw):
        if not wrote:
            append_emit()
            wrote = True
        continue
    out.append(raw)
if in_daemon and not wrote:
    append_emit()
if not daemon_found:
    if out and not out[-1].endswith("\n"):
        out[-1] += "\n"
    out.append("\n[daemon]\n")
    out.extend(emit)
tmp_path = Path(f"{p}.tmp.{os.getpid()}")
with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
    fh.write("".join(out))
    fh.flush()
    os.fsync(fh.fileno())
os.chmod(tmp_path, 0o644)
os.replace(tmp_path, p)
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
import os
from pathlib import Path
import re
import sys

p = Path(sys.argv[1])
kiosk_user = sys.argv[2]
if not p.is_file():
    sys.exit(1)
lines = p.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
emit = [
    "WaylandEnable=true\n",
    "AutomaticLoginEnable=true\n",
    f"AutomaticLogin={kiosk_user}\n",
]
out = []
in_daemon = False
daemon_found = False
wrote = False

def append_emit():
    if out and not out[-1].endswith("\n"):
        out[-1] += "\n"
    out.extend(emit)

for raw in lines:
    st = raw.strip()
    if st.startswith("[") and st.endswith("]"):
        if in_daemon and not wrote:
            append_emit()
            wrote = True
        in_daemon = (st.lower() == "[daemon]")
        if in_daemon:
            daemon_found = True
        out.append(raw)
        continue
    if in_daemon and re.match(r"^\s*#?\s*(AutomaticLogin(Enable)?|WaylandEnable)\s*=", raw):
        if not wrote:
            append_emit()
            wrote = True
        continue
    out.append(raw)
if in_daemon and not wrote:
    append_emit()
if not daemon_found:
    if out and not out[-1].endswith("\n"):
        out[-1] += "\n"
    out.append("\n[daemon]\n")
    out.extend(emit)
tmp_path = Path(f"{p}.tmp.{os.getpid()}")
with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
    fh.write("".join(out))
    fh.flush()
    os.fsync(fh.fileno())
os.chmod(tmp_path, 0o644)
os.replace(tmp_path, p)
PYEOF

logger -t cleangate-maintenance "Exiting maintenance mode (restored GDM autologin for ${KIOSK_USER})" 2>/dev/null || true
echo "[完了] キオスク自動ログイン (${KIOSK_USER}) を復元しました。"
echo "  外部通信遮断を確認（sudo cleangate-airgap status）のうえ、sudo reboot でキオスク画面へ戻ってください。"
EOF

  bash -n "$tmp_enter"
  bash -n "$tmp_exit"
  install -o root -g root -m 0755 "$tmp_enter" "$ENTER_MAINT_BIN"
  install -o root -g root -m 0755 "$tmp_exit" "$EXIT_MAINT_BIN"
}

configure_kiosk_input_sources() {
  # 初回起動 1 秒目から GNOME Shell 50 Wayland + Mozc の日本語入力が確実に動作するよう
  # 実機検証済みの 2 件構成 [('ibus', 'mozc-jp'), ('xkb', 'jp')]（mozc-jp 先頭）へ事前整合する
  if ! command -v dbus-run-session >/dev/null 2>&1 || ! command -v gsettings >/dev/null 2>&1; then
    return 0
  fi
  sudo -H -u "$KIOSK_USER" env -u DBUS_SESSION_BUS_ADDRESS -u XDG_RUNTIME_DIR -u DCONF_PROFILE \
    dbus-run-session -- bash -s <<'EOS' >/dev/null 2>&1 || true
cur_src="$(gsettings get org.gnome.desktop.input-sources sources 2>/dev/null || true)"
if [ "$cur_src" != "[('ibus', 'mozc-jp'), ('xkb', 'jp')]" ]; then
  gsettings set org.gnome.desktop.input-sources sources "[('ibus', 'mozc-jp'), ('xkb', 'jp')]"
fi
cur_mru="$(gsettings get org.gnome.desktop.input-sources mru-sources 2>/dev/null || true)"
if [ "$cur_mru" != "[('ibus', 'mozc-jp'), ('xkb', 'jp')]" ]; then
  gsettings set org.gnome.desktop.input-sources mru-sources "[('ibus', 'mozc-jp'), ('xkb', 'jp')]"
fi
cur_pw="$(gsettings get org.gnome.desktop.input-sources per-window 2>/dev/null || true)"
if [ "$cur_pw" != "false" ]; then
  gsettings set org.gnome.desktop.input-sources per-window false
fi
gsettings reset org.gnome.desktop.input-sources current 2>/dev/null || true
EOS
}

cmd_enable() {
  require_root
  validate_username "$KIOSK_USER" "--kiosk-user" --no-root
  validate_username "$ADMIN_USER" "--admin-user" --no-root
  if [ ! -x /usr/bin/gnome-shell ] || [ ! -x /usr/bin/gnome-session ]; then
    echo "[ERROR] /usr/bin/gnome-shell または /usr/bin/gnome-session が見つかりません。" >&2
    exit 1
  fi
  if [ ! -f /usr/lib/systemd/user/org.gnome.Shell@.service ]; then
    echo "[ERROR] /usr/lib/systemd/user/org.gnome.Shell@.service が見つかりません（GNOME 50 標準環境が必要です）。" >&2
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

  echo "[1/4] ロックダウン済み GNOME Shell キオスクセッション定義・監視スクリプト・専用 dconf ロックを配置しています..."
  install_kiosk_session_files
  restrict_panel_helper_tools
  install_kiosk_dconf_lockdown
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
  echo "[完了] ロックダウン済み GNOME Shell Wayland キオスクセッション設定が完了しました。"
  echo "  セッション名     : $KIOSK_SESSION (GNOME Shell 50 カスタムキオスクモード)"
  echo "  モード定義 JSON  : $KIOSK_MODE_FILE (root:root 0644)"
  echo "  セッション定義   : $KIOSK_DESKTOP_FILE / $KIOSK_SESSION_FILE / $KIOSK_TARGET_CONF"
  echo "  監視サービス     : $KIOSK_APP_UNIT -> $SESSION_SCRIPT (root:root 0755)"
  echo "  専用 dconf ロック: $KIOSK_DCONF_PROFILE / $KIOSK_DCONF_LOCKS (cg-admin 非影響)"
  echo "  保守切替コマンド : $ENTER_MAINT_BIN / $EXIT_MAINT_BIN"
}

cmd_disable() {
  require_root
  validate_username "$KIOSK_USER" "--kiosk-user" --no-root
  set_accounts_service_session "$KIOSK_USER" "$ADMIN_SESSION"
  update_gdm_autologin "disable" "$KIOSK_USER"
  rm -f \
    "$KIOSK_DESKTOP_FILE" \
    "$KIOSK_SESSION_FILE" \
    "$KIOSK_MODE_FILE" \
    "$KIOSK_TARGET_CONF" \
    "$KIOSK_SHELL_DCONF_CONF" \
    "$KIOSK_APP_UNIT" \
    "$DCONF_ENV_GEN" \
    "$START_SESSION_SCRIPT" \
    "$SESSION_SCRIPT" \
    "$KIOSK_DCONF_PROFILE" \
    "$KIOSK_DCONF_CONF" \
    "$KIOSK_DCONF_LOCKS" \
    "$LEGACY_KIOSK_OVERRIDE" \
    "$ENTER_MAINT_BIN" \
    "$EXIT_MAINT_BIN" \
    "$MAINT_MARKER"
  rmdir "$KIOSK_TARGET_DROPIN_DIR" "$KIOSK_SHELL_DROPIN_DIR" "$LEGACY_KIOSK_DROPIN_DIR" "$KIOSK_DCONF_LOCKS_DIR" "$KIOSK_DCONF_DB_DIR" 2>/dev/null || true
  rm -f /etc/dconf/db/cleangate-kiosk
  restore_panel_helper_tools
  command -v dconf >/dev/null 2>&1 && dconf update
  echo "[完了] ロックダウン GNOME Shell キオスク設定を解除し、$KIOSK_USER を通常 Ubuntu セッション（手動ログイン）へ戻しました。"
}

cmd_status() {
  echo "=== AI CleanGate キオスクセッション ステータス ==="
  printf "  Wayland session 定義 : %s\n" \
    "$([ -f "$KIOSK_DESKTOP_FILE" ] && stat -c '%U:%G %a (%n)' "$KIOSK_DESKTOP_FILE" || echo "未配置")"
  printf "  GNOME session 定義   : %s\n" \
    "$([ -f "$KIOSK_SESSION_FILE" ] && stat -c '%U:%G %a (%n)' "$KIOSK_SESSION_FILE" || echo "未配置")"
  printf "  GNOME Shell mode     : %s\n" \
    "$([ -f "$KIOSK_MODE_FILE" ] && stat -c '%U:%G %a (%n)' "$KIOSK_MODE_FILE" || echo "未配置")"
  printf "  systemd target conf  : %s\n" \
    "$([ -f "$KIOSK_TARGET_CONF" ] && stat -c '%U:%G %a (%n)' "$KIOSK_TARGET_CONF" || echo "未配置")"
  printf "  キオスク監視サービス : %s\n" \
    "$([ -f "$KIOSK_APP_UNIT" ] && stat -c '%U:%G %a (%n)' "$KIOSK_APP_UNIT" || echo "未配置")"
  printf "  専用 dconf 環境注入  : %s\n" \
    "$([ -f "$DCONF_ENV_GEN" ] && stat -c '%U:%G %a (%n)' "$DCONF_ENV_GEN" || echo "未配置")"
  printf "  専用 dconf ロック    : %s\n" \
    "$([ -f "$KIOSK_DCONF_LOCKS" ] && stat -c '%U:%G %a (%n)' "$KIOSK_DCONF_LOCKS" || echo "未配置")"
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
    --kiosk-user) require_opt_arg "$1" "$#"; KIOSK_USER="$2"; shift 2 ;;
    --admin-user) require_opt_arg "$1" "$#"; ADMIN_USER="$2"; shift 2 ;;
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
