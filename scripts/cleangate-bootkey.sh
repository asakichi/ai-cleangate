#!/usr/bin/env bash
# AI CleanGate: 起動鍵 USB（LUKS スロット自動復号・未挿しフォールバック・UDISKS_IGNORE=1）管理スクリプト
# - Ubuntu Desktop 26.04.1 LTS (dracut / systemd-cryptsetup) および従来 initramfs-tools の両方を自動判定
# - スロット 0（従来の手動パスフレーズ）を永久保護し、USB 未挿し・故障・偽装時は数秒後にパスフレーズ入力へ自動フォールバック
# - 正鍵 USB（既定スロット 1）と予備合鍵 USB（既定スロット 2）を同一ラベル (CG_BOOTKEY) × 独立鍵で運用可能
# - udev ルール (UDISKS_IGNORE=1) により OS 起動後は自動マウント・デスクトップ・CleanGate USB 一覧から完全除外
#
# Usage:
#   sudo bash ~/ai-cleangate/scripts/cleangate-bootkey.sh status
#   sudo bash ~/ai-cleangate/scripts/cleangate-bootkey.sh enroll --role primary [--memo "正鍵USB-1号"] [--slot N] [--target <cryptname>]
#   sudo bash ~/ai-cleangate/scripts/cleangate-bootkey.sh enroll --role spare   [--memo "予備鍵USB-2号"] [--slot N] [--target <cryptname>]
#   sudo bash ~/ai-cleangate/scripts/cleangate-bootkey.sh sync   [--slot N] [--role primary|spare] [--memo "正鍵USB-1号"] [--target <cryptname>]
#   sudo bash ~/ai-cleangate/scripts/cleangate-bootkey.sh revoke <slot_number> [--target <cryptname>]
#   sudo bash ~/ai-cleangate/scripts/cleangate-bootkey.sh disable [--target <cryptname>]

set -euo pipefail

BOOTKEY_LABEL="CG_BOOTKEY"
BOOTKEY_FILENAME="cleangate.key"
BOOTKEY_TIMEOUT_SEC="8"

STATE_DIR="/etc/cleangate"
BACKUP_DIR="/etc/cleangate/backups"
LEDGER_PATH="/etc/cleangate/bootkey-slots.json"
CRYPTTAB_PATH="/etc/crypttab"
CRYPTTAB_ORIG_BACKUP="/etc/cleangate/backups/crypttab.orig"
UDEV_RULE_PATH="/etc/udev/rules.d/99-cleangate-bootkey.rules"
DRACUT_CONF_PATH="/etc/dracut.conf.d/90-cleangate-bootkey.conf"
INITRAMFS_KEYSCRIPT_PATH="/usr/local/sbin/cleangate-cryptkey"
INITRAMFS_HOOK_PATH="/etc/initramfs-tools/hooks/cleangate-bootkey"

usage() {
  cat << 'EOF'
AI CleanGate 起動鍵 USB 管理ツール (cleangate-bootkey.sh)

使い方:
  sudo bash scripts/cleangate-bootkey.sh status [--target <name>]
      現在の LUKS デバイス・キースロット・台帳・initramfs 方式・udev ルール状態を表示

  sudo bash scripts/cleangate-bootkey.sh enroll --role primary|spare [--memo "<メモ>"] [--slot <1-7>] [--target <name>]
      市販 USB を ext4 (LABEL=CG_BOOTKEY) で初期化し、固有ランダム鍵を LUKS 空きスロットへ登録
      あわせて udev 非表示化 (UDISKS_IGNORE=1) および自動復号＋フォールバック設定を反映

  sudo bash scripts/cleangate-bootkey.sh sync [--slot <1-7>] [--role primary|spare] [--memo "<メモ>"] [--target <name>]
      登録済み USB を消去せず、udev・/etc/crypttab・initramfs（有効カーネル限定）を再適用し管理台帳を補完

  sudo bash scripts/cleangate-bootkey.sh revoke <slot_number> [--target <name>]
      紛失した起動鍵 USB の LUKS キースロットのみを無効化（スロット 0 は永久保護・削除不可）

  sudo bash scripts/cleangate-bootkey.sh disable [--target <name>]
      自動復号設定 (/etc/crypttab・initramfs 設定・udev ルール) を初期バックアップへ安全にロールバック
EOF
}

_BOOTKEY_ENROLL_TMP_DIR=""
_BOOTKEY_ENROLL_TMP_KEY=""
_BOOTKEY_ENROLL_TMP_MNT=""

_cleanup_bootkey_enroll_tmp() {
  if [ -n "${_BOOTKEY_ENROLL_TMP_MNT:-}" ] && mountpoint -q "$_BOOTKEY_ENROLL_TMP_MNT" 2>/dev/null; then
    umount "$_BOOTKEY_ENROLL_TMP_MNT" 2>/dev/null || true
  fi
  if [ -n "${_BOOTKEY_ENROLL_TMP_KEY:-}" ] && [ -f "$_BOOTKEY_ENROLL_TMP_KEY" ]; then
    if command -v shred >/dev/null 2>&1; then
      shred -u "$_BOOTKEY_ENROLL_TMP_KEY" 2>/dev/null || rm -f "$_BOOTKEY_ENROLL_TMP_KEY"
    else
      rm -f "$_BOOTKEY_ENROLL_TMP_KEY"
    fi
  fi
  if [ -n "${_BOOTKEY_ENROLL_TMP_DIR:-}" ] && [ -d "$_BOOTKEY_ENROLL_TMP_DIR" ]; then
    rm -rf "$_BOOTKEY_ENROLL_TMP_DIR"
  fi
  _BOOTKEY_ENROLL_TMP_DIR=""
  _BOOTKEY_ENROLL_TMP_KEY=""
  _BOOTKEY_ENROLL_TMP_MNT=""
}

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください。" >&2
    exit 1
  fi
}

require_cmd() {
  local cmd
  for cmd in "$@"; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
      echo "[ERROR] 必要なコマンドが見つかりません: $cmd" >&2
      exit 1
    fi
  done
}

detect_initramfs_backend() {
  if command -v dracut >/dev/null 2>&1; then
    local dracut_status
    dracut_status="$(dpkg-query -W -f='${Status}' dracut-core 2>/dev/null || true)"
    if [ -d /etc/dracut.conf.d ] || grep -q "install ok installed" <<< "$dracut_status"; then
      echo "dracut"
      return 0
    fi
  fi
  if command -v update-initramfs >/dev/null 2>&1 && [ -d /etc/initramfs-tools ]; then
    echo "initramfs-tools"
    return 0
  fi
  if command -v dracut >/dev/null 2>&1; then
    echo "dracut"
    return 0
  fi
  echo "unknown"
}

resolve_crypttab_entry() {
  local requested_target="${1:-}"
  python3 - "$CRYPTTAB_PATH" "$requested_target" << 'PYEOF'
import os
import sys

crypttab_path, requested = sys.argv[1], sys.argv[2]
if not os.path.isfile(crypttab_path):
    sys.stderr.write(f"[ERROR] {crypttab_path} が見つかりません（LUKS 未構成の可能性があります）。\n")
    sys.exit(1)

entries = []
with open(crypttab_path, "r", encoding="utf-8", errors="replace") as fh:
    for raw in fh:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        target = parts[0]
        source = parts[1]
        key = parts[2] if len(parts) >= 3 else "none"
        opts = parts[3] if len(parts) >= 4 else "luks"
        entries.append((target, source, key, opts))

if not entries:
    sys.stderr.write(f"[ERROR] {crypttab_path} に有効な暗号化エントリが見つかりません。\n")
    sys.exit(1)

chosen = None
if requested:
    for ent in entries:
        if ent[0] == requested:
            chosen = ent
            break
    if chosen is None:
        names = ", ".join(e[0] for e in entries)
        sys.stderr.write(f"[ERROR] 指定ターゲット '{requested}' が {crypttab_path} に見つかりません（候補: {names}）。\n")
        sys.exit(1)
elif len(entries) == 1:
    chosen = entries[0]
else:
    names = ", ".join(e[0] for e in entries)
    sys.stderr.write(f"[ERROR] {crypttab_path} に複数エントリがあります。--target で指定してください（候補: {names}）。\n")
    sys.exit(1)

print("\t".join(chosen))
PYEOF
}

resolve_source_device() {
  local source_spec="$1"
  local dev=""
  if [[ "$source_spec" == UUID=* ]]; then
    local uuid="${source_spec#UUID=}"
    dev="$(blkid -U "$uuid" 2>/dev/null || true)"
    if [ -z "$dev" ] && [ -e "/dev/disk/by-uuid/$uuid" ]; then
      dev="$(readlink -f "/dev/disk/by-uuid/$uuid")"
    fi
  elif [[ "$source_spec" == PARTUUID=* ]]; then
    local puuid="${source_spec#PARTUUID=}"
    dev="$(blkid -t "PARTUUID=$puuid" -o device 2>/dev/null | head -n 1 || true)"
  elif [[ "$source_spec" == /dev/* ]]; then
    dev="$(readlink -f "$source_spec" 2>/dev/null || echo "$source_spec")"
  fi
  if [ -z "$dev" ] || [ ! -b "$dev" ]; then
    echo "[ERROR] LUKS ブロックデバイスを解決できません: $source_spec" >&2
    exit 1
  fi
  echo "$dev"
}

get_active_luks_slots() {
  local luks_dev="$1"
  local dump_out
  dump_out="$(cryptsetup luksDump "$luks_dev")"
  python3 - "$dump_out" << 'PYEOF'
import re
import sys

text = sys.argv[1]
slots = set()

# LUKS2: "Keyslots:" section with lines like "  0: luks2"
in_keyslots = False
for line in text.splitlines():
    stripped = line.strip()
    if stripped == "Keyslots:":
        in_keyslots = True
        continue
    if in_keyslots:
        if line and not line[0].isspace():
            in_keyslots = False
            continue
        m = re.match(r"^\s*(\d+):\s+luks2\b", line)
        if m:
            slots.add(int(m.group(1)))

# LUKS1: "Key Slot 0: ENABLED"
for m in re.finditer(r"^\s*Key Slot (\d+):\s+ENABLED\b", text, flags=re.MULTILINE):
    slots.add(int(m.group(1)))

print(" ".join(str(s) for s in sorted(slots)))
PYEOF
}

assert_slot0_enabled() {
  local luks_dev="$1"
  local active_slots
  active_slots="$(get_active_luks_slots "$luks_dev")"
  if ! [[ " $active_slots " == *" 0 "* ]]; then
    echo "[ERROR] 安全ガード発動：LUKS スロット 0（手動パスフレーズ）が有効ではありません（現在: $active_slots）。" >&2
    echo "        起動不能（文鎮化）を防ぐため処理を中止しました。" >&2
    exit 1
  fi
}

pick_free_slot() {
  local active_slots="$1"
  local role="$2"
  local requested_slot="${3:-}"
  python3 - "$active_slots" "$role" "$requested_slot" << 'PYEOF'
import sys

active = {int(x) for x in sys.argv[1].split() if x.strip().isdigit()}
role = sys.argv[2]
req = sys.argv[3].strip()

if req:
    if not req.isdigit():
        sys.stderr.write(f"[ERROR] スロット番号は 1〜7 の整数で指定してください: {req}\n")
        sys.exit(1)
    slot = int(req)
    if slot == 0:
        sys.stderr.write("[ERROR] スロット 0 は手動パスフレーズ専用の永久保護領域のため指定できません。\n")
        sys.exit(1)
    if not (1 <= slot <= 7):
        sys.stderr.write(f"[ERROR] スロット番号は 1〜7 の範囲で指定してください: {slot}\n")
        sys.exit(1)
    if slot in active:
        sys.stderr.write(f"[ERROR] スロット {slot} は既に使用中です（使用中: {sorted(active)}）。\n")
        sys.exit(1)
    print(slot)
    sys.exit(0)

preferred = [1, 2, 3, 4, 5, 6, 7] if role == "primary" else [2, 3, 4, 5, 6, 7, 1]
for cand in preferred:
    if cand not in active:
        print(cand)
        sys.exit(0)

sys.stderr.write(f"[ERROR] 空き LUKS スロットがありません（使用中: {sorted(active)}）。\n")
sys.exit(1)
PYEOF
}

ensure_state_dirs() {
  install -d -o root -g root -m 0700 "$STATE_DIR" "$BACKUP_DIR"
}

backup_crypttab_once_and_stamped() {
  ensure_state_dirs
  if [ ! -f "$CRYPTTAB_ORIG_BACKUP" ]; then
    cp -p "$CRYPTTAB_PATH" "$CRYPTTAB_ORIG_BACKUP"
    chmod 0600 "$CRYPTTAB_ORIG_BACKUP"
    echo "      初期バックアップを保存しました: $CRYPTTAB_ORIG_BACKUP" >&2
  fi
  local stamped="$BACKUP_DIR/crypttab.$(date +%Y%m%d_%H%M%S).bak"
  cp -p "$CRYPTTAB_PATH" "$stamped"
  chmod 0600 "$stamped"
  printf '%s\n' "$stamped"
}

write_udev_rule() {
  local tmp_rule
  tmp_rule="$(mktemp)"
  cat > "$tmp_rule" << EOF
# AI CleanGate: 起動鍵 USB (LABEL=${BOOTKEY_LABEL}) を OS 起動後の自動マウント・デスクトップ・アプリ一覧から除外
SUBSYSTEM=="block", ENV{ID_FS_LABEL}=="${BOOTKEY_LABEL}", ENV{UDISKS_IGNORE}="1"
EOF
  install -o root -g root -m 0644 "$tmp_rule" "$UDEV_RULE_PATH"
  rm -f "$tmp_rule"
  udevadm control --reload-rules
  udevadm trigger --subsystem-match=block || true
}

write_dracut_conf() {
  local tmp_conf
  tmp_conf="$(mktemp)"
  install -d -o root -g root -m 0755 /etc/dracut.conf.d
  cat > "$tmp_conf" << 'EOF'
# AI CleanGate: 起動鍵 USB 自動復号用の必須ドライバと crypttab を initramfs へ常時同梱
install_items+=" /etc/crypttab "
add_drivers+=" usb_storage uas xhci_pci xhci_hcd ehci_pci ohci_pci ext4 "
EOF
  install -o root -g root -m 0644 "$tmp_conf" "$DRACUT_CONF_PATH"
  rm -f "$tmp_conf"
}

write_initramfs_tools_helpers() {
  local tmp_ks tmp_hook
  tmp_ks="$(mktemp)"
  tmp_hook="$(mktemp)"

  cat > "$tmp_ks" << 'EOF'
#!/bin/sh
# AI CleanGate: 起動鍵 USB 自動復号＋未挿し/失敗時の手動パスフレーズ自動フォールバック keyscript
set -u

KEY_SPEC="${1:-LABEL=CG_BOOTKEY:/cleangate.key:8}"
TRIED="${CRYPTTAB_TRIED:-0}"

fallback_askpass() {
  /lib/cryptsetup/askpass "起動鍵 USB が見つかりません。暗号化パスフレーズを入力してください (${CRYPTTAB_NAME:-crypt}): "
}

if [ "$TRIED" -ne 0 ]; then
  fallback_askpass
  exit 0
fi

DEV_SPEC="${KEY_SPEC%%:*}"
REST="${KEY_SPEC#*:}"
KEY_PATH="${REST%%:*}"
TIMEOUT="${REST#*:}"
case "$TIMEOUT" in
  ''|*[!0-9]*) TIMEOUT=8 ;;
esac

LABEL_NAME="${DEV_SPEC#LABEL=}"
MNT_DIR="/run/cg_bootkey_mnt"
ELAPSED=0
FOUND_DEV=""

while [ "$ELAPSED" -lt "$TIMEOUT" ]; do
  if [ -b "/dev/disk/by-label/$LABEL_NAME" ]; then
    FOUND_DEV="/dev/disk/by-label/$LABEL_NAME"
    break
  fi
  if command -v blkid >/dev/null 2>&1; then
    CAND="$(blkid -L "$LABEL_NAME" 2>/dev/null || true)"
    if [ -n "$CAND" ] && [ -b "$CAND" ]; then
      FOUND_DEV="$CAND"
      break
    fi
  fi
  sleep 1
  ELAPSED=$((ELAPSED + 1))
done

if [ -n "$FOUND_DEV" ]; then
  mkdir -p "$MNT_DIR"
  if mount -r -t ext4 "$FOUND_DEV" "$MNT_DIR" 2>/dev/null; then
    if [ -f "$MNT_DIR$KEY_PATH" ] && [ -s "$MNT_DIR$KEY_PATH" ]; then
      cat "$MNT_DIR$KEY_PATH"
      umount "$MNT_DIR" 2>/dev/null || true
      rmdir "$MNT_DIR" 2>/dev/null || true
      exit 0
    fi
    umount "$MNT_DIR" 2>/dev/null || true
  fi
  rmdir "$MNT_DIR" 2>/dev/null || true
fi

fallback_askpass
exit 0
EOF

  cat > "$tmp_hook" << 'EOF'
#!/bin/sh
PREREQ=""
prereqs() { echo "$PREREQ"; }
case "${1:-}" in
  prereqs) prereqs; exit 0 ;;
esac

. /usr/share/initramfs-tools/hook-functions

manual_add_modules usb_storage
manual_add_modules uas
manual_add_modules xhci_pci
manual_add_modules xhci_hcd
manual_add_modules ehci_pci
manual_add_modules ohci_pci
manual_add_modules ext4

copy_exec /usr/local/sbin/cleangate-cryptkey /usr/local/sbin/cleangate-cryptkey
if [ -x /sbin/blkid ]; then
  copy_exec /sbin/blkid /sbin/blkid
elif [ -x /usr/sbin/blkid ]; then
  copy_exec /usr/sbin/blkid /sbin/blkid
fi
EOF

  install -o root -g root -m 0755 "$tmp_ks" "$INITRAMFS_KEYSCRIPT_PATH"
  install -o root -g root -m 0755 "$tmp_hook" "$INITRAMFS_HOOK_PATH"
  rm -f "$tmp_ks" "$tmp_hook"
}

update_crypttab_for_backend() {
  local target_name="$1"
  local backend="$2"
  python3 - "$CRYPTTAB_PATH" "$target_name" "$backend" "$BOOTKEY_LABEL" "$BOOTKEY_FILENAME" "$BOOTKEY_TIMEOUT_SEC" "$INITRAMFS_KEYSCRIPT_PATH" << 'PYEOF'
import os
import sys

crypttab_path, target_name, backend, label, filename, timeout_sec, keyscript_path = sys.argv[1:8]

with open(crypttab_path, "r", encoding="utf-8") as fh:
    lines = fh.readlines()

updated = False
out_lines = []
for raw in lines:
    stripped = raw.strip()
    if not stripped or stripped.startswith("#"):
        out_lines.append(raw)
        continue
    parts = stripped.split()
    if len(parts) < 2 or parts[0] != target_name:
        out_lines.append(raw)
        continue

    source = parts[1]
    existing_opts = [o for o in (parts[3].split(",") if len(parts) >= 4 else ["luks"]) if o]
    cleaned_opts = [
        o for o in existing_opts
        if not o.startswith("keyfile-timeout=")
        and not o.startswith("keyscript=")
        and not o.startswith("tries=")
    ]
    if "luks" not in cleaned_opts:
        cleaned_opts.insert(0, "luks")

    if backend == "dracut":
        key_field = f"/{filename}:LABEL={label}"
        cleaned_opts.append(f"keyfile-timeout={timeout_sec}s")
    else:
        key_field = f"LABEL={label}:/{filename}:{timeout_sec}"
        cleaned_opts.append(f"keyscript={keyscript_path}")
        cleaned_opts.append("tries=4")

    out_lines.append(f"{target_name} {source} {key_field} {','.join(cleaned_opts)}\n")
    updated = True

if not updated:
    sys.stderr.write(f"[ERROR] {crypttab_path} 内の対象 '{target_name}' を更新できませんでした。\n")
    sys.exit(1)

tmp_path = f"{crypttab_path}.tmp.{os.getpid()}"
with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
    fh.writelines(out_lines)
    fh.flush()
    os.fsync(fh.fileno())
os.chmod(tmp_path, 0o644)
os.replace(tmp_path, crypttab_path)
PYEOF
}

list_valid_dracut_kernels() {
  local boot_dir="${1:-/boot}"
  local modules_dir="${2:-}"
  local running_kver="${3:-$(uname -r)}"
  if [ -z "$modules_dir" ]; then
    if [ -d /usr/lib/modules ]; then
      modules_dir="/usr/lib/modules"
    else
      modules_dir="/lib/modules"
    fi
  fi
  python3 - "$boot_dir" "$modules_dir" "$running_kver" << 'PYEOF'
import os
import sys

boot_dir, modules_dir, running_kver = sys.argv[1:4]
if not os.path.isdir(modules_dir):
    sys.exit(0)

valid = []
for name in sorted(os.listdir(modules_dir)):
    mod_path = os.path.join(modules_dir, name)
    if not os.path.isdir(mod_path):
        continue
    vmlinuz = os.path.join(boot_dir, f"vmlinuz-{name}")
    mod_dep = os.path.join(mod_path, "modules.dep")
    if os.path.isfile(vmlinuz) and os.path.isfile(mod_dep):
        valid.append(name)
    else:
        reasons = []
        if not os.path.isfile(vmlinuz):
            reasons.append(f"vmlinuz-{name} 不在")
        if not os.path.isfile(mod_dep):
            reasons.append("modules.dep 不在")
        sys.stderr.write(
            f"[WARN] 不完全な旧カーネルモジュール残骸をスキップします: {name} ({', '.join(reasons)})\n"
        )

ordered = []
if running_kver and running_kver in valid:
    ordered.append(running_kver)
for kver in valid:
    if kver not in ordered:
        ordered.append(kver)

for kver in ordered:
    print(kver)
PYEOF
}

rollback_crypttab_and_initramfs() {
  local backend="$1"
  local rollback_backup="$2"
  local remove_conf="${3:-yes}"

  if [ -n "$rollback_backup" ] && [ -f "$rollback_backup" ]; then
    cp -p "$rollback_backup" "$CRYPTTAB_PATH" || true
  elif [ -f "$CRYPTTAB_ORIG_BACKUP" ]; then
    cp -p "$CRYPTTAB_ORIG_BACKUP" "$CRYPTTAB_PATH" || true
  fi

  if [ "$remove_conf" = "yes" ]; then
    if [ "$backend" = "dracut" ]; then
      rm -f "$DRACUT_CONF_PATH" || true
    elif [ "$backend" = "initramfs-tools" ]; then
      rm -f "$INITRAMFS_HOOK_PATH" || true
    fi
  fi
}

verify_dracut_initrd_contents() {
  local kver="${1:-$(uname -r)}"
  local img="/boot/initrd.img-${kver}"
  if [ ! -f "$img" ]; then
    img="/boot/initramfs-${kver}.img"
  fi
  if ! command -v lsinitrd >/dev/null 2>&1 || [ ! -f "$img" ]; then
    return 0
  fi
  local listing
  listing="$(lsinitrd "$img" 2>/dev/null || true)"
  if [ -z "$listing" ]; then
    return 0
  fi
  local has_crypttab has_usb has_ext4 builtin_file
  has_crypttab="$(grep -qE '(^|/)etc/crypttab$' <<< "$listing" && echo "OK" || echo "未検出")"
  has_usb="$(grep -qE 'usb-storage|usb_storage' <<< "$listing" && echo "OK" || echo "未検出")"
  builtin_file="/usr/lib/modules/${kver}/modules.builtin"
  [ -f "$builtin_file" ] || builtin_file="/lib/modules/${kver}/modules.builtin"
  if grep -qE 'ext4\.ko' <<< "$listing"; then
    has_ext4="OK"
  elif [ -f "$builtin_file" ] && grep -qE '/ext4\.ko$' "$builtin_file"; then
    has_ext4="OK(builtin)"
  elif grep -qE 'fsck\.ext4|rootfstype=ext4' <<< "$listing"; then
    has_ext4="OK(builtin)"
  else
    has_ext4="未検出"
  fi
  echo "      initramfs 内容検査 ($img): crypttab=$has_crypttab / usb-storage=$has_usb / ext4=$has_ext4"
}

rebuild_initramfs_or_rollback() {
  local backend="$1"
  local rollback_backup="$2"
  local remove_conf_on_fail="${3:-yes}"

  echo "      initramfs を再生成しています（方式: $backend）..."
  if [ "$backend" = "dracut" ]; then
    local running_kver
    running_kver="$(uname -r)"
    local valid_kernels=()
    local kver
    while IFS= read -r kver; do
      [ -n "$kver" ] && valid_kernels+=("$kver")
    done < <(list_valid_dracut_kernels "/boot" "" "$running_kver")

    if [ "${#valid_kernels[@]}" -eq 0 ]; then
      echo "[ERROR] 有効なカーネル（/boot/vmlinuz-* かつ modules.dep 実在）が見つかりません。ロールバックします。" >&2
      rollback_crypttab_and_initramfs "$backend" "$rollback_backup" "$remove_conf_on_fail"
      exit 1
    fi

    local built_count=0
    local running_built=0
    for kver in "${valid_kernels[@]}"; do
      echo "      dracut 再生成中: $kver"
      local rc=0
      if [ -e "/boot/initrd.img-${kver}" ] || [ -L /boot/initrd.img ]; then
        dracut --force "/boot/initrd.img-${kver}" "$kver" || rc=$?
      else
        dracut --force --kver "$kver" || rc=$?
      fi

      if [ "$rc" -eq 0 ]; then
        built_count=$((built_count + 1))
        if [ "$kver" = "$running_kver" ]; then
          running_built=1
        fi
      else
        if [ "$kver" = "$running_kver" ]; then
          echo "[ERROR] 稼働中カーネル ($kver) の dracut initramfs 再生成に失敗しました。/etc/crypttab をロールバックします。" >&2
          rollback_crypttab_and_initramfs "$backend" "$rollback_backup" "$remove_conf_on_fail"
          exit 1
        fi
        echo "[WARN] 旧カーネル ($kver) の initramfs 再生成に失敗しましたがスキップします（稼働カーネル: $running_kver）。" >&2
      fi
    done

    if [ "$built_count" -eq 0 ] || { [ -n "$running_kver" ] && [ "$running_built" -eq 0 ]; }; then
      echo "[ERROR] 稼働中カーネル ($running_kver) の initramfs を再生成できませんでした。/etc/crypttab をロールバックします。" >&2
      rollback_crypttab_and_initramfs "$backend" "$rollback_backup" "$remove_conf_on_fail"
      exit 1
    fi
    verify_dracut_initrd_contents "$running_kver"
  elif [ "$backend" = "initramfs-tools" ]; then
    if ! update-initramfs -u -k all; then
      echo "[ERROR] update-initramfs による initramfs 再生成に失敗しました。/etc/crypttab を直前のバックアップへ戻します。" >&2
      rollback_crypttab_and_initramfs "$backend" "$rollback_backup" "$remove_conf_on_fail"
      exit 1
    fi
  else
    echo "[ERROR] initramfs 生成方式を特定できませんでした（dracut / initramfs-tools いずれも未検出）。" >&2
    rollback_crypttab_and_initramfs "$backend" "$rollback_backup" "$remove_conf_on_fail"
    exit 1
  fi
}

cryptsetup_add_key_to_slot() {
  local slot="$1"
  local luks_dev="$2"
  local key_file="$3"
  local help_out
  help_out="$(cryptsetup luksAddKey --help 2>&1 || true)"
  if grep -q -- '--new-key-slot' <<< "$help_out"; then
    cryptsetup luksAddKey --new-key-slot "$slot" "$luks_dev" "$key_file"
  else
    cryptsetup luksAddKey --key-slot "$slot" "$luks_dev" "$key_file"
  fi
}

detect_connected_bootkey_usb_meta() {
  local lsblk_json
  lsblk_json="$(lsblk -J -o NAME,PATH,TYPE,LABEL,VENDOR,MODEL,SERIAL)"
  python3 - "$lsblk_json" "$BOOTKEY_LABEL" << 'PYEOF'
import json
import sys

data = json.loads(sys.argv[1])
target_label = sys.argv[2]

def walk(nodes, parent=None):
    for n in nodes:
        if str(n.get("label") or "") == target_label:
            src = parent if parent is not None else n
            vendor = str(src.get("vendor") or n.get("vendor") or "").strip()
            model = str(src.get("model") or n.get("model") or "").strip()
            serial = str(src.get("serial") or n.get("serial") or "").strip()
            print("\t".join((vendor, model, serial)))
            return True
        if walk(n.get("children") or [], n):
            return True
    return False

walk(data.get("blockdevices") or [])
PYEOF
}

list_safe_usb_candidates() {
  local luks_dev="$1"
  local lsblk_json
  lsblk_json="$(lsblk -J -b -o NAME,KNAME,PATH,TYPE,TRAN,RM,SIZE,MODEL,SERIAL,VENDOR,MOUNTPOINTS,PKNAME)"
  python3 - "$lsblk_json" "$luks_dev" << 'PYEOF'
import json
import os
import sys

data = json.loads(sys.argv[1])
luks_real = os.path.realpath(sys.argv[2])

def walk_devices(nodes, top_path=None):
    for n in nodes:
        p = n.get("path") or f"/dev/{n.get('name', '')}"
        cur_top = p if top_path is None else top_path
        yield n, cur_top
        for ch in n.get("children") or []:
            yield from walk_devices([ch], cur_top)

protected_tops = set()
for node, top in walk_devices(data.get("blockdevices") or []):
    path = node.get("path") or f"/dev/{node.get('name', '')}"
    if os.path.realpath(path) == luks_real:
        protected_tops.add(top)
    mps = node.get("mountpoints") or []
    for mp in mps:
        if mp in ("/", "/boot", "/boot/efi", "/var", "/home"):
            protected_tops.add(top)

candidates = []
for dev in data.get("blockdevices") or []:
    if dev.get("type") != "disk":
        continue
    path = dev.get("path") or f"/dev/{dev.get('name', '')}"
    if path in protected_tops:
        continue
    tran = str(dev.get("tran") or "").lower()
    rm = dev.get("rm")
    is_rm = rm in (True, 1, "1", "true", "True")
    if tran != "usb" or not is_rm:
        continue
    size_bytes = int(dev.get("size") or 0)
    size_gb = size_bytes / (1024 ** 3)
    vendor = str(dev.get("vendor") or "").strip()
    model = str(dev.get("model") or "").strip()
    serial = str(dev.get("serial") or "").strip()
    candidates.append((path, f"{size_gb:.1f}GB", vendor, model, serial))

for row in candidates:
    print("\t".join(row))
PYEOF
}

record_ledger_entry() {
  local action="$1"
  local slot="$2"
  local role="${3:-}"
  local memo="${4:-}"
  local usb_vendor="${5:-}"
  local usb_model="${6:-}"
  local usb_serial="${7:-}"
  local luks_dev="${8:-}"

  ensure_state_dirs
  python3 - "$LEDGER_PATH" "$action" "$slot" "$role" "$memo" "$usb_vendor" "$usb_model" "$usb_serial" "$luks_dev" << 'PYEOF'
from datetime import datetime, timezone, timedelta
import json
import os
import sys

path, action, slot_str, role, memo, vendor, model, serial, luks_dev = sys.argv[1:10]
slot = int(slot_str)
jst = timezone(timedelta(hours=9))
now_iso = datetime.now(jst).strftime("%Y-%m-%dT%H:%M:%S+09:00")

ledger = {"schema_version": 1, "luks_device": luks_dev, "slots": {}}
if os.path.isfile(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict):
            ledger.update(loaded)
        else:
            sys.stderr.write(f"[WARN] 台帳ファイル形式が不正のため初期化します: {path}\n")
    except Exception as exc:
        sys.stderr.write(f"[WARN] 既存台帳 {path} の読込に失敗しました ({exc})。新規構造で上書きします。\n")

slots = ledger.setdefault("slots", {})
if action == "enroll":
    slots[str(slot)] = {
        "slot": slot,
        "role": role,
        "status": "active",
        "memo": memo,
        "usb_vendor": vendor,
        "usb_model": model,
        "usb_serial": serial,
        "enrolled_at": now_iso,
        "revoked_at": "",
    }
elif action == "revoke":
    entry = slots.get(str(slot), {"slot": slot, "role": "unknown", "memo": ""})
    entry["status"] = "revoked"
    entry["revoked_at"] = now_iso
    slots[str(slot)] = entry

if luks_dev:
    ledger["luks_device"] = luks_dev

tmp_path = f"{path}.tmp.{os.getpid()}"
with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
    json.dump(ledger, fh, ensure_ascii=False, indent=2)
    fh.write("\n")
    fh.flush()
    os.fsync(fh.fileno())
os.chmod(tmp_path, 0o600)
os.replace(tmp_path, path)
PYEOF
}

cmd_status() {
  local target_opt="${1:-}"
  local backend
  backend="$(detect_initramfs_backend)"

  echo "=== AI CleanGate 起動鍵 USB ステータス ==="
  echo "initramfs 方式 : $backend"
  echo "ラベル規約     : LABEL=$BOOTKEY_LABEL (鍵ファイル: /$BOOTKEY_FILENAME / タイムアウト: ${BOOTKEY_TIMEOUT_SEC}s)"
  echo ""

  if [ -f "$CRYPTTAB_PATH" ]; then
    echo "--- /etc/crypttab ---"
    cat "$CRYPTTAB_PATH"
  else
    echo "--- /etc/crypttab ---"
    echo "(なし)"
  fi
  echo ""

  local entry target source key opts luks_dev active_slots
  if entry="$(resolve_crypttab_entry "$target_opt" 2>/dev/null)"; then
    IFS=$'\t' read -r target source key opts <<< "$entry"
    echo "対象マッパー   : $target ($source)"
    if luks_dev="$(resolve_source_device "$source" 2>/dev/null)"; then
      echo "LUKS デバイス  : $luks_dev"
      if [ "$(id -u)" -eq 0 ]; then
        active_slots="$(get_active_luks_slots "$luks_dev")"
        echo "有効スロット   : $active_slots （スロット 0 ＝ 手動パスフレーズ永久保護）"
      else
        echo "有効スロット   : (確認するには sudo で実行してください)"
      fi
    fi
  fi

  echo ""
  echo "--- 設定ファイル ---"
  printf "  udev ルール (%s) : %s\n" "$UDEV_RULE_PATH" "$([ -f "$UDEV_RULE_PATH" ] && echo "配置済み" || echo "未配置")"
  printf "  dracut 設定 (%s) : %s\n" "$DRACUT_CONF_PATH" "$([ -f "$DRACUT_CONF_PATH" ] && echo "配置済み" || echo "未配置")"
  printf "  keyscript   (%s) : %s\n" "$INITRAMFS_KEYSCRIPT_PATH" "$([ -x "$INITRAMFS_KEYSCRIPT_PATH" ] && echo "配置済み" || echo "未配置")"
  printf "  初期退避    (%s) : %s\n" "$CRYPTTAB_ORIG_BACKUP" "$([ -f "$CRYPTTAB_ORIG_BACKUP" ] && echo "保存済み" || echo "未保存")"

  echo ""
  echo "--- 起動鍵 USB マウント確認（通常は未マウントが空で正常） ---"
  local mounted_bootkey
  mounted_bootkey="$(lsblk -nr -o NAME,LABEL,MOUNTPOINT | awk -v lbl="$BOOTKEY_LABEL" '$2==lbl && $3!="" {print}')"
  if [ -z "$mounted_bootkey" ]; then
    echo "(未マウント：正常)"
  else
    echo "[WARN] 起動鍵 USB がマウントされています: $mounted_bootkey"
  fi

  echo ""
  echo "--- 管理台帳 ($LEDGER_PATH) ---"
  if [ -f "$LEDGER_PATH" ]; then
    cat "$LEDGER_PATH"
  else
    echo "(未登録)"
  fi
}

cmd_enroll() {
  require_root
  require_cmd cryptsetup lsblk blkid sfdisk mkfs.ext4 udevadm python3

  local role=""
  local memo=""
  local requested_slot=""
  local target_opt=""

  while [ $# -gt 0 ]; do
    case "$1" in
      --role) role="${2:-}"; shift 2 ;;
      --memo) memo="${2:-}"; shift 2 ;;
      --slot) requested_slot="${2:-}"; shift 2 ;;
      --target) target_opt="${2:-}"; shift 2 ;;
      *) echo "[ERROR] 不明なオプション: $1" >&2; usage; exit 1 ;;
    esac
  done

  if [ "$role" != "primary" ] && [ "$role" != "spare" ]; then
    echo "[ERROR] --role には primary（正鍵）または spare（予備合鍵）を指定してください。" >&2
    exit 1
  fi

  local backend
  backend="$(detect_initramfs_backend)"
  if [ "$backend" = "unknown" ]; then
    echo "[ERROR] dracut / initramfs-tools のいずれも検出できませんでした。" >&2
    exit 1
  fi

  local entry target source key opts luks_dev active_slots slot
  entry="$(resolve_crypttab_entry "$target_opt")"
  IFS=$'\t' read -r target source key opts <<< "$entry"
  luks_dev="$(resolve_source_device "$source")"

  if ! cryptsetup isLuks "$luks_dev"; then
    echo "[ERROR] $luks_dev は LUKS ボリュームではありません。" >&2
    exit 1
  fi

  assert_slot0_enabled "$luks_dev"
  active_slots="$(get_active_luks_slots "$luks_dev")"
  slot="$(pick_free_slot "$active_slots" "$role" "$requested_slot")"

  echo "=== AI CleanGate 起動鍵 USB 登録（role=$role / slot=$slot / initramfs=$backend） ==="
  echo "対象 LUKS デバイス : $luks_dev ($target)"
  echo "現在の有効スロット : $active_slots"
  echo ""

  local cand_lines=()
  while IFS= read -r line; do
    [ -n "$line" ] && cand_lines+=("$line")
  done < <(list_safe_usb_candidates "$luks_dev")

  if [ "${#cand_lines[@]}" -eq 0 ]; then
    echo "[ERROR] 初期化可能なリムーバブル USB メモリが見つかりません。" >&2
    echo "        起動鍵にする市販 USB メモリを挿してから再実行してください。" >&2
    exit 1
  fi

  echo "検出されたリムーバブル USB 候補（内蔵 SSD・システムディスクは除外済み）:"
  local idx=1
  local c_path c_size c_vendor c_model c_serial
  for row in "${cand_lines[@]}"; do
    IFS=$'\t' read -r c_path c_size c_vendor c_model c_serial <<< "$row"
    printf "  [%d] %-12s %8s  %s %s (S/N: %s)\n" "$idx" "$c_path" "$c_size" "$c_vendor" "$c_model" "${c_serial:-不明}"
    idx=$((idx + 1))
  done

  local pick="1"
  if [ "${#cand_lines[@]}" -gt 1 ]; then
    read -r -p "起動鍵として初期化する USB の番号を入力 (1-${#cand_lines[@]}): " pick
  else
    read -r -p "上記の USB [1] を起動鍵として初期化します。番号 1 を入力してください: " pick
  fi

  if ! [[ "$pick" =~ ^[0-9]+$ ]] || [ "$pick" -lt 1 ] || [ "$pick" -gt "${#cand_lines[@]}" ]; then
    echo "[ERROR] 無効な選択のため中止しました。" >&2
    exit 1
  fi

  local chosen="${cand_lines[$((pick - 1))]}"
  IFS=$'\t' read -r c_path c_size c_vendor c_model c_serial <<< "$chosen"

  echo ""
  echo "========================================================================"
  echo "[警告] 以下の USB メモリ内の全データを完全消去し、起動鍵専用 (ext4) へ初期化します："
  echo "  デバイス : $c_path ($c_size)"
  echo "  製品情報 : $c_vendor $c_model (S/N: ${c_serial:-不明})"
  echo "  登録先   : LUKS スロット $slot（スロット 0 の手動パスフレーズは維持）"
  echo "========================================================================"
  local confirm
  read -r -p "続行するには大文字で YES と入力してください: " confirm
  if [ "$confirm" != "YES" ]; then
    echo "中止しました。"
    exit 0
  fi

  # EXIT trap から参照するため関数 local 変数ではなくグローバル変数で一時資産を管理する
  _BOOTKEY_ENROLL_TMP_DIR="$(mktemp -d)"
  chmod 0700 "$_BOOTKEY_ENROLL_TMP_DIR"
  _BOOTKEY_ENROLL_TMP_KEY="$_BOOTKEY_ENROLL_TMP_DIR/$BOOTKEY_FILENAME"
  _BOOTKEY_ENROLL_TMP_MNT="$_BOOTKEY_ENROLL_TMP_DIR/mnt"
  mkdir -p "$_BOOTKEY_ENROLL_TMP_MNT"
  trap _cleanup_bootkey_enroll_tmp EXIT

  echo "[1/6] USB メモリの既存マウントを解除し、GPT + ext4 (LABEL=$BOOTKEY_LABEL) で初期化しています..."
  while IFS= read -r mp; do
    [ -n "$mp" ] && umount "$mp" 2>/dev/null || true
  done < <(lsblk -nr -o MOUNTPOINT "$c_path")

  if command -v wipefs >/dev/null 2>&1; then
    wipefs -a "$c_path" >/dev/null 2>&1 || true
  fi
  printf 'label: gpt\n,,L\n' | sfdisk --wipe always --wipe-partitions always "$c_path" >/dev/null
  partprobe "$c_path" 2>/dev/null || true
  udevadm settle

  local usb_part=""
  for _ in $(seq 1 20); do
    usb_part="$(lsblk -nr -o PATH,TYPE "$c_path" | awk '$2=="part" && !found {print $1; found=1}')"
    if [ -n "$usb_part" ] && [ -b "$usb_part" ]; then
      break
    fi
    sleep 0.5
  done
  if [ -z "$usb_part" ] || [ ! -b "$usb_part" ]; then
    echo "[ERROR] 作成した USB パーティションを検出できませんでした: $c_path" >&2
    exit 1
  fi

  mkfs.ext4 -F -q -L "$BOOTKEY_LABEL" "$usb_part"

  echo "[2/6] 4096 バイトの高エントロピー鍵ファイルを生成して USB へ書き込んでいます..."
  dd if=/dev/urandom of="$_BOOTKEY_ENROLL_TMP_KEY" bs=4096 count=1 status=none
  chmod 0400 "$_BOOTKEY_ENROLL_TMP_KEY"

  mount -t ext4 "$usb_part" "$_BOOTKEY_ENROLL_TMP_MNT"
  install -o root -g root -m 0400 "$_BOOTKEY_ENROLL_TMP_KEY" "$_BOOTKEY_ENROLL_TMP_MNT/$BOOTKEY_FILENAME"
  sync
  umount "$_BOOTKEY_ENROLL_TMP_MNT"

  echo "[3/6] LUKS スロット $slot へ起動鍵を登録します（現在の手動パスフレーズを入力してください）..."
  cryptsetup_add_key_to_slot "$slot" "$luks_dev" "$_BOOTKEY_ENROLL_TMP_KEY"

  echo "      登録した起動鍵での復号テストを実施しています..."
  if ! cryptsetup open --test-passphrase --key-file "$_BOOTKEY_ENROLL_TMP_KEY" "$luks_dev"; then
    echo "[ERROR] 登録鍵の復号テストに失敗しました。スロット $slot をロールバック削除します。" >&2
    cryptsetup luksKillSlot "$luks_dev" "$slot" || true
    exit 1
  fi
  assert_slot0_enabled "$luks_dev"

  echo "[4/6] udev ルール ($UDEV_RULE_PATH) を配置し、OS 起動後の非表示化を有効にしています..."
  write_udev_rule

  echo "[5/6] /etc/crypttab および initramfs ($backend) を更新しています..."
  local bak_path
  bak_path="$(backup_crypttab_once_and_stamped)"
  if [ "$backend" = "dracut" ]; then
    write_dracut_conf
  else
    write_initramfs_tools_helpers
  fi
  update_crypttab_for_backend "$target" "$backend"
  rebuild_initramfs_or_rollback "$backend" "$bak_path"

  echo "[6/6] ローカル管理台帳 ($LEDGER_PATH) へメタデータを記録しています（鍵本体は保存しません）..."
  record_ledger_entry "enroll" "$slot" "$role" "$memo" "$c_vendor" "$c_model" "$c_serial" "$luks_dev"

  _cleanup_bootkey_enroll_tmp
  trap - EXIT

  echo ""
  echo "[完了] 起動鍵 USB（role=$role / スロット $slot）の登録が完了しました！"
  echo "  次の実機テストを必ず 2 パターン実施してください："
  echo "    1. 起動鍵 USB を【挿した状態】で再起動 ➔ パスフレーズ入力なしで自動復号されること"
  echo "    2. 起動鍵 USB を【抜いた状態】で再起動 ➔ 約 ${BOOTKEY_TIMEOUT_SEC} 秒後に手動パスフレーズ入力画面へ遷移し起動できること"
  echo "    3. OS 起動後、ファイル管理・CleanGate の USB 一覧に起動鍵 USB が表示されないこと"
}

cmd_sync() {
  require_root
  require_cmd cryptsetup lsblk blkid udevadm python3

  local requested_slot=""
  local role=""
  local memo=""
  local target_opt=""

  while [ $# -gt 0 ]; do
    case "$1" in
      --slot) requested_slot="${2:-}"; shift 2 ;;
      --role) role="${2:-}"; shift 2 ;;
      --memo) memo="${2:-}"; shift 2 ;;
      --target) target_opt="${2:-}"; shift 2 ;;
      *) echo "[ERROR] 不明なオプション: $1" >&2; usage; exit 1 ;;
    esac
  done

  if [ -n "$role" ] && [ "$role" != "primary" ] && [ "$role" != "spare" ]; then
    echo "[ERROR] --role には primary（正鍵）または spare（予備合鍵）を指定してください。" >&2
    exit 1
  fi

  local backend
  backend="$(detect_initramfs_backend)"
  if [ "$backend" = "unknown" ]; then
    echo "[ERROR] dracut / initramfs-tools のいずれも検出できませんでした。" >&2
    exit 1
  fi

  local entry target source key opts luks_dev active_slots
  entry="$(resolve_crypttab_entry "$target_opt")"
  IFS=$'\t' read -r target source key opts <<< "$entry"
  luks_dev="$(resolve_source_device "$source")"

  if ! cryptsetup isLuks "$luks_dev"; then
    echo "[ERROR] $luks_dev は LUKS ボリュームではありません。" >&2
    exit 1
  fi

  assert_slot0_enabled "$luks_dev"
  active_slots="$(get_active_luks_slots "$luks_dev")"

  local non_zero_slots=()
  local s
  for s in $active_slots; do
    if [ "$s" -ne 0 ]; then
      non_zero_slots+=("$s")
    fi
  done
  if [ "${#non_zero_slots[@]}" -eq 0 ]; then
    echo "[ERROR] 起動鍵用の LUKS スロット（1〜7）がまだ登録されていません。先に 'enroll' を実行してください。" >&2
    exit 1
  fi

  local sync_slot=""
  if [ -n "$requested_slot" ]; then
    if ! [[ "$requested_slot" =~ ^[0-9]+$ ]] || [ "$requested_slot" -lt 1 ] || [ "$requested_slot" -gt 7 ]; then
      echo "[ERROR] --slot には 1〜7 の整数を指定してください: $requested_slot" >&2
      exit 1
    fi
    if ! [[ " $active_slots " == *" $requested_slot "* ]]; then
      echo "[ERROR] 指定スロット $requested_slot は現在有効ではありません（有効スロット: $active_slots）。" >&2
      exit 1
    fi
    sync_slot="$requested_slot"
  elif [ "${#non_zero_slots[@]}" -eq 1 ]; then
    sync_slot="${non_zero_slots[0]}"
  fi

  echo "=== AI CleanGate 起動鍵 USB 設定再適用 ＆ 台帳同期 (initramfs=$backend) ==="
  echo "対象 LUKS デバイス : $luks_dev ($target)"
  echo "現在の有効スロット : $active_slots"
  echo ""

  echo "[1/4] udev ルール ($UDEV_RULE_PATH) を再適用しています..."
  write_udev_rule

  echo "[2/4] /etc/crypttab および initramfs ($backend) 設定を再適用しています..."
  local bak_path
  bak_path="$(backup_crypttab_once_and_stamped)"
  if [ "$backend" = "dracut" ]; then
    write_dracut_conf
  else
    write_initramfs_tools_helpers
  fi
  update_crypttab_for_backend "$target" "$backend"

  echo "[3/4] 有効カーネルの initramfs を再生成しています..."
  rebuild_initramfs_or_rollback "$backend" "$bak_path"

  echo "[4/4] ローカル管理台帳 ($LEDGER_PATH) を確認・同期しています..."
  if [ -n "$sync_slot" ]; then
    local resolved_role="$role"
    if [ -z "$resolved_role" ]; then
      if [ "$sync_slot" -eq 1 ]; then
        resolved_role="primary"
      else
        resolved_role="spare"
      fi
    fi
    local usb_meta="" u_vendor="" u_model="" u_serial=""
    usb_meta="$(detect_connected_bootkey_usb_meta 2>/dev/null || true)"
    if [ -n "$usb_meta" ]; then
      IFS=$'\t' read -r u_vendor u_model u_serial <<< "$usb_meta"
    fi
    record_ledger_entry "enroll" "$sync_slot" "$resolved_role" "$memo" "$u_vendor" "$u_model" "$u_serial" "$luks_dev"
    echo "      スロット $sync_slot ($resolved_role) を管理台帳へ記録しました。"
  else
    echo "      複数の起動鍵スロットが有効なため、台帳登録を行う場合は --slot N を指定してください。"
  fi

  echo ""
  echo "[完了] 起動鍵 USB の自動復号設定および initramfs の同期が完了しました！"
  echo "  次の実機テストを必ず 2 パターン実施してください："
  echo "    1. 起動鍵 USB を【挿した状態】で再起動 ➔ パスフレーズ入力なしで自動復号されること"
  echo "    2. 起動鍵 USB を【抜いた状態】で再起動 ➔ 約 ${BOOTKEY_TIMEOUT_SEC} 秒後に手動パスフレーズ入力画面へ遷移し起動できること"
  echo "    3. OS 起動後、ファイル管理・CleanGate の USB 一覧に起動鍵 USB が表示されないこと"
}

cmd_revoke() {
  require_root
  require_cmd cryptsetup python3

  local slot="${1:-}"
  shift || true
  local target_opt=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --target) target_opt="${2:-}"; shift 2 ;;
      *) echo "[ERROR] 不明なオプション: $1" >&2; usage; exit 1 ;;
    esac
  done

  if ! [[ "$slot" =~ ^[0-9]+$ ]]; then
    echo "[ERROR] 無効化するスロット番号（1〜7）を指定してください。" >&2
    exit 1
  fi
  if [ "$slot" -eq 0 ]; then
    echo "[ERROR] スロット 0（手動パスフレーズ）は永久保護領域のため無効化できません。" >&2
    exit 1
  fi
  if [ "$slot" -lt 1 ] || [ "$slot" -gt 7 ]; then
    echo "[ERROR] スロット番号は 1〜7 の範囲で指定してください: $slot" >&2
    exit 1
  fi

  local entry target source key opts luks_dev active_slots slot_count
  entry="$(resolve_crypttab_entry "$target_opt")"
  IFS=$'\t' read -r target source key opts <<< "$entry"
  luks_dev="$(resolve_source_device "$source")"

  assert_slot0_enabled "$luks_dev"
  active_slots="$(get_active_luks_slots "$luks_dev")"
  if ! [[ " $active_slots " == *" $slot "* ]]; then
    echo "[ERROR] スロット $slot は現在有効ではありません（有効スロット: $active_slots）。" >&2
    exit 1
  fi

  slot_count="$(echo "$active_slots" | wc -w)"
  if [ "$slot_count" -le 1 ]; then
    echo "[ERROR] 最後の有効スロットは削除できません（現在: $active_slots）。" >&2
    exit 1
  fi

  echo "=== AI CleanGate 起動鍵スロット無効化 (LUKS スロット $slot) ==="
  echo "対象デバイス : $luks_dev ($target)"
  echo "有効スロット : $active_slots"
  local confirm
  read -r -p "スロット $slot を完全に無効化します。続行するには YES と入力してください: " confirm
  if [ "$confirm" != "YES" ]; then
    echo "中止しました。"
    exit 0
  fi

  echo "承認のため、有効な手動パスフレーズ（スロット 0）を入力してください..."
  cryptsetup luksKillSlot "$luks_dev" "$slot"
  assert_slot0_enabled "$luks_dev"
  record_ledger_entry "revoke" "$slot" "" "" "" "" "" "$luks_dev"

  echo ""
  echo "[完了] LUKS スロット $slot を無効化しました（紛失した旧 USB では今後復号できません）。"
  echo "       新しい起動鍵 USB を発行する場合は 'enroll' を実行してください。"
}

cmd_disable() {
  require_root
  require_cmd python3

  local target_opt=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --target) target_opt="${2:-}"; shift 2 ;;
      *) echo "[ERROR] 不明なオプション: $1" >&2; usage; exit 1 ;;
    esac
  done

  local backend
  backend="$(detect_initramfs_backend)"
  echo "=== AI CleanGate 起動鍵 USB 自動復号設定のロールバック（手動パスフレーズ運用へ戻す） ==="

  local bak_path
  bak_path="$(backup_crypttab_once_and_stamped)"

  if [ -f "$CRYPTTAB_ORIG_BACKUP" ]; then
    cp -p "$CRYPTTAB_ORIG_BACKUP" "$CRYPTTAB_PATH"
    echo "[1/3] /etc/crypttab を初期バックアップ ($CRYPTTAB_ORIG_BACKUP) から復元しました。"
  else
    local entry target source key opts
    entry="$(resolve_crypttab_entry "$target_opt")"
    IFS=$'\t' read -r target source key opts <<< "$entry"
    python3 - "$CRYPTTAB_PATH" "$target" << 'PYEOF'
import os
import sys

crypttab_path, target_name = sys.argv[1], sys.argv[2]
with open(crypttab_path, "r", encoding="utf-8") as fh:
    lines = fh.readlines()

out = []
for raw in lines:
    stripped = raw.strip()
    if not stripped or stripped.startswith("#"):
        out.append(raw)
        continue
    parts = stripped.split()
    if len(parts) >= 2 and parts[0] == target_name:
        existing_opts = [o for o in (parts[3].split(",") if len(parts) >= 4 else ["luks"]) if o]
        cleaned = [
            o for o in existing_opts
            if not o.startswith("keyfile-timeout=")
            and not o.startswith("keyscript=")
            and not o.startswith("tries=")
        ]
        if "luks" not in cleaned:
            cleaned.insert(0, "luks")
        out.append(f"{parts[0]} {parts[1]} none {','.join(cleaned)}\n")
    else:
        out.append(raw)

tmp_path = f"{crypttab_path}.tmp.{os.getpid()}"
with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
    fh.writelines(out)
    fh.flush()
    os.fsync(fh.fileno())
os.chmod(tmp_path, 0o644)
os.replace(tmp_path, crypttab_path)
PYEOF
    echo "[1/3] /etc/crypttab の自動復号オプションを解除しました。"
  fi

  echo "[2/3] udev ルールおよび initramfs 補助ファイルを削除しています..."
  rm -f "$UDEV_RULE_PATH" "$DRACUT_CONF_PATH" "$INITRAMFS_HOOK_PATH" "$INITRAMFS_KEYSCRIPT_PATH"
  udevadm control --reload-rules 2>/dev/null || true

  echo "[3/3] initramfs を再生成しています..."
  rebuild_initramfs_or_rollback "$backend" "$bak_path" "no"

  echo ""
  echo "[完了] 自動復号設定を解除しました（次回起動から従来の手動パスフレーズ入力になります）。"
  echo "       ※LUKS 内の追加スロット自体も消す場合は 'revoke <slot>' を実行してください。"
}

SUBCMD="${1:-}"
shift || true

case "$SUBCMD" in
  status)
    TARGET_ARG=""
    if [ "${1:-}" = "--target" ]; then
      TARGET_ARG="${2:-}"
    fi
    cmd_status "$TARGET_ARG"
    ;;
  enroll)
    cmd_enroll "$@"
    ;;
  sync)
    cmd_sync "$@"
    ;;
  revoke)
    cmd_revoke "$@"
    ;;
  disable)
    cmd_disable "$@"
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
