#!/usr/bin/env bash
# AI CleanGate キオスク化 (M5): 評価機・移行端末の不要パッケージ（Firefox）＆旧ファイル一括掃除スクリプト
#
# 削除対象（すべてオフライン実行可能・多重安全ガード付き）:
#   1. Firefox 一式（Snap 版 + APT トランジショナル版 + /etc/firefox/policies + ユーザープロファイル）
#      ※google-chrome-stable 導入確認後のみ実行。apt-get --autoremove は誤削除防止のため不使用。
#   2. 旧ホーム配置アプリ (/home/cleangate/ai-cleangate, ai-cleangate-repo)
#      ※/opt/ai-cleangate + /var/lib/cleangate/DATA/db + cleangate-app.service active 確認後のみ実行。
#      ※旧 DATA が残存していれば /var/lib/cleangate/backups/ (root:root 0700) へ退避してから撤去。
#   3. 事前準備キャッシュ (/home/cleangate/kiosk-prep-cache, kiosk-prep-reports)
#   4. 旧デスクトップショートカット・ランチャー・旧 dconf (10-cleangate-kiosk)・旧 sudoers (cleangate-time)
#
# 厳格保護対象（一切削除しない）:
#   /opt/ai-cleangate, /var/lib/cleangate/DATA, /var/lib/cleangate/backups, /etc/cleangate,
#   reload-touchpad.service, ollama.service, Ubuntu 基盤 Snap (snapd / core24 等)
#
# Usage:
#   sudo bash scripts/kiosk/cleanup-legacy-eval.sh dry-run [--kiosk-user cleangate]
#   sudo bash scripts/kiosk/cleanup-legacy-eval.sh run [--kiosk-user cleangate] [--keep-firefox] [--keep-legacy-home] [--yes]
#   sudo bash scripts/kiosk/cleanup-legacy-eval.sh status [--kiosk-user cleangate]

set -euo pipefail

SCRIPT_REAL="$(readlink -f "$0" 2>/dev/null || printf '%s' "$0")"
APP_DEST="/opt/ai-cleangate"
DATA_DEST="/var/lib/cleangate/DATA"
VAR_BACKUPS="/var/lib/cleangate/backups"
ETC_BACKUPS="/etc/cleangate/backups"

KIOSK_USER="cleangate"
KEEP_FIREFOX=0
KEEP_LEGACY_HOME=0
ASSUME_YES=0
DRY_RUN=0

usage() {
  cat <<'EOF'
AI CleanGate 評価機・移行端末 不要パッケージ＆旧ファイル掃除スクリプト (cleanup-legacy-eval.sh)

使い方:
  sudo bash scripts/kiosk/cleanup-legacy-eval.sh dry-run [--kiosk-user cleangate]
      削除・退避対象の一覧のみ表示し、実際の削除は行わない。

  sudo bash scripts/kiosk/cleanup-legacy-eval.sh run [オプション]
      多重安全ガードを確認のうえ、Firefox 一式および旧デスクトップ構成の不要ファイルを掃除する。

  sudo bash scripts/kiosk/cleanup-legacy-eval.sh status [--kiosk-user cleangate]
      Firefox・旧ホーム配置・事前準備キャッシュ等の残存状態を表示する。

オプション:
  --kiosk-user <name>   対象キオスクユーザー名（既定: cleangate）
  --keep-firefox        Firefox のアンインストールをスキップする
  --keep-legacy-home    /home/<user>/ai-cleangate の撤去をスキップする
  --yes                 確認プロンプトを自動承認する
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
    echo "[ERROR] 安全のため root は --kiosk-user に指定できません。" >&2
    exit 1
  fi
}

resolve_kiosk_home() {
  local home_dir
  home_dir="$(getent passwd "$KIOSK_USER" | cut -d: -f6 2>/dev/null || true)"
  if [ -z "$home_dir" ] || [ "$home_dir" = "/" ] || [ "$home_dir" = "/root" ] || [ ! -d "$home_dir" ]; then
    echo ""
    return 0
  fi
  printf '%s' "$home_dir"
}

do_rm_path() {
  local target="$1"
  local label="$2"
  if [ ! -e "$target" ] && [ ! -L "$target" ]; then
    return 0
  fi
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "  [DRY-RUN] 削除予定 ($label): $target"
  else
    rm -rf "$target"
    echo "  [OK] 削除しました ($label): $target"
  fi
}

cleanup_firefox() {
  if [ "$KEEP_FIREFOX" -eq 1 ]; then
    echo "[1/4] Firefox 削除（--keep-firefox 指定によりスキップ）"
    return 0
  fi

  echo "[1/4] 不要ブラウザ (Firefox) のアンインストール ＆ 設定掃除..."
  if ! command -v google-chrome-stable >/dev/null 2>&1; then
    echo "  [WARN] google-chrome-stable が未導入のため、安全のため Firefox 削除をスキップしました。" >&2
    return 0
  fi

  # 1-a. 先に APT トランジショナルパッケージ firefox を削除（※--autoremove は誤削除防止のため不使用）
  if dpkg-query -W -f='${Status}\n' firefox 2>/dev/null | grep -q "install ok installed"; then
    if [ "$DRY_RUN" -eq 1 ]; then
      echo "  [DRY-RUN] 実行予定: apt-get remove --purge -y firefox"
    else
      if DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=120 remove --purge -y firefox; then
        echo "  [OK] APT パッケージ firefox をアンインストールしました。"
      else
        echo "  [WARN] APT パッケージ firefox のアンインストールに失敗しました（後続の掃除・設定は継続します）。" >&2
      fi
    fi
  else
    echo "  [SKIP] APT パッケージ firefox は導入されていません。"
  fi

  # 1-b. Snap 版 firefox の削除（Ubuntu の host-hunspell read-only バインドマウントを事前解除して失敗防止）
  if command -v snap >/dev/null 2>&1 && snap list firefox >/dev/null 2>&1; then
    if [ "$DRY_RUN" -eq 1 ]; then
      echo "  [DRY-RUN] 実行予定: host-hunspell 解除 -> snap disable firefox -> snap remove --purge firefox"
    else
      pkill -x firefox 2>/dev/null || pkill -f '/snap/firefox/' 2>/dev/null || true
      systemctl stop 'var-snap-firefox-common-host\x2dhunspell.mount' 2>/dev/null || true
      systemctl disable 'var-snap-firefox-common-host\x2dhunspell.mount' 2>/dev/null || true
      if mountpoint -q /var/snap/firefox/common/host-hunspell 2>/dev/null; then
        umount -l /var/snap/firefox/common/host-hunspell 2>/dev/null || true
      fi
      snap disable firefox 2>/dev/null || true
      if snap remove --purge firefox; then
        echo "  [OK] Snap 版 firefox をアンインストールしました。"
      else
        echo "  [WARN] Snap 版 firefox のアンインストールに失敗しました（後続の掃除・設定は継続します）。" >&2
      fi
    fi
  else
    echo "  [SKIP] Snap 版 firefox は導入されていません。"
  fi

  # 1-c. Firefox ポリシー・プロファイル残骸の掃除
  do_rm_path "/etc/firefox/policies/policies.json" "旧 Firefox ポリシー"
  if [ "$DRY_RUN" -eq 0 ]; then
    rmdir /etc/firefox/policies 2>/dev/null || true
    rmdir /etc/firefox 2>/dev/null || true
  fi

  local kiosk_home
  kiosk_home="$(resolve_kiosk_home)"
  if [ -n "$kiosk_home" ]; then
    do_rm_path "$kiosk_home/snap/firefox" "Firefox Snap ユーザーデータ"
    do_rm_path "$kiosk_home/.mozilla" "Firefox プロファイル"
  fi
}

cleanup_legacy_app_home() {
  local kiosk_home
  kiosk_home="$(resolve_kiosk_home)"
  if [ -z "$kiosk_home" ]; then
    return 0
  fi

  echo "[2/4] 旧ホーム配置アプリ・事前準備キャッシュの掃除..."
  local legacy_app="$kiosk_home/ai-cleangate"

  if [ "$KEEP_LEGACY_HOME" -eq 1 ]; then
    echo "  [SKIP] --keep-legacy-home 指定により $legacy_app を保持します。"
  elif [ -d "$legacy_app" ]; then
    local can_remove=1
    if [ ! -f "$APP_DEST/app.py" ] || [ ! -x "$APP_DEST/.venv/bin/python" ]; then
      echo "  [WARN] $APP_DEST が不完全なため $legacy_app の削除をスキップします。" >&2
      can_remove=0
    fi
    if [ ! -d "$DATA_DEST/db" ]; then
      echo "  [WARN] $DATA_DEST/db が未存在のため $legacy_app の削除をスキップします。" >&2
      can_remove=0
    fi
    if ! systemctl is-active cleangate-app.service >/dev/null 2>&1; then
      echo "  [WARN] cleangate-app.service が未稼働のため $legacy_app の削除をスキップします。" >&2
      can_remove=0
    fi
    case "$SCRIPT_REAL" in
      "${legacy_app}"/*)
        echo "  [WARN] 削除対象内のスクリプトから実行されているため $legacy_app の削除をスキップします（/opt/ai-cleangate 側から実行してください）。" >&2
        can_remove=0
        ;;
    esac

    if [ "$can_remove" -eq 1 ]; then
      # 旧 DATA がまだ残っている場合は root 専用領域へ安全退避してから撤去
      if [ -d "$legacy_app/DATA" ]; then
        local bak_dir="$VAR_BACKUPS/legacy-home-DATA-$(date +%Y%m%d_%H%M%S)"
        if [ "$DRY_RUN" -eq 1 ]; then
          echo "  [DRY-RUN] 退避予定 (旧 DATA): $legacy_app/DATA -> $bak_dir (root:root 0700)"
        else
          install -d -o root -g root -m 0700 "$VAR_BACKUPS"
          mv "$legacy_app/DATA" "$bak_dir"
          chown -R root:root "$bak_dir"
          chmod -R u+rwX,go-rwx "$bak_dir"
          echo "  [OK] 旧 DATA を root 専用領域へ退避しました: $bak_dir"
        fi
      fi
      do_rm_path "$legacy_app" "旧ホーム配置アプリ"
    fi
  else
    echo "  [SKIP] $legacy_app はすでに存在しません。"
  fi

  do_rm_path "$kiosk_home/ai-cleangate-repo" "旧 git bundle リポジトリ"
  do_rm_path "$kiosk_home/kiosk-prep-cache" "事前準備パッケージキャッシュ (Chrome .deb 等)"
  do_rm_path "$kiosk_home/kiosk-prep-reports" "事前準備ローカルレポート控え"
}

cleanup_legacy_desktop_and_configs() {
  local kiosk_home
  kiosk_home="$(resolve_kiosk_home)"

  echo "[3/4] 旧デスクトップショートカット・旧ランチャー・旧 dconf の掃除..."
  if [ -n "$kiosk_home" ]; then
    do_rm_path "$kiosk_home/.local/bin/launch-cleangate-ui.sh" "旧 UI ランチャー"
    do_rm_path "$kiosk_home/.local/bin/cleangate-power-menu.sh" "旧電源メニュー"
    do_rm_path "$kiosk_home/.local/share/applications/cleangate-ui.desktop" "旧 UI ショートカット"
    do_rm_path "$kiosk_home/.local/share/applications/cleangate-shutdown.desktop" "旧電源ショートカット"
    do_rm_path "$kiosk_home/.config/autostart/cleangate-ui-autostart.desktop" "旧自動起動定義"
  fi

  # 旧 10-cleangate-kiosk は 20-cleangate-kiosk-lockdown に完全包含されるため掃除
  if [ -f /etc/dconf/db/local.d/10-cleangate-kiosk ] && [ -f /etc/dconf/db/local.d/20-cleangate-kiosk-lockdown ]; then
    do_rm_path "/etc/dconf/db/local.d/10-cleangate-kiosk" "旧 dconf ロック抑止設定"
    if [ "$DRY_RUN" -eq 0 ] && command -v dconf >/dev/null 2>&1; then
      dconf update
    fi
  fi

  echo "[4/4] 旧 sudoers 時刻設定の整理..."
  if [ -f /etc/sudoers.d/cleangate-time ]; then
    if systemctl is-active cleangate-privd.service >/dev/null 2>&1; then
      if [ "$DRY_RUN" -eq 1 ]; then
        echo "  [DRY-RUN] 退避撤去予定: /etc/sudoers.d/cleangate-time -> $ETC_BACKUPS/"
      else
        install -d -o root -g root -m 0700 "$ETC_BACKUPS"
        mv /etc/sudoers.d/cleangate-time "$ETC_BACKUPS/sudoers-cleangate-time.$(date +%Y%m%d_%H%M%S).bak"
        echo "  [OK] 旧 /etc/sudoers.d/cleangate-time を退避撤去しました（cleangate-privd 稼働済）。"
      fi
    else
      echo "  [WARN] cleangate-privd.service 未稼働のため /etc/sudoers.d/cleangate-time を保持しました。"
    fi
  else
    echo "  [SKIP] /etc/sudoers.d/cleangate-time はすでに撤去済みです。"
  fi
}

cmd_run() {
  require_root
  validate_username "$KIOSK_USER"
  if [ "$DRY_RUN" -eq 0 ] && [ "$ASSUME_YES" -ne 1 ]; then
    if [ ! -t 0 ]; then
      echo "[ERROR] 非対話環境で削除処理を実行する場合は --yes を明示指定してください（確認のみは dry-run サブコマンド）。" >&2
      exit 1
    fi
    echo "=== AI CleanGate 不要パッケージ（Firefox）＆旧ファイル掃除 ==="
    echo "保護対象 (/opt/ai-cleangate, /var/lib/cleangate/DATA, /etc/cleangate, ollama, reload-touchpad) は一切削除しません。"
    read -r -p "Firefox のアンインストールおよび旧ホーム配置・キャッシュの掃除を実行しますか？ [y/N]: " ans
    if [[ ! "$ans" =~ ^[yY]$ ]]; then
      echo "中断しました。"
      exit 0
    fi
  fi

  cleanup_firefox
  cleanup_legacy_app_home
  cleanup_legacy_desktop_and_configs

  echo ""
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "[DRY-RUN 完了] 実際の削除は行っていません。"
  else
    echo "[完了] 不要パッケージ・旧ファイルの掃除が完了しました。"
  fi
}

cmd_status() {
  validate_username "$KIOSK_USER"
  local kiosk_home
  kiosk_home="$(resolve_kiosk_home)"
  echo "=== AI CleanGate 不要ファイル・Firefox 残存ステータス ==="
  printf "  Firefox (snap)         : %s\n" "$( (command -v snap >/dev/null 2>&1 && snap list firefox >/dev/null 2>&1) && echo "残存" || echo "なし" )"
  printf "  Firefox (apt)          : %s\n" "$( (dpkg-query -W -f='${Status}\n' firefox 2>/dev/null | grep -q 'install ok installed') && echo "残存" || echo "なし" )"
  printf "  /etc/firefox/policies  : %s\n" "$([ -e /etc/firefox/policies/policies.json ] && echo "残存" || echo "なし")"
  printf "  旧 dconf 10-kiosk      : %s\n" "$([ -f /etc/dconf/db/local.d/10-cleangate-kiosk ] && echo "残存" || echo "なし")"
  printf "  旧 sudoers time        : %s\n" "$([ -f /etc/sudoers.d/cleangate-time ] && echo "残存" || echo "なし")"
  if [ -n "$kiosk_home" ]; then
    for rel in "ai-cleangate" "ai-cleangate-repo" "kiosk-prep-cache" "kiosk-prep-reports" "snap/firefox" ".mozilla" ".local/bin/launch-cleangate-ui.sh"; do
      printf "  %-22s : %s\n" "~/$rel" "$([ -e "$kiosk_home/$rel" ] && echo "残存" || echo "なし")"
    done
  fi
}

SUBCMD="${1:-}"
shift || true

while [ $# -gt 0 ]; do
  case "$1" in
    --kiosk-user) KIOSK_USER="${2:-}"; shift 2 ;;
    --keep-firefox) KEEP_FIREFOX=1; shift ;;
    --keep-legacy-home) KEEP_LEGACY_HOME=1; shift ;;
    --yes) ASSUME_YES=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[ERROR] 不明なオプション: $1" >&2; usage; exit 1 ;;
  esac
done

case "$SUBCMD" in
  dry-run) DRY_RUN=1; cmd_run ;;
  run) DRY_RUN=0; cmd_run ;;
  status) cmd_status ;;
  -h|--help|help|"") usage ;;
  *) echo "[ERROR] 不明なサブコマンド: $SUBCMD" >&2; usage; exit 1 ;;
esac
