#!/usr/bin/env bash
# AI CleanGate: 電源オフ / 再起動 選択メニュー

set -u

if command -v zenity >/dev/null 2>&1; then
  CHOICE=$(zenity --list \
    --title="AI CleanGate 電源メニュー" \
    --text="実行する操作を選択してください：\n※電源オフ後は、起動鍵 USB を抜いて金庫へ保管してください。" \
    --radiolist \
    --column="選択" --column="操作" \
    TRUE "電源オフ（シャットダウン）" \
    FALSE "再起動" \
    --width=400 --height=250 2>/dev/null || true)

  case "$CHOICE" in
    "電源オフ（シャットダウン）")
      systemctl poweroff
      ;;
    "再起動")
      systemctl reboot
      ;;
    *)
      exit 0
      ;;
  esac
else
  gnome-session-quit --power-off
fi
