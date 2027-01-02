#!/usr/bin/env bash
# AI CleanGate: キオスク端末化 事前パッケージ導入・実機環境調査・USB レポート出力スクリプト（評価機用）
# - 評価機（Ubuntu Desktop 26.04.1 LTS / 通信遮断中）での事前準備手順をすべてスクリプト化
# - すべての実行結果・コマンド出力を Markdown レポートおよび生ログへ自動保存し、接続中 USB の
#   KIOSK_PREP_REPORT/ へ自動コピー（開発機へそのまま持ち帰り可能）
# - USBGuard は誤ロックアウト防止のため policy-rc.d による postinst 自動起動抑止＋停止＋
#   カーネル USB authorized_default/authorized 復元を徹底
#
# Usage:
#   sudo bash ~/ai-cleangate/scripts/kiosk-prep-eval.sh prepare-online [--usb-dir <path>] [--no-usb]
#   sudo bash ~/ai-cleangate/scripts/kiosk-prep-eval.sh install        [--usb-dir <path>] [--no-usb] [--no-save-chrome-deb] [--chrome-deb <path>]
#   sudo bash ~/ai-cleangate/scripts/kiosk-prep-eval.sh lockdown       [--usb-dir <path>] [--no-usb]
#   sudo bash ~/ai-cleangate/scripts/kiosk-prep-eval.sh auto           [--usb-dir <path>] [--no-usb] [--no-save-chrome-deb] [--chrome-deb <path>]
#   sudo bash ~/ai-cleangate/scripts/kiosk-prep-eval.sh collect        [--usb-dir <path>] [--no-usb]

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
BOOTKEY_LABEL="CG_BOOTKEY"
CHROME_DEB_URL="https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb"
CHROME_DEB_FILENAME="google-chrome-stable_current_amd64.deb"
USB_REPORT_DIRNAME="KIOSK_PREP_REPORT"
APT_LOCK_OPT="-o DPkg::Lock::Timeout=120"
CREATED_POLICY_RC_D=0

# 候補 APT パッケージ（リポジトリに有効な Candidate があるもののみ自動抽出して導入）
CANDIDATE_APT_PACKAGES=(
  "gnome-kiosk"
  "gnome-kiosk-script-session"
  "usbguard"
  "nftables"
  "auditd"
  "lynis"
  "udisks2"
)

cleanup_temp_policy_rc_d() {
  if [ "$CREATED_POLICY_RC_D" -eq 1 ] && [ -f /usr/sbin/policy-rc.d ]; then
    if grep -q "AI_CLEANGATE_KIOSK_PREP_POLICY_RC_D" /usr/sbin/policy-rc.d 2>/dev/null; then
      rm -f /usr/sbin/policy-rc.d || true
    fi
    CREATED_POLICY_RC_D=0
  fi
}

trap cleanup_temp_policy_rc_d EXIT

usage() {
  cat << 'EOF'
AI CleanGate キオスク化 評価機事前準備・環境収集スクリプト (kiosk-prep-eval.sh)

使い方:
  sudo bash scripts/kiosk-prep-eval.sh <サブコマンド> [オプション]

サブコマンド:
  prepare-online  通信遮断を一時解除 (cleangate-airgap off) し、結果をレポート＋USB へ保存
                  ※Wi-Fi 等が認識されない場合は案内どおり再起動し、ネット接続後に install / auto を実行
  install         オンライン状態で必要パッケージ (gnome-kiosk / usbguard / nftables / auditd / lynis 等)
                  と Google Chrome Stable (.deb) を導入し、USBGuard を安全停止した上で環境調査を実行・USB 保存
  lockdown        通信遮断へ復帰 (cleangate-airgap on) し、最終環境調査を実行・USB 保存
  auto            すでにネット接続済みの状態で install -> lockdown を一括実行し、結果を USB へ保存
  collect         完全オフラインのまま現在の実機環境情報（全 12 項目）を収集し、レポート＋USB へ保存

オプション:
  --usb-dir <PATH>      出力先の USB マウント先または任意フォルダを明示指定
  --no-usb              USB への自動コピーをスキップ（ローカル保存のみ）
  --chrome-deb <PATH>   ダウンロード済み Google Chrome .deb を指定（オンライン取得を省略可）
  --no-save-chrome-deb  USB への Chrome .deb 控え保存を省略
  -h, --help            このヘルプを表示

評価機での推奨手順（通信遮断中からの標準フロー）:
  [手順 1] 一時オンライン化:
           sudo bash ~/ai-cleangate/scripts/kiosk-prep-eval.sh prepare-online
           （Wi-Fi 等が認識されない場合は sudo reboot → ネットワークへ接続）
  [手順 2] パッケージ一括導入 ＆ 再遮断（データ交換 USB を挿した状態で実行）:
           sudo bash ~/ai-cleangate/scripts/kiosk-prep-eval.sh auto
           → sudo reboot
  [手順 3] 再起動後の完全オフライン状態レポートを USB へ保存:
           sudo bash ~/ai-cleangate/scripts/kiosk-prep-eval.sh collect
           → USB 内の KIOSK_PREP_REPORT/ を開発機へ持ち帰り共有
EOF
}

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください。" >&2
    exit 1
  fi
}

resolve_real_user() {
  if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
    echo "$SUDO_USER"
  else
    echo "${USER:-$(id -un)}"
  fi
}

resolve_user_home() {
  local u="$1"
  local h=""
  h="$(getent passwd "$u" 2>/dev/null | cut -d: -f6 || true)"
  if [ -n "$h" ] && [ -d "$h" ]; then
    echo "$h"
  else
    echo "$HOME"
  fi
}

resolve_airgap_cmd() {
  local app_dir="$1"
  if [ -x /usr/local/sbin/cleangate-airgap ]; then
    echo "/usr/local/sbin/cleangate-airgap"
  elif [ -f "$app_dir/scripts/cleangate-airgap.sh" ]; then
    echo "$app_dir/scripts/cleangate-airgap.sh"
  elif [ -f "$SCRIPT_DIR/cleangate-airgap.sh" ]; then
    echo "$SCRIPT_DIR/cleangate-airgap.sh"
  else
    echo ""
  fi
}

resolve_bootkey_script() {
  local app_dir="$1"
  if [ -f "$app_dir/scripts/cleangate-bootkey.sh" ]; then
    echo "$app_dir/scripts/cleangate-bootkey.sh"
  elif [ -f "$SCRIPT_DIR/cleangate-bootkey.sh" ]; then
    echo "$SCRIPT_DIR/cleangate-bootkey.sh"
  else
    echo ""
  fi
}

# usbguard パッケージの postinst 自動起動を抑止する一時 policy-rc.d を配置（未存在時のみ）
install_temp_usbguard_policy_rc_d() {
  if [ ! -e /usr/sbin/policy-rc.d ]; then
    cat > /usr/sbin/policy-rc.d << 'EOF'
#!/bin/sh
# AI_CLEANGATE_KIOSK_PREP_POLICY_RC_D
case "${1:-}" in
  usbguard|usbguard.service|usbguard-dbus|usbguard-dbus.service)
    exit 101
    ;;
esac
exit 0
EOF
    chmod 0755 /usr/sbin/policy-rc.d
    CREATED_POLICY_RC_D=1
  else
    echo "[WARN] 既存の /usr/sbin/policy-rc.d が存在するため上書きをスキップします（usbguard 自動起動抑止は既存ポリシーに従います）。" >&2
  fi
}

# USBGuard を停止・無効化し、カーネル USB ホストコントローラの認可状態を安全側へ復元する
disable_usbguard_and_restore_usb_auth_cmd() {
  cat << 'EOF'
systemctl disable --now usbguard.service 2>/dev/null || true
systemctl disable --now usbguard-dbus.service 2>/dev/null || true
for p in /sys/bus/usb/devices/usb*/authorized_default; do
  [ -w "$p" ] && echo 1 > "$p" 2>/dev/null || true
done
for p in /sys/bus/usb/devices/*/authorized; do
  [ -w "$p" ] && echo 1 > "$p" 2>/dev/null || true
done
printf "usbguard.service: enabled=%s active=%s\n" \
  "$(systemctl is-enabled usbguard.service 2>/dev/null || true)" \
  "$(systemctl is-active usbguard.service 2>/dev/null || true)"
for p in /sys/bus/usb/devices/usb*/authorized_default; do
  [ -r "$p" ] && printf "%s=%s\n" "$p" "$(cat "$p" 2>/dev/null || true)"
done
EOF
}

# 接続中の書き込み可能データ交換 USB（起動鍵 CG_BOOTKEY を除外）を一覧抽出
detect_writable_usb_mounts() {
  local real_user="$1"
  local lsblk_json=""
  if command -v lsblk >/dev/null 2>&1; then
    lsblk_json="$(lsblk -J -o NAME,PATH,TYPE,TRAN,RM,LABEL,FSTYPE,MOUNTPOINTS 2>/dev/null || true)"
  fi
  python3 - "$real_user" "$BOOTKEY_LABEL" "$lsblk_json" << 'PYEOF'
import json
import os
import sys

real_user, bootkey_label, lsblk_raw = sys.argv[1:4]

ignored_mps = set()
usb_mps_from_lsblk = []

if lsblk_raw.strip():
    try:
        data = json.loads(lsblk_raw)
    except Exception:
        data = {}

    def walk(nodes, inherited_usb=False):
        for n in nodes:
            tran = str(n.get("tran") or "").lower()
            is_usb = inherited_usb or (tran == "usb")
            label = str(n.get("label") or "")
            mps = n.get("mountpoints") or []
            if isinstance(mps, str):
                mps = [mps]
            for mp in mps:
                if not mp or not isinstance(mp, str):
                    continue
                if label == bootkey_label:
                    ignored_mps.add(os.path.realpath(mp))
                elif is_usb and mp not in ("/", "/boot", "/boot/efi", "/home", "/var", "[SWAP]"):
                    usb_mps_from_lsblk.append(mp)
            walk(n.get("children") or [], is_usb)

    walk(data.get("blockdevices") or [])

candidates = []
seen = set()

def consider(path):
    if not path or not os.path.isdir(path):
        return
    base_name = os.path.basename(path.rstrip("/\\"))
    if base_name == bootkey_label or base_name.startswith("."):
        return
    real = os.path.realpath(path)
    if real in ignored_mps or real in seen:
        return
    if os.access(path, os.W_OK):
        seen.add(real)
        candidates.append(path)

for mp in usb_mps_from_lsblk:
    consider(mp)

for base_dir in (f"/run/media/{real_user}", f"/media/{real_user}"):
    if os.path.isdir(base_dir):
        try:
            for name in sorted(os.listdir(base_dir)):
                consider(os.path.join(base_dir, name))
        except OSError:
            pass

for c in candidates:
    print(c)
PYEOF
}

# /sys/bus/usb/devices を走査して USBGuard 設計に必要なベンダー・シリアル・インターフェース情報を補完取得
inspect_sysfs_usb_devices() {
  local sysfs_root="${1:-/sys/bus/usb/devices}"
  python3 - "$sysfs_root" << 'PYEOF'
import os
import sys

root = sys.argv[1]
if not os.path.isdir(root):
    print(f"(sysfs USB ディレクトリ未検出: {root})")
    sys.exit(0)

def read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read().strip()
    except OSError:
        return ""

rows = []
top_entries = sorted(os.listdir(root))
for entry in top_entries:
    dev_dir = os.path.join(root, entry)
    if not os.path.isdir(dev_dir):
        continue
    vid = read_text(os.path.join(dev_dir, "idVendor"))
    pid = read_text(os.path.join(dev_dir, "idProduct"))
    if not vid or not pid:
        continue
    mfg = read_text(os.path.join(dev_dir, "manufacturer"))
    prod = read_text(os.path.join(dev_dir, "product"))
    serial = read_text(os.path.join(dev_dir, "serial"))
    dev_cls = read_text(os.path.join(dev_dir, "bDeviceClass"))

    # 配下インターフェース（dev_dir 直下サブディレクトリ ＆ root 直下 entry:* 双方から収集）
    ifaces = []
    iface_dirs = []
    try:
        for child in sorted(os.listdir(dev_dir)):
            child_path = os.path.join(dev_dir, child)
            if os.path.isdir(child_path) and os.path.isfile(os.path.join(child_path, "bInterfaceClass")):
                iface_dirs.append(child_path)
    except OSError:
        pass

    prefix = entry + ":"
    for sub in top_entries:
        if sub.startswith(prefix):
            sub_dir = os.path.join(root, sub)
            if os.path.isdir(sub_dir) and os.path.isfile(os.path.join(sub_dir, "bInterfaceClass")):
                iface_dirs.append(sub_dir)

    for idir in iface_dirs:
        c = read_text(os.path.join(idir, "bInterfaceClass"))
        sc = read_text(os.path.join(idir, "bInterfaceSubClass"))
        pr = read_text(os.path.join(idir, "bInterfaceProtocol"))
        if c:
            ifaces.append(f"{c}:{sc or '00'}:{pr or '00'}")

    serial_flag = "OK"
    if not serial:
        serial_flag = "EMPTY"
    elif set(serial) <= {"0", "f", "F", "1"} or len(serial) < 4:
        serial_flag = "WEAK_OR_FIXED"

    rows.append(
        f"{entry}\t{vid}:{pid}\tclass={dev_cls or '-'}\t"
        f"ifaces={','.join(sorted(set(ifaces))) or '-'}\t"
        f"serial={serial or '(none)'} [{serial_flag}]\t"
        f"mfg={mfg or '-'}\tprod={prod or '-'}"
    )

if not rows:
    print("(USB デバイス情報なし)")
else:
    print("BUS_DEV\tVID:PID\tDEV_CLASS\tINTERFACES\tSERIAL\tMANUFACTURER\tPRODUCT")
    for r in rows:
        print(r)
PYEOF
}

# apt-cache policy 出力から有効な Candidate を持つパッケージと不在パッケージを分離
filter_available_apt_packages() {
  local available_lines="$1"
  shift
  python3 - "$available_lines" "$@" << 'PYEOF'
import sys

avail_set = {line.strip() for line in sys.argv[1].splitlines() if line.strip()}
candidates = sys.argv[2:]
found = [p for p in candidates if p in avail_set]
missing = [p for p in candidates if p not in avail_set]
print("FOUND:" + " ".join(found))
print("MISSING:" + " ".join(missing))
PYEOF
}

# 候補パッケージが apt リポジトリ上に有効な Candidate を持つか判定する
apt_has_install_candidate() {
  local pkg="$1"
  local cand=""
  cand="$(LC_ALL=C apt-cache policy "$pkg" 2>/dev/null | awk '/^[[:space:]]*Candidate:/ {print $2; exit}' || true)"
  [ -n "$cand" ] && [ "$cand" != "(none)" ]
}

# レポートへ Markdown セクションとコマンド実行結果を追記
append_report() {
  local report_file="$1"
  shift
  printf '%s\n' "$@" >> "$report_file"
}

# コマンドを実行して出力と終了コードをレポート記録し、コマンド本来の終了コードを返す
run_and_record() {
  local report_file="$1"
  local title="$2"
  local cmd_str="$3"
  local out_file rc=0
  out_file="$(mktemp)"

  set +e
  bash -c "$cmd_str" >"$out_file" 2>&1
  rc=$?
  set -e

  {
    printf '### %s\n\n' "$title"
    printf -- '- Command: `%s`\n' "$cmd_str"
    printf -- '- Exit Code: `%d`\n\n' "$rc"
    printf '```text\n'
    if [ -s "$out_file" ]; then
      cat "$out_file"
    else
      echo "(出力なし)"
    fi
    printf '\n```\n\n'
  } >> "$report_file"

  rm -f "$out_file"
  return "$rc"
}

# 調査専用ラッパー（コマンドが非 0 でも調査全体を継続する）
record_probe() {
  run_and_record "$@" || true
}

# 全 12 セクションの実機環境調査を実行しレポートファイルへ書き出す
collect_environment_report() {
  local report_file="$1"
  local real_user="$2"
  local user_home="$3"
  local app_dir="$4"
  local airgap_cmd="$5"
  local bootkey_script="$6"

  echo "[調査] 評価機の実機環境情報（全 12 セクション）を収集しています..."

  append_report "$report_file" \
    "## 1. OS・カーネル・initramfs 基盤" ""
  record_probe "$report_file" "1.1 OS リリース・カーネル" \
    'lsb_release -a 2>/dev/null || cat /etc/os-release; echo "---"; uname -a'
  record_probe "$report_file" "1.2 initramfs バックエンド ＆ カーネルモジュール一覧" \
    'for c in dracut lsinitrd update-initramfs; do printf "%-18s: %s\n" "$c" "$(command -v "$c" || echo 未導入)"; done; echo "--- /boot/vmlinuz* ---"; ls -la /boot/vmlinuz* /boot/initrd* 2>/dev/null || true; echo "--- /usr/lib/modules ---"; ls -la /usr/lib/modules 2>/dev/null || ls -la /lib/modules 2>/dev/null || true'

  append_report "$report_file" \
    "## 2. ディスク・LUKS・起動鍵 USB 構成" ""
  record_probe "$report_file" "2.1 ブロックデバイス構成 (lsblk)" \
    'lsblk -o NAME,TYPE,TRAN,RM,SIZE,FSTYPE,LABEL,MOUNTPOINTS'
  if [ -n "$bootkey_script" ]; then
    record_probe "$report_file" "2.2 起動鍵 USB ステータス (cleangate-bootkey.sh status)" \
      "bash $(printf '%q' "$bootkey_script") status"
  else
    append_report "$report_file" "### 2.2 起動鍵 USB ステータス" "" "(cleangate-bootkey.sh 未検出)" ""
  fi

  append_report "$report_file" \
    "## 3. APT リポジトリ ＆ キオスク関連パッケージ状態" ""
  record_probe "$report_file" "3.1 gnome-kiosk 系パッケージ検索 (apt-cache search)" \
    "apt-cache search '^gnome-kiosk' 2>/dev/null || true"
  record_probe "$report_file" "3.2 候補パッケージ policy 確認" \
    "apt-cache policy gnome-kiosk gnome-kiosk-script-session usbguard nftables auditd lynis udisks2 2>/dev/null || true"
  record_probe "$report_file" "3.3 関連パッケージ導入済み一覧 (dpkg -l)" \
    "dpkg -l 'gnome-kiosk*' 'google-chrome*' 'chromium*' 'firefox*' 'usbguard*' 'nftables' 'auditd' 'lynis' 'udisks2' 'exfatprogs' 'ibus*' '*mozc*' 'dconf-cli' 'zenity' 'grub2*' 2>/dev/null | grep -E '^(ii|hi|rc)' || true"
  record_probe "$report_file" "3.4 APT ソース一覧 (/etc/apt/sources.list.d)" \
    'ls -la /etc/apt/sources.list.d 2>/dev/null || true'

  append_report "$report_file" \
    "## 4. ブラウザ ＆ Snap パッケージ状態" ""
  record_probe "$report_file" "4.1 Google Chrome / Firefox バージョン ＆ ポリシーディレクトリ" \
    'for b in google-chrome-stable google-chrome chromium chromium-browser firefox; do p="$(command -v "$b" || true)"; if [ -n "$p" ]; then echo "$b => $p"; "$p" --version 2>/dev/null || true; fi; done; echo "--- policy dirs ---"; ls -la /etc/opt/chrome/policies/managed /etc/firefox/policies 2>/dev/null || true'
  record_probe "$report_file" "4.2 Snap 導入一覧 (snap list)" \
    'if command -v snap >/dev/null 2>&1; then snap list; snap refresh --time 2>/dev/null || true; else echo "(snap 未導入)"; fi'

  append_report "$report_file" \
    "## 5. Wayland・GDM3・GNOME セッション・IBus 日本語入力" ""
  record_probe "$report_file" "5.1 利用可能セッション一覧 (wayland-sessions / xsessions)" \
    'echo "--- /usr/share/wayland-sessions ---"; ls -la /usr/share/wayland-sessions 2>/dev/null || true; echo "--- /usr/share/xsessions ---"; ls -la /usr/share/xsessions 2>/dev/null || true'
  record_probe "$report_file" "5.2 GDM3・AccountsService・dconf・現行セッション" \
    "echo '--- /etc/gdm3/custom.conf ---'; cat /etc/gdm3/custom.conf 2>/dev/null || true; echo '--- AccountsService ---'; ls -la /var/lib/AccountsService/users 2>/dev/null || true; echo '--- dconf local.d ---'; ls -la /etc/dconf/db/local.d 2>/dev/null || true; echo '--- loginctl ---'; loginctl list-sessions --no-pager 2>/dev/null || true"
  record_probe "$report_file" "5.3 IBus 関連実行ファイル ＆ 自動起動設定" \
    "which ibus ibus-daemon 2>/dev/null || true; echo '--- autostart ---'; ls -la $(printf '%q' "$user_home")/.config/autostart 2>/dev/null || true"

  append_report "$report_file" \
    "## 6. Python / Streamlit / AI CleanGate アプリ環境" ""
  record_probe "$report_file" "6.1 Python / Streamlit バージョン ＆ 必須パッケージ" \
    "APP_DIR=$(printf '%q' "$app_dir"); echo \"APP_DIR=\$APP_DIR\"; if [ -x \"\$APP_DIR/.venv/bin/python\" ]; then \"\$APP_DIR/.venv/bin/python\" --version; \"\$APP_DIR/.venv/bin/streamlit\" --version; \"\$APP_DIR/.venv/bin/pip\" list 2>/dev/null | grep -iE '^(streamlit|presidio|spacy|ja-core-news|pandas|numpy|cryptography|openpyxl|pypdf|python-docx|pytest)' || true; else echo '(.venv 未検出)'; fi"
  record_probe "$report_file" "6.2 Streamlit config 主要設定 ＆ RELEASE_INFO" \
    "APP_DIR=$(printf '%q' "$app_dir"); if [ -f \"\$APP_DIR/RELEASE_INFO.txt\" ]; then head -n 15 \"\$APP_DIR/RELEASE_INFO.txt\"; else echo '(RELEASE_INFO.txt なし)'; fi; echo '--- .streamlit/config.toml ---'; cat \"\$APP_DIR/.streamlit/config.toml\" 2>/dev/null || true; echo '--- DATA usage ---'; du -sh \"\$APP_DIR/DATA\" \"\$APP_DIR/DATA/db\" 2>/dev/null || true"

  append_report "$report_file" \
    "## 7. アカウント・権限・sudoers 構成（機密非出力）" ""
  record_probe "$report_file" "7.1 対象ユーザー・sudo グループ・sudoers.d ファイル一覧" \
    "echo \"TARGET_USER=$(printf '%q' "$real_user")\"; id $(printf '%q' "$real_user") 2>/dev/null || true; echo '--- sudo group ---'; getent group sudo 2>/dev/null || true; echo '--- /etc/sudoers.d (names only) ---'; ls -la /etc/sudoers.d 2>/dev/null || true"

  append_report "$report_file" \
    "## 8. USB デバイス構成 ＆ USBGuard ドライラン" ""
  record_probe "$report_file" "8.1 lsusb ＆ lsusb -t" \
    'lsusb 2>/dev/null || true; echo "--- tree ---"; lsusb -t 2>/dev/null || true'
  record_probe "$report_file" "8.2 USBGuard サービス状態 ＆ generate-policy (dry-run)" \
    'if command -v usbguard >/dev/null 2>&1; then printf "enabled=%s active=%s\n" "$(systemctl is-enabled usbguard.service 2>/dev/null || true)" "$(systemctl is-active usbguard.service 2>/dev/null || true)"; echo "--- usbguard generate-policy ---"; usbguard generate-policy 2>&1 || true; else echo "(usbguard 未導入)"; fi'

  {
    printf '### 8.3 sysfs USB デバイス詳細（VID:PID / インターフェース / シリアル品質判定）\n\n'
    printf '```text\n'
    inspect_sysfs_usb_devices "/sys/bus/usb/devices"
    printf '```\n\n'
  } >> "$report_file"

  append_report "$report_file" \
    "## 9. 外部通信遮断・ネットワーク・ファイアウォール状態" ""
  if [ -n "$airgap_cmd" ]; then
    record_probe "$report_file" "9.1 cleangate-airgap status" \
      "bash $(printf '%q' "$airgap_cmd") status"
  else
    record_probe "$report_file" "9.1 ネットワーク状態 (ip / rfkill)" \
      'ip -br addr; rfkill list 2>/dev/null || true'
  fi
  record_probe "$report_file" "9.2 リスニングポート ＆ nftables / ufw 状態" \
    'ss -tulpn 2>/dev/null || true; echo "--- nftables ---"; if command -v nft >/dev/null 2>&1; then systemctl is-enabled nftables 2>/dev/null || true; nft list ruleset 2>/dev/null || true; else echo "(nft 未導入)"; fi; echo "--- ufw ---"; if command -v ufw >/dev/null 2>&1; then ufw status verbose 2>/dev/null || true; else echo "(ufw 未導入)"; fi'

  append_report "$report_file" \
    "## 10. systemd・タッチパッド・時刻・ハードウェア固有要素" ""
  record_probe "$report_file" "10.1 systemd バージョン ＆ 既存カスタムユニット状態" \
    'systemctl --version | head -n 3; echo "--- systemd-analyze ---"; command -v systemd-analyze || echo "なし"; echo "--- reload-touchpad.service ---"; systemctl status reload-touchpad.service --no-pager 2>/dev/null | head -n 12 || true; echo "--- cleangate-set-time ---"; ls -la /usr/local/sbin/cleangate-set-time 2>/dev/null || echo "未配置"'
  record_probe "$report_file" "10.2 時刻・電源・メモリ・CPU" \
    'timedatectl status 2>/dev/null || date; echo "--- memory ---"; free -h; echo "--- cpu ---"; lscpu 2>/dev/null | grep -E "^(Model name|CPU\(s\):)" || true'

  append_report "$report_file" \
    "## 11. GDM3 自動ログイン設定 ＆ GRUB 保護状態" ""
  record_probe "$report_file" "11.1 GDM3 自動ログイン設定 ＆ キオスクセッション定義有無" \
    'grep -E "^[[:space:]]*(\[daemon\]|AutomaticLogin|WaylandEnable)" /etc/gdm3/custom.conf 2>/dev/null || echo "(GDM3 未設定)"; ls -la /usr/share/wayland-sessions/cleangate-kiosk.desktop /usr/local/libexec/cleangate-kiosk/session.sh 2>/dev/null || true'
  record_probe "$report_file" "11.2 GRUB カスタム設定有無（ハッシュ値は非出力）" \
    'ls -la /etc/grub.d/40_custom /etc/default/grub /etc/sysctl.d/ 2>/dev/null || true; echo "--- kernel.sysrq ---"; sysctl kernel.sysrq 2>/dev/null || true'

  append_report "$report_file" \
    '## 12. 機密情報非出力の確認' \
    '' \
    '- 本レポートはパスワード・PIN・LUKS 鍵・`/etc/sudoers` 本文・業務ファイル本文を含まない構成で出力しています。' \
    ''
}

# USB 出力先を解決してレポート・生ログ・（任意）Chrome .deb 控えをコピーし sync する
export_artifacts_to_usb() {
  local real_user="$1"
  local explicit_usb_dir="$2"
  local no_usb="$3"
  local report_file="$4"
  local raw_log_file="$5"
  local chrome_deb_cache="$6"
  local save_chrome_deb="$7"

  if [ "$no_usb" -eq 1 ]; then
    echo "[案内] --no-usb 指定のため USB コピーをスキップしました（ローカル保存先: $report_file）。"
    return 0
  fi

  local target_usb=""
  if [ -n "$explicit_usb_dir" ]; then
    if [ ! -d "$explicit_usb_dir" ]; then
      echo "[WARN] 指定された --usb-dir が見つかりません: $explicit_usb_dir（ローカル保存のみ完了）" >&2
      return 0
    fi
    target_usb="$explicit_usb_dir"
  else
    local usb_list=()
    local line
    while IFS= read -r line; do
      [ -n "$line" ] && usb_list+=("$line")
    done < <(detect_writable_usb_mounts "$real_user")

    if [ "${#usb_list[@]}" -eq 0 ] && [ -t 0 ]; then
      echo ""
      echo "[待機] 書き込み可能なデータ交換 USB が見つかりません。"
      local wait_ans=""
      read -r -p "データ交換 USB を挿して Enter キーを押すと再検索します（スキップする場合は s + Enter）: " wait_ans || wait_ans="s"
      if [[ ! "$wait_ans" =~ ^[sS]$ ]]; then
        sleep 2
        while IFS= read -r line; do
          [ -n "$line" ] && usb_list+=("$line")
        done < <(detect_writable_usb_mounts "$real_user")
      fi
    fi

    if [ "${#usb_list[@]}" -eq 0 ]; then
      echo "[WARN] 書き込み可能な USB が見つからなかったため、ローカル保存のみ完了しました。"
      echo "       レポート: $report_file"
      echo "       生ログ  : $raw_log_file"
      return 0
    elif [ "${#usb_list[@]}" -eq 1 ]; then
      target_usb="${usb_list[0]}"
    elif [ -t 0 ]; then
      echo "複数の USB が検出されました。レポート保存先を選んでください:"
      local i
      for i in "${!usb_list[@]}"; do
        printf "  [%d] %s\n" "$((i + 1))" "${usb_list[$i]}"
      done
      local pick=""
      read -r -p "番号を入力 (1-${#usb_list[@]} / 既定 1): " pick || pick="1"
      pick="${pick:-1}"
      if [[ "$pick" =~ ^[0-9]+$ ]] && [ "$pick" -ge 1 ] && [ "$pick" -le "${#usb_list[@]}" ]; then
        target_usb="${usb_list[$((pick - 1))]}"
      else
        target_usb="${usb_list[0]}"
      fi
    else
      target_usb="${usb_list[0]}"
    fi
  fi

  local usb_out_dir="$target_usb/$USB_REPORT_DIRNAME"
  if ! mkdir -p "$usb_out_dir" 2>/dev/null; then
    echo "[WARN] USB 出力フォルダを作成できませんでした: $usb_out_dir（ローカル保存のみ完了）" >&2
    return 0
  fi

  # exFAT での所有権エラーを避けるため素の cp を使用（I/O 失敗時はローカル保存案内へフォールバック）
  if ! cp "$report_file" "$usb_out_dir/$(basename "$report_file")" 2>/dev/null; then
    echo "[WARN] USB へのレポートコピーに失敗しました（ローカル保存先: $report_file）。" >&2
    return 0
  fi
  cp "$report_file" "$usb_out_dir/kiosk_prep_latest.md" 2>/dev/null || true

  if [ "$save_chrome_deb" -eq 1 ] && [ -n "$chrome_deb_cache" ] && [ -f "$chrome_deb_cache" ]; then
    local dest_deb="$usb_out_dir/packages/$CHROME_DEB_FILENAME"
    if [ -e "$dest_deb" ] && [ "$chrome_deb_cache" -ef "$dest_deb" ]; then
      echo "[USB] Chrome .deb はすでに同一パスへ保存済みです: $dest_deb"
    else
      local avail_kb
      avail_kb="$(df -Pk "$usb_out_dir" 2>/dev/null | awk 'NR==2 {print $4}' || true)"
      if [[ "$avail_kb" =~ ^[0-9]+$ ]] && [ "$avail_kb" -ge 307200 ]; then
        if mkdir -p "$usb_out_dir/packages" 2>/dev/null && cp "$chrome_deb_cache" "$dest_deb" 2>/dev/null; then
          (cd "$usb_out_dir/packages" && sha256sum "$CHROME_DEB_FILENAME" > "${CHROME_DEB_FILENAME}.sha256") || true
          echo "[USB] Chrome .deb 控えも保存しました: $dest_deb"
        else
          echo "[WARN] Chrome .deb の USB 控えコピーに失敗しました（レポート保存は継続）。" >&2
        fi
      else
        echo "[WARN] USB 空き容量不足（300MB 未満または取得不可）のため Chrome .deb の控えコピーはスキップしました。"
      fi
    fi
  fi

  echo ""
  echo "========================================================================"
  echo "[USB 保存完了] レポートを USB へ保存し sync しました:"
  echo "  出力先フォルダ : $usb_out_dir"
  echo "  レポート本体   : $(basename "$report_file")"
  echo "  最新ショート   : kiosk_prep_latest.md"
  echo "  生ログ         : $(basename "$raw_log_file")"
  echo "  ※USB を抜く前に、必ず Ubuntu の「取り外し（安全な取り外し）」を実施してください。"
  echo "========================================================================"

  sleep 0.2
  if [ -f "$raw_log_file" ]; then
    cp "$raw_log_file" "$usb_out_dir/$(basename "$raw_log_file")" 2>/dev/null || true
  fi
  sync
}

step_prepare_online() {
  local report_file="$1"
  local airgap_cmd="$2"

  echo "[手順] 通信遮断を一時解除しています (cleangate-airgap off)..."
  append_report "$report_file" "## 0. 実行アクション：通信遮断一時解除 (prepare-online)" ""

  if [ -z "$airgap_cmd" ]; then
    echo "[ERROR] cleangate-airgap スクリプトが見つかりません。" >&2
    append_report "$report_file" "- 結果: ERROR (cleangate-airgap 未検出)" ""
    return 1
  fi

  record_probe "$report_file" "0.1 解除前ステータス" "bash $(printf '%q' "$airgap_cmd") status"

  local off_rc=0
  run_and_record "$report_file" "0.2 cleangate-airgap off 実行" "bash $(printf '%q' "$airgap_cmd") off" || off_rc=$?
  record_probe "$report_file" "0.3 解除後ステータス" "bash $(printf '%q' "$airgap_cmd") status"

  if [ "$off_rc" -ne 0 ]; then
    echo "[ERROR] cleangate-airgap off の実行に失敗しました (exit=$off_rc)。レポートを確認してください。" >&2
    return "$off_rc"
  fi

  echo ""
  echo "[案内] 通信遮断の一時解除を実行しました。"
  echo "       Wi-Fi 等が認識されない場合は 'sudo reboot' してからネットワークへ接続し、"
  echo "       続けて 'sudo bash ~/ai-cleangate/scripts/kiosk-prep-eval.sh auto' を実行してください。"
  return 0
}

step_install_packages() {
  local report_file="$1"
  local user_home="$2"
  local explicit_chrome_deb="$3"
  local out_chrome_deb_var="$4"
  local step_rc=0

  echo "[手順] 事前パッケージ（GNOME Kiosk / USBGuard / nftables / auditd / Lynis / Google Chrome）を導入しています..."
  append_report "$report_file" "## 0. 実行アクション：事前パッケージ導入 (install)" ""

  # 1. apt-get update（オンライン到達性確認を兼ねる）
  local upd_rc=0
  run_and_record "$report_file" "0.1 apt-get update" \
    "DEBIAN_FRONTEND=noninteractive apt-get ${APT_LOCK_OPT} update" || upd_rc=$?

  if [ "$upd_rc" -ne 0 ]; then
    echo "[ERROR] apt-get update に失敗しました（ネットワーク未接続またはロック競合の可能性があります）。" >&2
    echo "        先にネットワークへ接続してから再実行してください。" >&2
    return 1
  fi

  # 2. 候補パッケージの有効 Candidate 存在確認（26.04.1 リポジトリ差分吸収）
  local avail_list="" pkg
  for pkg in "${CANDIDATE_APT_PACKAGES[@]}"; do
    if apt_has_install_candidate "$pkg"; then
      avail_list+="${pkg}"$'\n'
    fi
  done

  local filter_out found_pkgs="" missing_pkgs=""
  filter_out="$(filter_available_apt_packages "$avail_list" "${CANDIDATE_APT_PACKAGES[@]}")"
  found_pkgs="$(printf '%s\n' "$filter_out" | sed -n 's/^FOUND://p')"
  missing_pkgs="$(printf '%s\n' "$filter_out" | sed -n 's/^MISSING://p')"

  append_report "$report_file" \
    "### 0.2 候補 APT パッケージ判定" "" \
    "- 導入対象 (リポジトリ存在): \`${found_pkgs:-なし}\`" \
    "- リポジトリ不在 (スキップ): \`${missing_pkgs:-なし}\`" ""

  if [ -n "$found_pkgs" ]; then
    echo "      APT パッケージを導入しています: $found_pkgs"
    # usbguard postinst の自動起動による誤ロックアウトを防止するため一時 policy-rc.d を配置
    install_temp_usbguard_policy_rc_d
    local apt_rc=0
    # shellcheck disable=SC2086
    run_and_record "$report_file" "0.3 apt-get install 実行" \
      "DEBIAN_FRONTEND=noninteractive apt-get ${APT_LOCK_OPT} install -y $found_pkgs" || apt_rc=$?
    cleanup_temp_policy_rc_d
    if [ "$apt_rc" -ne 0 ]; then
      echo "[ERROR] apt-get install に失敗しました (exit=$apt_rc)。" >&2
      step_rc=1
    fi
  fi

  # 3. USBGuard の安全停止ガード ＆ カーネル USB authorized_default/authorized 復元（失敗時も必ず実行）
  echo "      USBGuard の安全停止ガードおよび USB 認可状態の復元を確認しています..."
  record_probe "$report_file" "0.4 USBGuard 安全停止 ＆ カーネル USB 認可復元ガード" \
    "$(disable_usbguard_and_restore_usb_auth_cmd)"

  # 4. Google Chrome Stable (.deb) の取得と導入
  local cache_dir="$user_home/kiosk-prep-cache"
  mkdir -p "$cache_dir"
  local deb_path=""
  local deb_ready=0

  if [ -n "$explicit_chrome_deb" ]; then
    if [ ! -f "$explicit_chrome_deb" ]; then
      echo "[ERROR] 指定された --chrome-deb が見つかりません: $explicit_chrome_deb" >&2
      append_report "$report_file" "### 0.5 Google Chrome 導入" "" "- 結果: ERROR (--chrome-deb 未検出: $explicit_chrome_deb)" ""
      return 1
    fi
    # 相対パス指定時に apt-get install がパッケージ名解決へ誤認しないよう絶対パスへ正規化
    deb_path="$(readlink -f "$explicit_chrome_deb")"
    deb_ready=1
    record_probe "$report_file" "0.5 指定済み Google Chrome .deb の SHA-256 確認" \
      "sha256sum $(printf '%q' "$deb_path")"
  else
    deb_path="$cache_dir/$CHROME_DEB_FILENAME"
    local deb_tmp="${deb_path}.tmp"
    rm -f "$deb_tmp"
    echo "      Google Chrome Stable (.deb) をダウンロードしています..."
    local dl_cmd=""
    if command -v wget >/dev/null 2>&1; then
      dl_cmd="wget --no-verbose -O $(printf '%q' "$deb_tmp") $(printf '%q' "$CHROME_DEB_URL")"
    elif command -v curl >/dev/null 2>&1; then
      dl_cmd="curl -fsSL -o $(printf '%q' "$deb_tmp") $(printf '%q' "$CHROME_DEB_URL")"
    else
      echo "[ERROR] wget / curl のいずれも利用できません。" >&2
      append_report "$report_file" "### 0.5 Google Chrome 導入" "" "- 結果: ERROR (wget / curl 未検出)" ""
      return 1
    fi

    local dl_rc=0
    run_and_record "$report_file" "0.5 Google Chrome .deb ダウンロード" "$dl_cmd" || dl_rc=$?
    if [ "$dl_rc" -eq 0 ] && [ -s "$deb_tmp" ]; then
      mv -f "$deb_tmp" "$deb_path"
      deb_ready=1
      record_probe "$report_file" "0.5b Google Chrome .deb SHA-256" "sha256sum $(printf '%q' "$deb_path")"
    else
      rm -f "$deb_tmp"
      echo "[ERROR] Google Chrome .deb のダウンロードに失敗しました (exit=$dl_rc)。" >&2
      step_rc=1
    fi
  fi

  if [ "$deb_ready" -eq 1 ] && [ -s "$deb_path" ]; then
    echo "      Google Chrome Stable (.deb) を依存解決込みでインストールしています..."
    local chrome_rc=0
    run_and_record "$report_file" "0.6 Google Chrome .deb インストール" \
      "DEBIAN_FRONTEND=noninteractive apt-get ${APT_LOCK_OPT} install -y $(printf '%q' "$deb_path") && google-chrome-stable --version" || chrome_rc=$?
    if [ "$chrome_rc" -eq 0 ]; then
      printf -v "$out_chrome_deb_var" '%s' "$deb_path"
    else
      echo "[ERROR] Google Chrome .deb のインストールに失敗しました (exit=$chrome_rc)。" >&2
      step_rc=1
    fi
  else
    echo "[ERROR] 有効な Chrome .deb が用意できなかったため導入をスキップしました。" >&2
    step_rc=1
  fi

  return "$step_rc"
}

step_lockdown() {
  local report_file="$1"
  local airgap_cmd="$2"
  local bootkey_script="$3"

  echo "[手順] 通信完全遮断へ復帰しています (cleangate-airgap on)..."
  append_report "$report_file" "## 0B. 実行アクション：通信遮断復帰 (lockdown)" ""

  if [ -z "$airgap_cmd" ]; then
    echo "[ERROR] cleangate-airgap スクリプトが見つかりません。" >&2
    append_report "$report_file" "- 結果: ERROR (cleangate-airgap 未検出)" ""
    return 1
  fi

  local on_rc=0
  run_and_record "$report_file" "0B.1 cleangate-airgap on 実行" "bash $(printf '%q' "$airgap_cmd") on" || on_rc=$?

  # 起動鍵 USB が構成済みの端末では initramfs の同梱整合を再確認
  if [ -n "$bootkey_script" ] && [ -f /etc/crypttab ] && grep -q "$BOOTKEY_LABEL" /etc/crypttab 2>/dev/null; then
    echo "      起動鍵 USB 構成を検出したためステータスを確認しています..."
    record_probe "$report_file" "0B.2 起動鍵 USB ステータス確認" "bash $(printf '%q' "$bootkey_script") status"
  fi

  record_probe "$report_file" "0B.3 USBGuard 安全停止 ＆ カーネル USB 認可復元の再確認" \
    "$(disable_usbguard_and_restore_usb_auth_cmd)"

  if [ "$on_rc" -ne 0 ]; then
    echo "[ERROR] cleangate-airgap on の実行に失敗しました (exit=$on_rc)。レポートを確認してください。" >&2
    return "$on_rc"
  fi

  echo ""
  echo "[案内] 通信遮断へ復帰しました。この後 'sudo reboot' して完全遮断状態を確認してください。"
  return 0
}

main() {
  local subcmd="${1:-}"
  if [ -z "$subcmd" ] || [ "$subcmd" = "-h" ] || [ "$subcmd" = "--help" ] || [ "$subcmd" = "help" ]; then
    usage
    exit 0
  fi
  shift

  local explicit_usb_dir=""
  local no_usb=0
  local explicit_chrome_deb=""
  local save_chrome_deb=1

  while [ $# -gt 0 ]; do
    case "$1" in
      --usb-dir)
        [ $# -ge 2 ] || { echo "[ERROR] --usb-dir にはパスを指定してください。" >&2; exit 1; }
        explicit_usb_dir="$2"
        shift 2
        ;;
      --no-usb)
        no_usb=1
        shift
        ;;
      --chrome-deb)
        [ $# -ge 2 ] || { echo "[ERROR] --chrome-deb には .deb ファイルパスを指定してください。" >&2; exit 1; }
        explicit_chrome_deb="$2"
        shift 2
        ;;
      --no-save-chrome-deb)
        save_chrome_deb=0
        shift
        ;;
      -h|--help)
        usage
        exit 0
        ;;
      *)
        echo "[ERROR] 不明なオプションです: $1" >&2
        usage
        exit 1
        ;;
    esac
  done

  case "$subcmd" in
    prepare-online|install|lockdown|auto)
      require_root
      ;;
    collect)
      ;;
    *)
      echo "[ERROR] 不明なサブコマンドです: $subcmd" >&2
      usage
      exit 1
      ;;
  esac

  local real_user user_home app_dir airgap_cmd bootkey_script
  real_user="$(resolve_real_user)"
  user_home="$(resolve_user_home "$real_user")"
  if [ -n "${CLEANGATE_APP_DIR:-}" ]; then
    app_dir="$CLEANGATE_APP_DIR"
  elif [ -f /opt/ai-cleangate/app.py ]; then
    app_dir="/opt/ai-cleangate"
  else
    app_dir="$user_home/ai-cleangate"
  fi
  airgap_cmd="$(resolve_airgap_cmd "$app_dir")"
  bootkey_script="$(resolve_bootkey_script "$app_dir")"

  local ts report_dir report_file raw_log_file
  ts="$(TZ=Asia/Tokyo date +%Y%m%d_%H%M%S)"
  report_dir="$user_home/kiosk-prep-reports"
  mkdir -p "$report_dir"
  report_file="$report_dir/kiosk_prep_${subcmd}_${ts}.md"
  raw_log_file="$report_dir/kiosk_prep_${subcmd}_${ts}.log"

  # 実行全ログを tee で生ログへも同時記録
  exec > >(tee -a "$raw_log_file") 2>&1

  echo "========================================================================"
  echo " AI CleanGate キオスク事前準備・環境収集 ($subcmd)"
  echo "========================================================================"
  echo "  実行日時     : $(TZ=Asia/Tokyo date '+%Y-%m-%d %H:%M:%S %Z')"
  echo "  実行ユーザー : $real_user (EUID=$(id -u))"
  echo "  アプリ領域   : $app_dir"
  echo "  レポート保存 : $report_file"
  echo ""

  cat > "$report_file" << EOF
# AI CleanGate キオスク事前準備・評価機環境レポート

- **サブコマンド**: \`${subcmd}\`
- **実行日時 (JST)**: \`$(TZ=Asia/Tokyo date '+%Y-%m-%d %H:%M:%S %z')\`
- **ホスト名**: \`$(hostname 2>/dev/null || echo unknown)\`
- **対象ユーザー / EUID**: \`${real_user}\` / \`$(id -u)\`
- **アプリパス**: \`${app_dir}\`

---

EOF

  local chrome_deb_used=""
  local action_rc=0

  case "$subcmd" in
    prepare-online)
      step_prepare_online "$report_file" "$airgap_cmd" || action_rc=$?
      ;;
    install)
      step_install_packages "$report_file" "$user_home" "$explicit_chrome_deb" chrome_deb_used || action_rc=$?
      collect_environment_report "$report_file" "$real_user" "$user_home" "$app_dir" "$airgap_cmd" "$bootkey_script"
      ;;
    lockdown)
      step_lockdown "$report_file" "$airgap_cmd" "$bootkey_script" || action_rc=$?
      collect_environment_report "$report_file" "$real_user" "$user_home" "$app_dir" "$airgap_cmd" "$bootkey_script"
      ;;
    auto)
      if step_install_packages "$report_file" "$user_home" "$explicit_chrome_deb" chrome_deb_used; then
        step_lockdown "$report_file" "$airgap_cmd" "$bootkey_script" || action_rc=$?
      else
        action_rc=1
        echo "[WARN] パッケージ導入でエラーが発生したため、自動 lockdown をスキップして現状レポートのみ保存します。" >&2
      fi
      collect_environment_report "$report_file" "$real_user" "$user_home" "$app_dir" "$airgap_cmd" "$bootkey_script"
      ;;
    collect)
      collect_environment_report "$report_file" "$real_user" "$user_home" "$app_dir" "$airgap_cmd" "$bootkey_script"
      ;;
  esac

  # ローカル生成物の所有権を実ユーザーへ戻す（後で扱いやすくするため）
  if [ "$(id -u)" -eq 0 ] && [ "$real_user" != "root" ] && id "$real_user" >/dev/null 2>&1; then
    chown -R "${real_user}:$(id -gn "$real_user")" "$report_dir" 2>/dev/null || true
    [ -d "$user_home/kiosk-prep-cache" ] && chown -R "${real_user}:$(id -gn "$real_user")" "$user_home/kiosk-prep-cache" 2>/dev/null || true
  fi

  export_artifacts_to_usb \
    "$real_user" \
    "$explicit_usb_dir" \
    "$no_usb" \
    "$report_file" \
    "$raw_log_file" \
    "$chrome_deb_used" \
    "$save_chrome_deb"

  echo "[完了] ローカル保存先: $report_file"
  exit "$action_rc"
}

main "$@"
