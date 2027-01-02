#!/usr/bin/env bash
# AI CleanGate キオスク共通シェルライブラリ (lib-kiosk.sh)
#
# - 全キオスクスクリプト間で重複していた共通基盤（root 権限検証・オプション引数境界検証・
#   ユーザー名検証・EXIT trap 付き一時ファイル管理・安全 USB ディレクトリ検出）を SSOT 化する。
# - 他スクリプトから `source "$SCRIPT_DIR/lib-kiosk.sh"` して利用する。

if [ -n "${_CLEANGATE_LIB_KIOSK_LOADED:-}" ]; then
  return 0 2>/dev/null || exit 0
fi
_CLEANGATE_LIB_KIOSK_LOADED=1

_KIOSK_TMP_PATHS=()

_kiosk_cleanup_tmp() {
  local p
  for p in ${_KIOSK_TMP_PATHS[@]+"${_KIOSK_TMP_PATHS[@]}"}; do
    if [ -n "$p" ] && [ -e "$p" ]; then
      rm -rf "$p" 2>/dev/null || true
    fi
  done
  _KIOSK_TMP_PATHS=()
}
trap _kiosk_cleanup_tmp EXIT

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください。" >&2
    exit 1
  fi
}

require_opt_arg() {
  local opt_name="$1"
  local argc="$2"
  if [ "$argc" -lt 2 ]; then
    echo "[ERROR] オプション ${opt_name} には引数値が必要です。" >&2
    exit 1
  fi
}

validate_username() {
  local user_val="$1"
  local label="${2:-ユーザー名}"
  local disallow_root="${3:-}"
  if ! [[ "$user_val" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]]; then
    echo "[ERROR] ${label}の形式が不正です: ${user_val}" >&2
    exit 1
  fi
  if [ "$disallow_root" = "--no-root" ] && [ "$user_val" = "root" ]; then
    echo "[ERROR] 安全のため root は${label}に指定できません。" >&2
    exit 1
  fi
}

# 親シェルの一時資産リストへ自動登録する安全な mktemp（サブシェル回避のため変数名を受け取る）
kiosk_mktemp() {
  local _kiosk_var_name="$1"
  local _kiosk_created
  _kiosk_created="$(mktemp)"
  chmod 0600 "$_kiosk_created"
  _KIOSK_TMP_PATHS+=("$_kiosk_created")
  printf -v "$_kiosk_var_name" '%s' "$_kiosk_created"
}

kiosk_mktemp_dir() {
  local _kiosk_var_name="$1"
  local _kiosk_created
  _kiosk_created="$(mktemp -d)"
  chmod 0700 "$_kiosk_created"
  _KIOSK_TMP_PATHS+=("$_kiosk_created")
  printf -v "$_kiosk_var_name" '%s' "$_kiosk_created"
}

# 接続中の書き込み可能データ交換 USB（CG_BOOTKEY 除外・mountpoint 検証済み）を検出する
detect_safe_usb_dir() {
  local explicit_dir="${1:-}"
  if [ -n "$explicit_dir" ]; then
    if [ -d "$explicit_dir" ] && [ -w "$explicit_dir" ] && [ "$(basename -- "$explicit_dir")" != "CG_BOOTKEY" ]; then
      printf '%s' "$explicit_dir"
      return 0
    fi
    return 1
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

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
  case "${1:-}" in
    -h|--help)
      echo "AI CleanGate キオスク共通シェルライブラリ (lib-kiosk.sh): source して利用してください。"
      exit 0
      ;;
    *)
      echo "[ERROR] lib-kiosk.sh は他スクリプトから source して利用してください。" >&2
      exit 1
      ;;
  esac
fi
