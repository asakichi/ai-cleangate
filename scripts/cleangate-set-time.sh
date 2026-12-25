#!/usr/bin/env bash
# AI CleanGate: オフライン時刻校正 最小権限ヘルパー
# 配置先: /usr/local/sbin/cleangate-set-time (root:root 0755)
# 許可範囲: /etc/sudoers.d/cleangate-time にて対象業務ユーザーのみ NOPASSWD 限定許可
# Usage: sudo -n /usr/local/sbin/cleangate-set-time "YYYY-MM-DD HH:MM:SS"

set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "[ERROR] root 権限が必要です。" >&2
  exit 1
fi

if [ "$#" -ne 1 ]; then
  echo "[ERROR] 引数は日時 1 個（YYYY-MM-DD HH:MM:SS）のみ指定してください。" >&2
  exit 2
fi

TARGET_TIME="$1"
DATETIME_REGEX='^20[2-9][0-9]-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01]) ([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]$'

if ! [[ "$TARGET_TIME" =~ $DATETIME_REGEX ]]; then
  echo "[ERROR] 日時形式が不正です（YYYY-MM-DD HH:MM:SS / 2020〜2099 年を指定してください）。" >&2
  exit 2
fi

# 暦上の実在チェック（例: 2026-02-30 のような存在しない日付を拒否）
if ! PARSED_TIME="$(LC_ALL=C date -d "$TARGET_TIME" '+%Y-%m-%d %H:%M:%S' 2>/dev/null)"; then
  echo "[ERROR] 指定された日時を解釈できませんでした。" >&2
  exit 2
fi

if [ "$PARSED_TIME" != "$TARGET_TIME" ]; then
  echo "[ERROR] 存在しない暦日時が指定されました: $TARGET_TIME" >&2
  exit 2
fi

BEFORE_TIME="$(date '+%Y-%m-%d %H:%M:%S %z')"

# 万一 NTP 自動同期が有効な環境でも時刻設定エラーにならないよう無効化を試行
if command -v timedatectl >/dev/null 2>&1; then
  timedatectl set-ntp false 2>/dev/null || true
  timedatectl set-time "$TARGET_TIME"
else
  date -s "$TARGET_TIME" >/dev/null
fi

# OS 時刻をハードウェアクロック (RTC) へ反映
if command -v hwclock >/dev/null 2>&1; then
  hwclock --systohc 2>/dev/null || true
fi

AFTER_TIME="$(date '+%Y-%m-%d %H:%M:%S %z')"
logger -t cleangate-set-time "Clock adjusted: before='${BEFORE_TIME}' after='${AFTER_TIME}' target='${TARGET_TIME}' caller='${SUDO_USER:-root}'" 2>/dev/null || true
echo "OK: ${BEFORE_TIME} -> ${AFTER_TIME}"
