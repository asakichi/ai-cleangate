#!/usr/bin/env bash
# AI CleanGate キオスク化 (M2/M4): 3 アカウント分離・配置移行・権限剥奪スクリプト
#
# 3 アカウント構成:
#   - cg-admin      : 保守管理者（sudo / adm、通常 Ubuntu セッション）
#   - cleangate     : キオスク表示専用（GNOME Kiosk Wayland、特権グループ全剥奪）
#   - streamlit-svc : アプリ実行専用（nologin、/var/lib/cleangate/DATA 専有）
#
# Usage:
#   sudo bash scripts/kiosk/setup-kiosk-accounts.sh init [--source-dir /home/cleangate/ai-cleangate] [--admin-user cg-admin] [--kiosk-user cleangate] [--svc-user streamlit-svc]
#   sudo bash scripts/kiosk/setup-kiosk-accounts.sh revoke-kiosk-privs [--admin-user cg-admin] [--kiosk-user cleangate] [--yes]
#   sudo bash scripts/kiosk/setup-kiosk-accounts.sh status [--admin-user cg-admin] [--kiosk-user cleangate] [--svc-user streamlit-svc]

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
DEFAULT_SOURCE_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
APP_DEST="/opt/ai-cleangate"
VAR_BASE="/var/lib/cleangate"
DATA_DEST="/var/lib/cleangate/DATA"
BACKUP_DIR="/etc/cleangate/backups"

ADMIN_USER="cg-admin"
KIOSK_USER="cleangate"
SVC_USER="streamlit-svc"
SOURCE_DIR=""
ASSUME_YES=0
SKIP_VENV_CHECK=0

EXCESS_GROUPS=(sudo lxd adm cdrom dip plugdev lpadmin ollama docker kvm)

usage() {
  cat <<'EOF'
AI CleanGate 3 アカウント分離・配置移行スクリプト (setup-kiosk-accounts.sh)

使い方:
  sudo bash scripts/kiosk/setup-kiosk-accounts.sh init [オプション]
      cg-admin / streamlit-svc / cleangate を整備し、アプリ本体を /opt/ai-cleangate (RO)、
      永続データを /var/lib/cleangate/DATA (streamlit-svc 0700) へ非破壊移行する。
      ※この段階ではまだ cleangate の sudo 等は剥奪しません（cg-admin 実ログイン確認後に剥奪）。

  sudo bash scripts/kiosk/setup-kiosk-accounts.sh revoke-kiosk-privs [オプション]
      cg-admin の存在・sudo 所属・パスワード設定済みを機械確認したうえで、
      cleangate から sudo / lxd / adm / lpadmin / plugdev / cdrom / dip / ollama 等を全剥奪する。

  sudo bash scripts/kiosk/setup-kiosk-accounts.sh status [オプション]
      3 アカウント・グループ・/opt/ai-cleangate・/var/lib/cleangate/DATA の状態を表示する。

オプション:
  --source-dir <path>   移行元アプリディレクトリ（既定: スクリプト親または /home/cleangate/ai-cleangate）
  --admin-user <name>   保守管理者ユーザー名（既定: cg-admin）
  --kiosk-user <name>   キオスク表示ユーザー名（既定: cleangate）
  --svc-user <name>     アプリ実行ユーザー名（既定: streamlit-svc）
  --yes                 確認プロンプトを自動承認
  --skip-venv-check     移行後の .venv import 検証をスキップ
  -h, --help            このヘルプを表示
EOF
}

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください。" >&2
    exit 1
  fi
}

validate_username() {
  local name="$1"
  if ! [[ "$name" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]]; then
    echo "[ERROR] ユーザー名の形式が不正です: $name" >&2
    exit 1
  fi
  if [ "$name" = "root" ]; then
    echo "[ERROR] root は指定できません。" >&2
    exit 1
  fi
}

rewrite_venv_paths() {
  local old_venv="$1"
  local new_venv="$2"
  python3 - "$old_venv" "$new_venv" <<'PYEOF'
from pathlib import Path
import sys

old_venv = sys.argv[1].rstrip("/")
new_venv = sys.argv[2].rstrip("/")
bin_dir = Path(new_venv) / "bin"
if not bin_dir.is_dir() or old_venv == new_venv:
    sys.exit(0)

old_bytes = old_venv.encode("utf-8")
new_bytes = new_venv.encode("utf-8")
rewritten = 0

for entry in sorted(bin_dir.iterdir()):
    if entry.is_symlink() or not entry.is_file():
        continue
    try:
        raw = entry.read_bytes()
    except OSError:
        continue
    # バイナリ実行ファイル（ELF 等）は書き換えず、シバン付きスクリプト・activate 系テキストのみ対象
    if b"\x00" in raw[:4096]:
        continue
    if old_bytes not in raw:
        continue
    updated = raw.replace(old_bytes, new_bytes)
    mode = entry.stat().st_mode
    entry.write_bytes(updated)
    entry.chmod(mode)
    rewritten += 1

print(f"rewrote_venv_scripts={rewritten}")
PYEOF
}

ensure_admin_account() {
  if id "$ADMIN_USER" >/dev/null 2>&1; then
    echo "[OK] 保守管理者 $ADMIN_USER はすでに存在します。"
  else
    echo "[+] 保守管理者アカウント $ADMIN_USER を作成しています..."
    useradd -m -s /bin/bash "$ADMIN_USER"
  fi

  usermod -aG sudo "$ADMIN_USER"
  if getent group adm >/dev/null 2>&1; then
    usermod -aG adm "$ADMIN_USER"
  fi

  local pw_status
  pw_status="$(passwd -S "$ADMIN_USER" 2>/dev/null | awk '{print $2}' || true)"
  if [ "$pw_status" != "P" ]; then
    echo ""
    echo "========================================================================"
    echo "[必須] 保守管理者 ($ADMIN_USER) のパスワードを設定してください。"
    echo "       設定したパスワードはオフライン金庫等で厳重に封印管理してください。"
    echo "========================================================================"
    passwd "$ADMIN_USER"
  fi
}

ensure_service_and_kiosk_accounts() {
  if ! getent group "$SVC_USER" >/dev/null 2>&1; then
    groupadd --system "$SVC_USER"
  fi
  if ! id "$SVC_USER" >/dev/null 2>&1; then
    echo "[+] アプリ実行専用システムユーザー $SVC_USER を作成しています..."
    useradd --system --gid "$SVC_USER" --home-dir "$VAR_BASE" --no-create-home --shell /usr/sbin/nologin "$SVC_USER"
  else
    echo "[OK] アプリ実行専用ユーザー $SVC_USER はすでに存在します。"
  fi

  if ! id "$KIOSK_USER" >/dev/null 2>&1; then
    echo "[+] キオスク表示専用ユーザー $KIOSK_USER を作成しています..."
    useradd -m -s /bin/bash "$KIOSK_USER"
  else
    echo "[OK] キオスク表示専用ユーザー $KIOSK_USER はすでに存在します。"
  fi
}

resolve_source_dir() {
  if [ -n "$SOURCE_DIR" ]; then
    if [ ! -f "$SOURCE_DIR/app.py" ]; then
      echo "[ERROR] 指定された --source-dir に app.py が見つかりません: $SOURCE_DIR" >&2
      exit 1
    fi
    return 0
  fi

  if [ -f "$DEFAULT_SOURCE_DIR/app.py" ]; then
    SOURCE_DIR="$DEFAULT_SOURCE_DIR"
  elif [ -f "/home/$KIOSK_USER/ai-cleangate/app.py" ]; then
    SOURCE_DIR="/home/$KIOSK_USER/ai-cleangate"
  elif [ -f "$APP_DEST/app.py" ]; then
    SOURCE_DIR="$APP_DEST"
  else
    echo "[ERROR] 移行元アプリディレクトリを自動検出できませんでした。--source-dir で指定してください。" >&2
    exit 1
  fi
}

migrate_app_and_data() {
  resolve_source_dir
  echo "[1/4] アプリ配置ディレクトリ ($APP_DEST) およびデータ領域 ($DATA_DEST) を準備しています..."
  install -d -o root -g root -m 0755 "$APP_DEST" "$APP_DEST/config" "$APP_DEST/.streamlit"
  install -d -o root -g "$SVC_USER" -m 0750 "$VAR_BASE"
  install -d -o root -g root -m 0700 "$VAR_BASE/reports" "$VAR_BASE/backups"
  install -d -o "$SVC_USER" -g "$SVC_USER" -m 0700 "$DATA_DEST"

  local src_real dest_real
  src_real="$(readlink -f "$SOURCE_DIR")"
  dest_real="$(readlink -f "$APP_DEST")"

  if [ "$src_real" != "$dest_real" ]; then
    echo "[2/4] アプリ本体を $src_real -> $APP_DEST へコピーしています..."
    for dir_name in src scripts tests assets; do
      if [ -d "$src_real/$dir_name" ]; then
        rm -rf "$APP_DEST/$dir_name"
        cp -a "$src_real/$dir_name" "$APP_DEST/$dir_name"
      fi
    done

    for file_name in app.py pyproject.toml requirements.txt cleangate-install.sh RELEASE_INFO.txt .streamlit/config.toml; do
      if [ -f "$src_real/$file_name" ]; then
        cp -a "$src_real/$file_name" "$APP_DEST/$file_name"
      fi
    done

    # config 配下は既存優先（顧客カスタム辞書・保持ポリシー・隠しフラグを保護）
    for cfg_name in local_dictionary.json plan_policy.json .custom_dict_categories; do
      if [ -f "$src_real/config/$cfg_name" ] && [ ! -f "$APP_DEST/config/$cfg_name" ]; then
        cp -a "$src_real/config/$cfg_name" "$APP_DEST/config/$cfg_name"
      fi
    done

    # .venv 移行（未配置時のみコピーし、シバンと activate パスを /opt/ai-cleangate/.venv へ補正）
    if [ -d "$src_real/.venv" ] && [ ! -x "$APP_DEST/.venv/bin/python" ]; then
      echo "      Python 仮想環境 (.venv) をコピーしています（オフライン移行）..."
      cp -a "$src_real/.venv" "$APP_DEST/.venv"
      rewrite_venv_paths "$src_real/.venv" "$APP_DEST/.venv"
    elif [ -x "$APP_DEST/.venv/bin/python" ]; then
      echo "      既存の $APP_DEST/.venv を保持しました。"
      rewrite_venv_paths "$src_real/.venv" "$APP_DEST/.venv"
    else
      echo "[WARN] $src_real/.venv が見つかりませんでした。別途 $APP_DEST/.venv を構築してください。" >&2
    fi

    # 既存 DATA の非破壊移行（すでに移行先 DB が存在する場合は上書きしない）
    if [ -d "$src_real/DATA" ]; then
      if [ ! -f "$DATA_DEST/db/audit.db" ] && [ ! -f "$DATA_DEST/db/dictionary.db" ]; then
        local bak_stamp
        bak_stamp="$VAR_BASE/backups/pre-kiosk-migration-$(date +%Y%m%d_%H%M%S)"
        echo "      既存 DATA をバックアップ退避しつつ $DATA_DEST へ移行しています..."
        cp -a "$src_real/DATA" "$bak_stamp"
        chown -R root:root "$bak_stamp"
        chmod -R u+rwX,go-rwx "$bak_stamp"
        cp -a "$src_real/DATA/." "$DATA_DEST/"
      else
        echo "      既存の $DATA_DEST/db を検出したため DATA 上書きをスキップしました。"
      fi
    fi
  else
    echo "[2/4] 移行元と配置先が同一 ($APP_DEST) のためコピーをスキップし、権限のみ整備します。"
  fi

  echo "[3/4] 所有権・パーミッションを厳格化しています..."
  chown -R root:root "$APP_DEST"
  chmod -R a+rX,go-w "$APP_DEST"
  chmod 0755 "$APP_DEST"
  find "$APP_DEST" -type f \( -name "*.sh" -o -name "*.py" \) -path "$APP_DEST/scripts/*" -exec chmod 0755 {} +
  chmod 0755 "$APP_DEST/cleangate-install.sh" 2>/dev/null || true
  if [ -d "$APP_DEST/.venv/bin" ]; then
    chmod 0755 "$APP_DEST/.venv/bin"/* 2>/dev/null || true
  fi

  # データ領域は streamlit-svc のみ 0700 / 0600
  install -d -o "$SVC_USER" -g "$SVC_USER" -m 0700 \
    "$DATA_DEST" \
    "$DATA_DEST/01_RawData" \
    "$DATA_DEST/02_Processing" \
    "$DATA_DEST/02_Processing/mappings" \
    "$DATA_DEST/03_Anonymized" \
    "$DATA_DEST/04_CleanData" \
    "$DATA_DEST/05_Error_Files" \
    "$DATA_DEST/db"
  chown -R "${SVC_USER}:${SVC_USER}" "$DATA_DEST"
  chmod -R u+rwX,go-rwx "$DATA_DEST"

  echo "[4/4] 移行後の権限・仮想環境動作を確認しています..."
  if [ "$SKIP_VENV_CHECK" -eq 0 ] && [ -x "$APP_DEST/.venv/bin/python" ]; then
    su -s /bin/sh "$SVC_USER" -c "'$APP_DEST/.venv/bin/python' -c 'import streamlit, spacy, presidio_analyzer, cryptography; print(\"VENV_IMPORT_OK\")'"
  fi
}

cmd_init() {
  require_root
  validate_username "$ADMIN_USER"
  validate_username "$KIOSK_USER"
  validate_username "$SVC_USER"

  echo "=== AI CleanGate 3 アカウント分離・配置移行 (Stage 1) ==="
  ensure_admin_account
  ensure_service_and_kiosk_accounts
  migrate_app_and_data

  echo ""
  echo "[完了] Stage 1（3 アカウント作成・/opt/ai-cleangate 移行・DATA 分離）が完了しました。"
  echo "  保守管理者 : $ADMIN_USER (sudo / adm)"
  echo "  アプリ実行 : $SVC_USER (nologin / DATA=$DATA_DEST 0700)"
  echo "  キオスク表示: $KIOSK_USER"
  echo ""
  echo "[重要] ロックアウト防止のため、この段階では $KIOSK_USER の sudo 等はまだ剥奪していません。"
  echo "       必ず $ADMIN_USER で実ログイン＆ sudo 動作確認を行った後に以下を実行してください:"
  echo "         sudo bash $APP_DEST/scripts/kiosk/setup-kiosk-accounts.sh revoke-kiosk-privs"
}

cmd_revoke_kiosk_privs() {
  require_root
  validate_username "$ADMIN_USER"
  validate_username "$KIOSK_USER"

  echo "=== キオスク表示ユーザー ($KIOSK_USER) の特権グループ全剥奪 (Stage 2) ==="

  # ロックアウト防止の 3 重安全ゲート
  if ! id "$ADMIN_USER" >/dev/null 2>&1; then
    echo "[ERROR] 保守管理者 $ADMIN_USER が存在しません。先に init を実行してください。" >&2
    exit 1
  fi
  if ! id -nG "$ADMIN_USER" | tr ' ' '\n' | grep -qx "sudo"; then
    echo "[ERROR] 保守管理者 $ADMIN_USER が sudo グループに所属していません。安全のため中断します。" >&2
    exit 1
  fi
  local admin_pw_status
  admin_pw_status="$(passwd -S "$ADMIN_USER" 2>/dev/null | awk '{print $2}' || true)"
  if [ "$admin_pw_status" != "P" ]; then
    echo "[ERROR] 保守管理者 $ADMIN_USER のパスワードが未設定またはロック状態です ($admin_pw_status)。安全のため中断します。" >&2
    exit 1
  fi

  if [ "$ASSUME_YES" -ne 1 ]; then
    if [ ! -t 0 ]; then
      echo "[ERROR] 非対話環境で特権剥奪を実行する場合は --yes を明示指定してください。" >&2
      exit 1
    fi
    echo "対象ユーザー : $KIOSK_USER"
    echo "現在の所属   : $(id "$KIOSK_USER")"
    echo "保守管理者   : $ADMIN_USER ($(id -nG "$ADMIN_USER"))"
    read -r -p "$ADMIN_USER でログインと sudo が使えることを確認済みですか？ $KIOSK_USER の特権を剥奪します [y/N]: " ans
    if [[ ! "$ans" =~ ^[yY]$ ]]; then
      echo "中断しました。"
      exit 1
    fi
  fi

  local removed=()
  for grp in "${EXCESS_GROUPS[@]}"; do
    if id -nG "$KIOSK_USER" | tr ' ' '\n' | grep -qx "$grp"; then
      gpasswd -d "$KIOSK_USER" "$grp" >/dev/null 2>&1 || true
      removed+=("$grp")
    fi
  done

  # 残存する不要補助グループも安全に整理（主グループのみへ）
  usermod -G "" "$KIOSK_USER"

  # 旧 sudoers 時刻設定ファイルは cleangate-privd 稼働確認後に退避撤去
  if [ -f /etc/sudoers.d/cleangate-time ]; then
    if systemctl is-active cleangate-privd.service >/dev/null 2>&1; then
      install -d -o root -g root -m 0700 "$BACKUP_DIR"
      mv /etc/sudoers.d/cleangate-time "$BACKUP_DIR/sudoers-cleangate-time.$(date +%Y%m%d_%H%M%S).bak"
      echo "[OK] 旧 /etc/sudoers.d/cleangate-time をバックアップ退避・撤去しました（cleangate-privd へ移行済）。"
    else
      echo "[WARN] cleangate-privd.service が未稼働のため /etc/sudoers.d/cleangate-time は残置しました。"
    fi
  fi

  # 旧ホームディレクトリに残存する機密 DATA（audit.db / dictionary.db 等）を root 専用領域へ安全退避し、
  # キオスク表示ユーザー (cleangate) から直接閲覧できない状態を確定させる
  local kiosk_home legacy_data
  kiosk_home="$(getent passwd "$KIOSK_USER" | cut -d: -f6 2>/dev/null || true)"
  legacy_data="${kiosk_home}/ai-cleangate/DATA"
  if [ -n "$kiosk_home" ] && [ -d "$legacy_data" ] && [ -d "$DATA_DEST/db" ]; then
    install -d -o root -g root -m 0700 "$VAR_BASE/backups"
    local legacy_bak="$VAR_BASE/backups/legacy-home-DATA-$(date +%Y%m%d_%H%M%S)"
    mv "$legacy_data" "$legacy_bak"
    chown -R root:root "$legacy_bak"
    chmod -R u+rwX,go-rwx "$legacy_bak"
    echo "[OK] 旧 ${legacy_data} を root 専用領域 (${legacy_bak}, 0700) へ安全退避しました。"
  fi

  echo "[完了] $KIOSK_USER の特権グループを剥奪しました。"
  echo "  剥奪対象 : ${removed[*]:-(該当なし)}"
  echo "  現在の所属: $(id "$KIOSK_USER")"
}

cmd_status() {
  echo "=== AI CleanGate 3 アカウント・配置ステータス ==="
  for u in "$ADMIN_USER" "$KIOSK_USER" "$SVC_USER"; do
    if id "$u" >/dev/null 2>&1; then
      printf "  %-15s : %s (pw=%s)\n" "$u" "$(id "$u")" "$(passwd -S "$u" 2>/dev/null | awk '{print $2}' || echo '?')"
    else
      printf "  %-15s : (未作成)\n" "$u"
    fi
  done
  echo ""
  for p in "$APP_DEST" "$DATA_DEST" "$DATA_DEST/db"; do
    if [ -e "$p" ]; then
      stat -c "  %-28s owner=%U:%G mode=%a" "$p"
    else
      printf "  %-28s (未存在)\n" "$p"
    fi
  done
}

SUBCMD="${1:-}"
shift || true

while [ $# -gt 0 ]; do
  case "$1" in
    --source-dir) SOURCE_DIR="${2:-}"; shift 2 ;;
    --admin-user) ADMIN_USER="${2:-}"; shift 2 ;;
    --kiosk-user) KIOSK_USER="${2:-}"; shift 2 ;;
    --svc-user) SVC_USER="${2:-}"; shift 2 ;;
    --yes) ASSUME_YES=1; shift ;;
    --skip-venv-check) SKIP_VENV_CHECK=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[ERROR] 不明なオプション: $1" >&2; usage; exit 1 ;;
  esac
done

case "$SUBCMD" in
  init|migrate-eval) cmd_init ;;
  revoke-kiosk-privs) cmd_revoke_kiosk_privs ;;
  status) cmd_status ;;
  -h|--help|help|"") usage ;;
  *) echo "[ERROR] 不明なサブコマンド: $SUBCMD" >&2; usage; exit 1 ;;
esac
