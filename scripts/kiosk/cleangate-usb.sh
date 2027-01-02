#!/usr/bin/env bash
# AI CleanGate キオスク保守ツール: cg-admin 専用 USB マウント／安全アンマウントスクリプト
#
# 保守管理者 (cg-admin) が評価機・納品機でデータ交換用／システム更新用 USB メモリを
# 安全にマウント・アンマウントするための統合 CLI（配置先: /usr/local/sbin/cleangate-usb）。
#
# 主な安全機能:
# - USBGuard で block 中の未登録システム USB を一時許可（再起動または umount 時に自動再ブロック）
# - 承認済みデータ交換用 USB に対して umount を実行しても恒久承認ルールを維持したまま安全解除
# - 純粋マスストレージ（08:06:50 / 08:06:62）のみ対象（BadUSB HID 併設・USB-NIC・カメラ/BT は厳格拒否）
# - 起動鍵 USB（LABEL=CG_BOOTKEY および /etc/cleangate/bootkey-slots.json 登録シリアル）は完全除外
# - マウントは /run/cleangate-usb/<LABEL> へ noexec,nosuid,nodev 権限で実行
# - アンマウントは sync → 同期 umount（ダーティビット解除）→ udisksctl power-off → 一時許可再ブロックを一括実行
#
# Usage:
#   sudo cleangate-usb mount [--id <usbguard-id>] [--dev <sda1>] [--non-interactive]
#   sudo cleangate-usb umount [<対象パス|ラベル|デバイス>] [--all] [--keep-allow] [--non-interactive]
#   sudo cleangate-usb status
#   cleangate-usb --help

set -euo pipefail

MOUNT_BASE="/run/cleangate-usb"
MOUNT_HELPER="/usr/local/sbin/cleangate-usb-mount"
STATE_FILE="/run/cleangate-usb.state"
LEGACY_STATE_FILE="/run/cleangate-sysusb.state"
BOOTKEY_LEDGER="/etc/cleangate/bootkey-slots.json"
SVC_USER="streamlit-svc"

usage() {
  cat <<'EOF'
AI CleanGate 保守用 USB マウント／アンマウントツール (cleangate-usb)

使い方:
  sudo cleangate-usb mount [オプション]
      データ交換用・システム更新用 USB を検出して /run/cleangate-usb/<LABEL> へ安全にマウントする。
      USBGuard で block 中の場合は今回限りの一時許可（allow-device）を行い、
      umount 実行時または再起動時に自動で不許可（block）へ戻す。
      オプション:
        --id <番号>         USBGuard のデバイス番号を明示指定
        --dev <デバイス>    ブロックデバイス名（例: sda1）を明示指定
        --non-interactive   対話選択せず単一候補のみ自動実行

  sudo cleangate-usb umount [<対象>] [オプション]
      /run/cleangate-usb/<LABEL> の USB を sync → 同期 umount（ダーティビット解除）→
      電源断（udisksctl power-off）し、一時許可した USBGuard ルールを自動で再ブロックする
      （承認済みデータ交換用 USB の恒久許可ルールは維持）。
      対象には マウントパス・ラベル名・デバイス名（例: sda1）を指定可能（単一時は省略可）。
      オプション:
        --all               /run/cleangate-usb 配下の全 USB を安全にアンマウント
        --keep-allow        一時許可した USBGuard デバイスを再ブロックせず維持
        --non-interactive   対話選択を無効化

  sudo cleangate-usb status
      現在の /run/cleangate-usb マウント状況・USB ブロックデバイス・USBGuard 状態を表示する。

  cleangate-usb -h | --help
      このヘルプを表示して終了する。
EOF
}

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください（例: sudo cleangate-usb mount）。" >&2
    exit 1
  fi
}

migrate_legacy_state() {
  if [ "$(id -u)" -eq 0 ] && [ -f "$LEGACY_STATE_FILE" ] && [ ! -L "$LEGACY_STATE_FILE" ]; then
    if [ ! -f "$STATE_FILE" ]; then
      mv -f "$LEGACY_STATE_FILE" "$STATE_FILE" 2>/dev/null || true
      chmod 0600 "$STATE_FILE" 2>/dev/null || true
    else
      rm -f "$LEGACY_STATE_FILE" 2>/dev/null || true
    fi
  fi
}

# 現在の USB 接続・USBGuard・マウント状態を JSON で取得する（読取専用）
collect_usb_snapshot() {
  local usbguard_out=""
  local lsblk_out=""
  local findmnt_out=""
  if command -v usbguard >/dev/null 2>&1; then
    usbguard_out="$(usbguard list-devices 2>/dev/null || true)"
  fi
  if command -v lsblk >/dev/null 2>&1; then
    lsblk_out="$(lsblk -J -o NAME,KNAME,PKNAME,TRAN,TYPE,FSTYPE,LABEL,MOUNTPOINT,RM 2>/dev/null || true)"
  fi
  if command -v findmnt >/dev/null 2>&1; then
    findmnt_out="$(findmnt -rn -o TARGET,SOURCE,FSTYPE 2>/dev/null || true)"
  fi

  python3 - "$BOOTKEY_LEDGER" "$MOUNT_BASE" "$STATE_FILE" "$usbguard_out" "$lsblk_out" "$findmnt_out" <<'PYEOF'
import json
from pathlib import Path
import re
import sys

bootkey_ledger = Path(sys.argv[1])
mount_base = sys.argv[2].rstrip("/")
state_file = Path(sys.argv[3])
usbguard_out = sys.argv[4]
lsblk_out = sys.argv[5]
findmnt_out = sys.argv[6]

ALLOWED_STORAGE_IFACES = {"08:06:50", "08:06:62"}
SUPPORTED_FS = {"exfat", "vfat", "ntfs", "ntfs3"}

bootkey_serials: set[str] = set()
if bootkey_ledger.is_file():
    try:
        data = json.loads(bootkey_ledger.read_text(encoding="utf-8"))
        slots = data.get("slots") if isinstance(data, dict) else {}
        if isinstance(slots, dict):
            for entry in slots.values():
                if isinstance(entry, dict):
                    ser = str(entry.get("usb_serial") or entry.get("serial") or "").strip()
                    if ser:
                        bootkey_serials.add(ser)
    except Exception:
        pass

temp_allowed: list[dict] = []
if state_file.is_file():
    try:
        loaded = json.loads(state_file.read_text(encoding="utf-8"))
        if isinstance(loaded, list):
            temp_allowed = [x for x in loaded if isinstance(x, dict)]
    except Exception:
        pass
temp_allowed_ids = {str(x.get("usbguard_id") or "") for x in temp_allowed}

# 1. USBGuard デバイス一覧から純粋マスストレージ（非起動鍵）を抽出
#    引用符内リテラル（攻撃者が偽装可能な name / serial 等）を 1 トークンとして分離し、
#    実 with-interface / id / serial / via-port のみを厳密抽出する
_TOKEN_RE = re.compile(r'"(?:\\.|[^"\\])*"|\{[^}]*\}|\S+')

def _parse_usbguard_rest(rest: str) -> dict:
    tokens = _TOKEN_RE.findall(rest)
    vid_pid = ""
    serial = ""
    name = "-"
    via_port = ""
    ifaces: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        if tok == "id" and not vid_pid and re.fullmatch(r"[0-9a-fA-F]{4}:[0-9a-fA-F]{4}", nxt):
            vid_pid = nxt.lower()
            i += 2
            continue
        if tok in {"serial", "name", "via-port"} and len(nxt) >= 2 and nxt.startswith('"') and nxt.endswith('"'):
            val = nxt[1:-1].replace('\\"', '"').replace('\\\\', '\\').strip()
            if tok == "serial" and not serial:
                serial = val
            elif tok == "name" and name == "-":
                name = val or "-"
            elif tok == "via-port" and not via_port:
                via_port = val
            i += 2
            continue
        if tok == "with-interface" and nxt:
            if nxt.startswith("{") and nxt.endswith("}"):
                ifaces = sorted(
                    set(
                        x.lower()
                        for x in nxt[1:-1].split()
                        if re.fullmatch(r"[0-9a-fA-F]{2}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}", x)
                    )
                )
            elif re.fullmatch(r"[0-9a-fA-F]{2}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}", nxt):
                ifaces = [nxt.lower()]
            i += 2
            continue
        i += 1
    return {
        "vid_pid": vid_pid,
        "serial": serial,
        "name": name,
        "via_port": via_port,
        "interfaces": ifaces,
    }

blocked_storage: list[dict] = []
allowed_storage: list[dict] = []
for raw_line in usbguard_out.splitlines():
    s = raw_line.strip()
    m_head = re.match(r"^(\d+):\s+(allow|block|reject)\s+(.*)$", s)
    if not m_head:
        continue
    dev_id, target, rest = m_head.group(1), m_head.group(2), m_head.group(3)
    parsed = _parse_usbguard_rest(rest)
    vid_pid = parsed["vid_pid"]
    serial = parsed["serial"]
    name = parsed["name"]
    via_port = parsed["via_port"]
    ifaces = parsed["interfaces"]
    if not vid_pid:
        continue
    # 純粋マスストレージ（08:06:50 / 08:06:62）のみ対象。HID 併設 BadUSB 等は厳格除外
    if not ifaces or not set(ifaces).issubset(ALLOWED_STORAGE_IFACES):
        continue
    if serial and serial in bootkey_serials:
        continue
    rec = {
        "id": dev_id,
        "target": target,
        "vid_pid": vid_pid,
        "serial": serial,
        "name": name,
        "via_port": via_port,
        "interfaces": ifaces,
        "temp_allowed": dev_id in temp_allowed_ids,
    }
    if target == "block":
        blocked_storage.append(rec)
    elif target == "allow":
        allowed_storage.append(rec)

# 2. /run/cleangate-usb 配下の実マウント一覧を抽出
mounted_usb: list[dict] = []
mounted_sources: set[str] = set()
prefix = mount_base + "/"
for raw_line in findmnt_out.splitlines():
    parts = raw_line.strip().split(None, 2)
    if len(parts) < 2:
        continue
    target_path, source_dev = parts[0], parts[1]
    fstype = parts[2] if len(parts) >= 3 else ""
    if target_path.startswith(prefix):
        mounted_sources.add(source_dev)
        has_installer = (Path(target_path) / "UPDATE" / "cleangate-install.sh").is_file()
        has_archive = (Path(target_path) / "UPDATE" / "cleangate-release.tar.gz").is_file()
        mounted_usb.append({
            "target": target_path,
            "label": Path(target_path).name,
            "source": source_dev,
            "fstype": fstype,
            "has_installer": has_installer,
            "has_archive": has_archive,
        })

# 3. lsblk から未マウントの USB ファイルシステムパーティション（非起動鍵）を抽出
unmounted_partitions: list[dict] = []
usb_disks: set[str] = set()

def _is_usb_sysfs(disk_name: str) -> bool:
    if not disk_name:
        return False
    p = Path("/sys/block") / disk_name
    try:
        resolved = str(p.resolve())
        return "/usb" in resolved
    except OSError:
        return False

def _walk_lsblk(nodes: list[dict], parent_is_usb: bool = False, parent_name: str = "") -> None:
    for node in nodes:
        if not isinstance(node, dict):
            continue
        kname = str(node.get("kname") or node.get("name") or "").strip()
        pkname = str(node.get("pkname") or parent_name or "").strip()
        tran = str(node.get("tran") or "").strip().lower()
        ntype = str(node.get("type") or "").strip().lower()
        fstype = str(node.get("fstype") or "").strip().lower()
        label = str(node.get("label") or "").strip()
        mp = str(node.get("mountpoint") or "").strip()

        is_usb = parent_is_usb or (tran == "usb") or (ntype == "disk" and _is_usb_sysfs(kname))
        if is_usb and ntype == "disk" and kname:
            usb_disks.add(kname)

        children = node.get("children") or []
        if isinstance(children, list) and children:
            _walk_lsblk(children, parent_is_usb=is_usb, parent_name=kname or pkname)

        if not is_usb or not kname:
            continue
        if label == "CG_BOOTKEY":
            continue
        if fstype not in SUPPORTED_FS:
            continue
        dev_path = f"/dev/{kname}"
        if mp or dev_path in mounted_sources:
            continue
        unmounted_partitions.append({
            "kname": kname,
            "dev_path": dev_path,
            "pkname": pkname or kname,
            "fstype": fstype,
            "label": label or kname,
        })

if lsblk_out.strip():
    try:
        blk_json = json.loads(lsblk_out)
        if isinstance(blk_json, dict) and isinstance(blk_json.get("blockdevices"), list):
            _walk_lsblk(blk_json["blockdevices"])
    except Exception:
        pass

print(json.dumps({
    "blocked_storage": blocked_storage,
    "allowed_storage": allowed_storage,
    "mounted_usb": mounted_usb,
    "unmounted_partitions": unmounted_partitions,
    "temp_allowed": temp_allowed,
}, ensure_ascii=False))
PYEOF
}

# 単一パーティション（kname 例: sda1）を /run/cleangate-usb/<LABEL> へ安全にマウントする
mount_partition_safe() {
  local dev_short="$1"
  dev_short="${dev_short#/dev/}"
  if ! [[ "$dev_short" =~ ^[A-Za-z0-9_.-]+$ ]]; then
    echo "[ERROR] 不正なデバイス名です: $dev_short" >&2
    return 1
  fi
  local dev_path="/dev/$dev_short"
  if [ ! -b "$dev_path" ]; then
    echo "[ERROR] ブロックデバイスが見つかりません: $dev_path" >&2
    return 1
  fi

  # 内蔵ディスク誤指定防止: USB 接続ブロックデバイスであることを検証
  local is_usb_dev=0
  if command -v udevadm >/dev/null 2>&1 && udevadm info --query=property --name="$dev_path" 2>/dev/null | grep -q '^ID_BUS=usb$'; then
    is_usb_dev=1
  else
    local pk_chk
    pk_chk="$(lsblk -no PKNAME "$dev_path" 2>/dev/null | head -n 1 | tr -d '[:space:]' || true)"
    [ -z "$pk_chk" ] && pk_chk="$dev_short"
    if [ -e "/sys/block/$pk_chk" ] && readlink -f "/sys/block/$pk_chk" 2>/dev/null | grep -q '/usb'; then
      is_usb_dev=1
    fi
  fi
  if [ "$is_usb_dev" -ne 1 ]; then
    echo "[ERROR] USB 接続のブロックデバイスではないためマウントを拒否しました: $dev_path" >&2
    return 1
  fi

  local fs_label fs_type dev_serial
  fs_label="$(blkid -o value -s LABEL "$dev_path" 2>/dev/null || true)"
  fs_type="$(blkid -o value -s TYPE "$dev_path" 2>/dev/null || true)"
  if [ "$fs_label" = "CG_BOOTKEY" ]; then
    echo "[ERROR] 起動鍵 USB (LABEL=CG_BOOTKEY) はセキュリティ保護のためマウントできません。" >&2
    return 1
  fi
  # 3 重防御: ラベル改変時も含め bootkey-slots.json 登録シリアルと一致する起動鍵 USB を拒否
  dev_serial=""
  if command -v udevadm >/dev/null 2>&1; then
    dev_serial="$(udevadm info --query=property --name="$dev_path" 2>/dev/null | sed -n 's/^ID_SERIAL_SHORT=//p' | head -n 1 || true)"
  fi
  if [ -z "$dev_serial" ] && command -v lsblk >/dev/null 2>&1; then
    dev_serial="$(lsblk -no SERIAL "$dev_path" 2>/dev/null | head -n 1 | tr -d '[:space:]' || true)"
  fi
  if [ -n "$dev_serial" ] && [ -f "$BOOTKEY_LEDGER" ]; then
    if python3 - "$BOOTKEY_LEDGER" "$dev_serial" <<'PYEOF'
import json
from pathlib import Path
import sys

ledger_path = Path(sys.argv[1])
target_ser = sys.argv[2].strip()
try:
    data = json.loads(ledger_path.read_text(encoding="utf-8"))
    slots = data.get("slots") if isinstance(data, dict) else {}
    if isinstance(slots, dict):
        for entry in slots.values():
            if isinstance(entry, dict):
                ser = str(entry.get("usb_serial") or entry.get("serial") or "").strip()
                if ser and ser == target_ser:
                    sys.exit(0)
except Exception:
    pass
sys.exit(1)
PYEOF
    then
      echo "[ERROR] 起動鍵台帳 ($BOOTKEY_LEDGER) に登録済みの起動鍵 USB はマウントできません。" >&2
      return 1
    fi
  fi
  if [ -z "$fs_type" ]; then
    echo "[ERROR] $dev_path からファイルシステムを検出できません。" >&2
    return 1
  fi

  if [ -x "$MOUNT_HELPER" ]; then
    "$MOUNT_HELPER" add "$dev_short"
    return 0
  fi

  # フォールバック（cleangate-usb-mount 未配置環境向け）
  local safe_label target_dir uid_opt=""
  safe_label="$(printf '%s' "$fs_label" | tr -cd 'A-Za-z0-9._-' | sed 's/^\.*//')"
  [ -z "$safe_label" ] && safe_label="$dev_short"
  safe_label="${safe_label:0:48}"
  mkdir -p "$MOUNT_BASE"
  target_dir="$MOUNT_BASE/$safe_label"
  if [ -d "$target_dir" ] && mountpoint -q "$target_dir" 2>/dev/null; then
    target_dir="$MOUNT_BASE/${safe_label}_${dev_short}"
  fi
  mkdir -p "$target_dir"
  if id "$SVC_USER" >/dev/null 2>&1; then
    uid_opt=",uid=$(id -u "$SVC_USER"),gid=$(id -g "$SVC_USER"),fmask=0077,dmask=0077"
  fi
  case "$fs_type" in
    exfat)
      mount -t exfat -o "noexec,nosuid,nodev${uid_opt},iocharset=utf8" "$dev_path" "$target_dir"
      ;;
    vfat)
      mount -t vfat -o "noexec,nosuid,nodev${uid_opt},utf8=1" "$dev_path" "$target_dir"
      ;;
    ntfs|ntfs3)
      mount -o "noexec,nosuid,nodev${uid_opt}" "$dev_path" "$target_dir"
      ;;
    *)
      rmdir "$target_dir" 2>/dev/null || true
      echo "[ERROR] 非対応のファイルシステムです（exFAT / FAT32 / NTFS のみ対応）: $fs_type" >&2
      return 1
      ;;
  esac
}

record_temp_allow() {
  local dev_id="$1"
  local vid_pid="$2"
  local serial="$3"
  local name="$4"
  local via_port="${5:-}"
  python3 - "$STATE_FILE" "$dev_id" "$vid_pid" "$serial" "$name" "$via_port" <<'PYEOF'
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys

state_path = Path(sys.argv[1])
dev_id, vid_pid, serial, name, via_port = sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5], sys.argv[6]

items = []
if state_path.is_file():
    try:
        loaded = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(loaded, list):
            items = [x for x in loaded if isinstance(x, dict) and str(x.get("usbguard_id")) != dev_id]
    except Exception:
        items = []

jst = timezone(timedelta(hours=9))
items.append({
    "usbguard_id": dev_id,
    "vid_pid": vid_pid,
    "serial": serial,
    "via_port": via_port,
    "name": name,
    "allowed_at": datetime.now(jst).isoformat(timespec="seconds"),
})

state_path.parent.mkdir(parents=True, exist_ok=True)
fd = os.open(str(state_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as fh:
    fh.write(json.dumps(items, ensure_ascii=False, indent=2) + "\n")
os.chmod(str(state_path), 0o600)
PYEOF
}

remove_temp_allow_entry() {
  local target_id="$1"
  if [ ! -f "$STATE_FILE" ]; then
    return 0
  fi
  python3 - "$STATE_FILE" "$target_id" <<'PYEOF'
import json
import os
from pathlib import Path
import sys

state_path = Path(sys.argv[1])
target_id = sys.argv[2].strip()
try:
    loaded = json.loads(state_path.read_text(encoding="utf-8"))
    items = [x for x in loaded if isinstance(x, dict) and str(x.get("usbguard_id") or "") != target_id] if isinstance(loaded, list) else []
except Exception:
    items = []
if items:
    fd = os.open(str(state_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(items, ensure_ascii=False, indent=2) + "\n")
    os.chmod(str(state_path), 0o600)
else:
    try:
        state_path.unlink()
    except OSError:
        pass
PYEOF
}

reblock_temp_allowed() {
  if [ ! -f "$STATE_FILE" ]; then
    return 0
  fi
  if ! command -v usbguard >/dev/null 2>&1; then
    rm -f "$STATE_FILE"
    return 0
  fi
  local current_list lsblk_out
  current_list="$(usbguard list-devices 2>/dev/null || true)"
  lsblk_out=""
  if command -v lsblk >/dev/null 2>&1; then
    lsblk_out="$(lsblk -J -o NAME,KNAME,PKNAME,TRAN,SERIAL,MOUNTPOINT 2>/dev/null || true)"
  fi
  local plan_json
  plan_json="$(python3 - "$STATE_FILE" "$current_list" "$lsblk_out" "" <<'PYEOF'
import json
from pathlib import Path
import re
import sys

state_path = Path(sys.argv[1])
current_list = sys.argv[2]
lsblk_out = sys.argv[3]
sys_block_map_raw = sys.argv[4] if len(sys.argv) > 4 else ""

try:
    items = json.loads(state_path.read_text(encoding="utf-8"))
    if not isinstance(items, list):
        items = []
except Exception:
    items = []

sys_block_map: dict[str, str] = {}
if sys_block_map_raw.strip():
    try:
        loaded_map = json.loads(sys_block_map_raw)
        if isinstance(loaded_map, dict):
            sys_block_map = {str(k): str(v) for k, v in loaded_map.items()}
    except Exception:
        pass

_TOKEN_RE = re.compile(r'"(?:\\.|[^"\\])*"|\{[^}]*\}|\S+')
_USB_PORT_SEG_RE = re.compile(r"^\d+-\d+(?:\.\d+)*$")

def _parse_usbguard_rest(rest: str) -> dict:
    tokens = _TOKEN_RE.findall(rest)
    vid_pid = ""
    serial = ""
    via_port = ""
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        if tok == "id" and not vid_pid and re.fullmatch(r"[0-9a-fA-F]{4}:[0-9a-fA-F]{4}", nxt):
            vid_pid = nxt.lower()
            i += 2
            continue
        if tok in {"serial", "via-port"} and len(nxt) >= 2 and nxt.startswith('"') and nxt.endswith('"'):
            val = nxt[1:-1].replace('\\"', '"').replace('\\\\', '\\').strip()
            if tok == "serial" and not serial:
                serial = val
            elif tok == "via-port" and not via_port:
                via_port = val
            i += 2
            continue
        i += 1
    return {"vid_pid": vid_pid, "serial": serial, "via_port": via_port}

def _resolve_usb_port(disk_name: str) -> str:
    if not disk_name:
        return ""
    resolved = sys_block_map.get(disk_name, "")
    if not resolved:
        p = Path("/sys/block") / disk_name
        try:
            resolved = str(p.resolve())
        except OSError:
            return ""
    if "/usb" not in resolved:
        return ""
    port = ""
    for seg in resolved.replace("\\", "/").split("/"):
        if _USB_PORT_SEG_RE.fullmatch(seg):
            port = seg
    return port

active_by_id = {}
for raw_line in current_list.splitlines():
    m = re.match(r"^(\d+):\s+(allow|block|reject)\s+(.*)$", raw_line.strip())
    if m:
        active_by_id[m.group(1)] = (m.group(2), _parse_usbguard_rest(m.group(3)))

# 現在もマウント中の USB のシリアル集合および物理ポート集合を収集（serial="" 含め活線誤ブロックを完全防止）
mounted_serials: set[str] = set()
mounted_usb_ports: set[str] = set()
any_usb_mounted = False

def _collect_mounted_usb(nodes: list, parent_serial: str = "", parent_disk: str = "", parent_is_usb: bool = False) -> None:
    global any_usb_mounted
    for node in nodes:
        if not isinstance(node, dict):
            continue
        kname = str(node.get("kname") or node.get("name") or "").strip()
        pkname = str(node.get("pkname") or parent_disk or kname).strip()
        tran = str(node.get("tran") or "").strip().lower()
        ser = str(node.get("serial") or parent_serial or "").strip()
        mp = str(node.get("mountpoint") or "").strip()
        disk_port = _resolve_usb_port(pkname)
        is_usb = parent_is_usb or (tran == "usb") or bool(disk_port)
        if mp and (is_usb or mp.startswith("/run/cleangate-usb/")):
            any_usb_mounted = True
            if ser:
                mounted_serials.add(ser)
            if disk_port:
                mounted_usb_ports.add(disk_port)
        children = node.get("children") or []
        if isinstance(children, list) and children:
            _collect_mounted_usb(children, ser, pkname, is_usb)

if lsblk_out.strip():
    try:
        blk = json.loads(lsblk_out)
        if isinstance(blk, dict) and isinstance(blk.get("blockdevices"), list):
            _collect_mounted_usb(blk["blockdevices"])
    except Exception:
        pass

to_block: list[str] = []
remaining: list[dict] = []

for item in items:
    if not isinstance(item, dict):
        continue
    dev_id = str(item.get("usbguard_id") or "").strip()
    vid_pid = str(item.get("vid_pid") or "").strip().lower()
    serial = str(item.get("serial") or "").strip()
    via_port = str(item.get("via_port") or "").strip()
    if not dev_id.isdigit() or dev_id not in active_by_id:
        continue
    target, parsed = active_by_id[dev_id]
    if target != "allow":
        continue
    # 3 点厳密一致検証（usbguard 再起動後の ID 再利用による承認済み別 USB 誤ブロック防止）
    if not vid_pid or parsed["vid_pid"] != vid_pid:
        continue
    if parsed["serial"] != serial:
        continue
    if via_port and parsed["via_port"] != via_port:
        continue
    # マウント継続中の保護（シリアル一致 / 物理ポート一致 / 識別子空かつ他 USB マウント残存時は安全側で保持）
    if serial and serial in mounted_serials:
        remaining.append(item)
        continue
    if via_port and via_port in mounted_usb_ports:
        remaining.append(item)
        continue
    if not serial and not via_port and any_usb_mounted:
        remaining.append(item)
        continue
    to_block.append(dev_id)

print(json.dumps({"to_block": to_block, "remaining": remaining}, ensure_ascii=False))
PYEOF
)"
  local ids_to_block
  ids_to_block="$(python3 -c 'import json,sys; print("\n".join(json.loads(sys.argv[1]).get("to_block") or []))' "$plan_json")"
  if [ -n "$ids_to_block" ]; then
    while IFS= read -r dev_id; do
      [ -z "$dev_id" ] && continue
      if usbguard block-device "$dev_id" >/dev/null 2>&1; then
        echo "[OK] 一時許可していた USBGuard デバイス (ID: $dev_id) を再びブロック状態へ戻しました。"
      fi
    done <<< "$ids_to_block"
  fi
  python3 - "$STATE_FILE" "$plan_json" <<'PYEOF'
import json
import os
from pathlib import Path
import sys

state_path = Path(sys.argv[1])
remaining = json.loads(sys.argv[2]).get("remaining") or []
if remaining:
    fd = os.open(str(state_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(remaining, ensure_ascii=False, indent=2) + "\n")
    os.chmod(str(state_path), 0o600)
else:
    try:
        state_path.unlink()
    except OSError:
        pass
PYEOF
}

print_mounted_guidance() {
  local snap_json="$1"
  python3 - "$snap_json" <<'PYEOF'
import json
import sys

snap = json.loads(sys.argv[1])
mounted = snap.get("mounted_usb") or []
if not mounted:
    print("[注意] 現在 /run/cleangate-usb 配下にマウントされている USB はありません。")
    sys.exit(0)

print("")
print("=== マウント中の USB 一覧 ===")
for m in mounted:
    tag = " [UPDATE 検出]" if m.get("has_installer") or m.get("has_archive") else ""
    print(f"  - {m['target']} ({m['source']} / {m.get('fstype') or '-'}){tag}")

installers = [m for m in mounted if m.get("has_installer")]
if installers:
    target = installers[0]["target"]
    print("")
    print("[次の操作（システム更新を実行する場合）]")
    print(f"  sudo bash {target}/UPDATE/cleangate-install.sh")
print("")
print("[作業後の安全な取り外し]")
print("  cd ~ && sudo cleangate-usb umount")
PYEOF
}

cmd_mount() {
  require_root
  local explicit_id=""
  local explicit_dev=""
  local non_interactive=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --id)
        if [ $# -lt 2 ] || [ -z "${2:-}" ]; then
          echo "[ERROR] --id には USBGuard の数値デバイス ID を指定してください。" >&2
          exit 1
        fi
        explicit_id="$2"
        shift 2
        ;;
      --dev)
        if [ $# -lt 2 ] || [ -z "${2:-}" ]; then
          echo "[ERROR] --dev にはブロックデバイス名（例: sda1）を指定してください。" >&2
          exit 1
        fi
        explicit_dev="$2"
        shift 2
        ;;
      --non-interactive)
        non_interactive=1
        shift
        ;;
      -h|--help)
        usage
        exit 0
        ;;
      *)
        echo "[ERROR] mount の不明な引数です: $1" >&2
        exit 1
        ;;
    esac
  done

  if [ -n "$explicit_id" ] && ! [[ "$explicit_id" =~ ^[0-9]+$ ]]; then
    echo "[ERROR] --id には USBGuard の数値デバイス ID を指定してください: $explicit_id" >&2
    exit 1
  fi

  local snap_json
  snap_json="$(collect_usb_snapshot)"

  # --dev 明示指定時
  if [ -n "$explicit_dev" ]; then
    local dev_short="${explicit_dev#/dev/}"
    if ! [[ "$dev_short" =~ ^[A-Za-z0-9_.-]+$ ]]; then
      echo "[ERROR] --dev に不正なデバイス名が指定されました: $explicit_dev" >&2
      exit 1
    fi
    echo "[実行] デバイス /dev/$dev_short をマウントしています..."
    mount_partition_safe "$dev_short"
    udevadm settle --timeout=5 2>/dev/null || true
    snap_json="$(collect_usb_snapshot)"
    print_mounted_guidance "$snap_json"
    return 0
  fi

  # 候補選定（block 中の純粋マスストレージ + 未マウント USB パーティション）
  local action_json
  action_json="$(python3 - "$snap_json" "$explicit_id" "$non_interactive" <<'PYEOF'
import json
import sys

snap = json.loads(sys.argv[1])
explicit_id = sys.argv[2].strip()
non_interactive = sys.argv[3] == "1"

blocked = snap.get("blocked_storage") or []
unmounted = snap.get("unmounted_partitions") or []
mounted = snap.get("mounted_usb") or []

if explicit_id:
    matched = [b for b in blocked if str(b.get("id")) == explicit_id]
    if not matched:
        print(json.dumps({"status": "error", "message": f"USBGuard ID {explicit_id} は一時許可対象（block 中の純粋マスストレージ・非起動鍵）に見つかりません。"}, ensure_ascii=False))
        sys.exit(0)
    print(json.dumps({"status": "allow_usbguard", "item": matched[0]}, ensure_ascii=False))
    sys.exit(0)

candidates = []
for b in blocked:
    candidates.append({
        "kind": "usbguard_block",
        "item": b,
        "summary": f"[USBGuard block] ID={b['id']} {b['vid_pid']} serial={b['serial'] or '-'} ({b['name']})",
    })
for u in unmounted:
    candidates.append({
        "kind": "unmounted_part",
        "item": u,
        "summary": f"[未マウント] /dev/{u['kname']} label={u['label']} ({u['fstype']})",
    })

if not candidates:
    if mounted:
        print(json.dumps({"status": "already_mounted"}, ensure_ascii=False))
    else:
        print(json.dumps({
            "status": "none",
            "message": "マウント可能なシステム USB が見つかりません（udisksctl power-off 実行後は一度 USB を抜いて挿し直してください）。",
        }, ensure_ascii=False))
    sys.exit(0)

if len(candidates) == 1:
    chosen = candidates[0]
else:
    if non_interactive:
        lines = ["複数の候補 USB が見つかりました。--id または --dev で対象を明示してください:"]
        for c in candidates:
            lines.append("  - " + c["summary"])
        print(json.dumps({"status": "error", "message": "\n".join(lines)}, ensure_ascii=False))
        sys.exit(0)
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        with (
            open("/dev/tty", "w", encoding="utf-8", errors="replace") as tty_out,
            open("/dev/tty", "r", encoding="utf-8", errors="replace") as tty_in,
        ):
            tty_out.write("マウント対象の USB を選択してください:\n")
            for idx, c in enumerate(candidates, start=1):
                tty_out.write(f"  [{idx}] {c['summary']}\n")
            tty_out.write(f"番号を入力してください (1-{len(candidates)}): ")
            tty_out.flush()
            line = tty_in.readline()
            if not line:
                raise EOFError("tty EOF")
            pick = line.strip()
    except (OSError, EOFError):
        print(json.dumps({"status": "error", "message": "対話端末 (/dev/tty) から選択を読み取れませんでした。--id または --dev を指定してください。"}, ensure_ascii=False))
        sys.exit(0)
    if not pick.isdigit() or not (1 <= int(pick) <= len(candidates)):
        print(json.dumps({"status": "error", "message": f"無効な番号です: {pick}"}, ensure_ascii=False))
        sys.exit(0)
    chosen = candidates[int(pick) - 1]

if chosen["kind"] == "usbguard_block":
    print(json.dumps({"status": "allow_usbguard", "item": chosen["item"]}, ensure_ascii=False))
else:
    print(json.dumps({"status": "mount_part", "item": chosen["item"]}, ensure_ascii=False))
PYEOF
)"

  local act_fields=()
  mapfile -t act_fields < <(
    python3 -c 'import json,sys
d = json.loads(sys.stdin.read())
st = str(d.get("status") or "")
def clean(v): return str(v or "").replace("\r", " ").replace("\n", " ")
if st in ("none", "error"):
    vals = [st, clean(d.get("message") or "不明なエラー")]
elif st == "mount_part":
    vals = [st, clean(d["item"]["kname"])]
elif st == "allow_usbguard":
    it = d["item"]
    vals = [
        st,
        clean(it["id"]),
        clean(it["vid_pid"]),
        clean(it["serial"]),
        clean(it["name"]),
        clean(it.get("via_port", "")),
    ]
else:
    vals = [st]
for v in vals:
    print(v)' <<< "$action_json"
  )
  local act_status="${act_fields[0]:-}"
  local act_f1="${act_fields[1]:-}"
  local act_f2="${act_fields[2]:-}"
  local act_f3="${act_fields[3]:-}"
  local act_f4="${act_fields[4]:-}"
  local act_f5="${act_fields[5]:-}"

  case "$act_status" in
    already_mounted)
      echo "[OK] USB はすでにマウント済みです。"
      print_mounted_guidance "$snap_json"
      return 0
      ;;
    none|error)
      echo "[ERROR] $act_f1" >&2
      exit 1
      ;;
    mount_part)
      local part_kname="$act_f1"
      echo "[実行] 未マウント USB (/dev/$part_kname) をマウントしています..."
      mount_partition_safe "$part_kname"
      udevadm settle --timeout=5 2>/dev/null || true
      snap_json="$(collect_usb_snapshot)"
      print_mounted_guidance "$snap_json"
      return 0
      ;;
    allow_usbguard)
      local dev_id="$act_f1" vid_pid="$act_f2" serial="$act_f3" dev_name="$act_f4" via_port="$act_f5"

      local before_fields=()
      mapfile -t before_fields < <(
        python3 -c 'import json,sys
s = json.loads(sys.stdin.read())
print(len(s.get("mounted_usb") or []))
print(json.dumps([x["kname"] for x in (s.get("unmounted_partitions") or [])]))' <<< "$snap_json"
      )
      local before_mounted_count="${before_fields[0]:-0}"
      local before_unmounted_json="${before_fields[1]:-[]}"

      echo "[1/2] システム USB (ID: $dev_id / $vid_pid / $dev_name) を一時許可しています..."
      usbguard allow-device "$dev_id"
      record_temp_allow "$dev_id" "$vid_pid" "$serial" "$dev_name" "$via_port"

      echo "[2/2] ブロックデバイス認識とマウント完了を待機しています..."
      local i after_snap mounted_now new_unmounted p_kname
      local poll_fields=()
      after_snap="$snap_json"
      mounted_now="$before_mounted_count"
      for i in $(seq 1 16); do
        udevadm settle --timeout=2 2>/dev/null || true
        sleep 0.5
        after_snap="$(collect_usb_snapshot)"
        poll_fields=()
        mapfile -t poll_fields < <(
          python3 -c 'import json,sys
before = set(json.loads(sys.argv[1]))
s = json.loads(sys.stdin.read())
cnt = len(s.get("mounted_usb") or [])
after = [x["kname"] for x in (s.get("unmounted_partitions") or [])]
diff = " ".join(k for k in after if k not in before)
print(cnt)
print(diff)' "$before_unmounted_json" <<< "$after_snap"
        )
        mounted_now="${poll_fields[0]:-0}"
        new_unmounted="${poll_fields[1]:-}"
        if [ "$mounted_now" -gt "$before_mounted_count" ]; then
          break
        fi
        # allow-device 実行前から存在していた他 USB は触らず、新規出現パーティションのみ対象とする
        if [ -n "$new_unmounted" ] && [ "$i" -ge 6 ]; then
          # udev 経由 cleangate-usb-mount@%k.service が完了を待っても自動マウントされない場合のみフォールバック
          for p_kname in $new_unmounted; do
            if systemctl is-active --quiet "cleangate-usb-mount@${p_kname}.service" 2>/dev/null; then
              continue
            fi
            mount_partition_safe "$p_kname" || true
          done
          after_snap="$(collect_usb_snapshot)"
          mounted_now="$(python3 -c 'import json,sys; print(len(json.loads(sys.stdin.read()).get("mounted_usb") or []))' <<< "$after_snap")"
          if [ "$mounted_now" -gt "$before_mounted_count" ]; then
            break
          fi
        fi
      done

      if [ "$mounted_now" -le "$before_mounted_count" ]; then
        echo "[ERROR] システム USB (ID: $dev_id) をマウントできませんでした（非対応ファイルシステムまたは起動鍵 USB の可能性があります）。" >&2
        usbguard block-device "$dev_id" >/dev/null 2>&1 || true
        remove_temp_allow_entry "$dev_id"
        echo "[ロールバック] 安全のため一時許可していた USBGuard デバイス (ID: $dev_id) を即座にブロックへ戻しました。" >&2
        exit 1
      fi

      echo "[OK] USB メモリを一時許可し、利用可能にしました（作業終了後は必ず sudo cleangate-usb umount を実行してください）。"
      print_mounted_guidance "$after_snap"
      return 0
      ;;
    *)
      echo "[ERROR] 内部判定エラーが発生しました: $act_status" >&2
      exit 1
      ;;
  esac
}

cmd_umount() {
  require_root
  local target_arg=""
  local unmount_all=0
  local keep_allow=0
  local non_interactive=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --all)
        unmount_all=1
        shift
        ;;
      --keep-allow)
        keep_allow=1
        shift
        ;;
      --non-interactive)
        non_interactive=1
        shift
        ;;
      -h|--help)
        usage
        exit 0
        ;;
      -*)
        echo "[ERROR] umount の不明なオプションです: $1" >&2
        exit 1
        ;;
      *)
        if [ -n "$target_arg" ]; then
          echo "[ERROR] 対象の指定が多すぎます: $1" >&2
          exit 1
        fi
        target_arg="$1"
        shift
        ;;
    esac
  done

  local snap_json
  snap_json="$(collect_usb_snapshot)"

  local targets_json
  targets_json="$(python3 - "$snap_json" "$target_arg" "$unmount_all" "$non_interactive" <<'PYEOF'
import json
import sys

snap = json.loads(sys.argv[1])
target_arg = sys.argv[2].strip()
unmount_all = sys.argv[3] == "1"
non_interactive = sys.argv[4] == "1"

mounted = snap.get("mounted_usb") or []
if not mounted:
    print(json.dumps({"status": "empty", "targets": []}, ensure_ascii=False))
    sys.exit(0)

if unmount_all:
    print(json.dumps({"status": "ok", "targets": mounted}, ensure_ascii=False))
    sys.exit(0)

if target_arg:
    norm = target_arg.rstrip("/")
    dev_cand = norm if norm.startswith("/dev/") else f"/dev/{norm}"
    matched = [
        m for m in mounted
        if m["target"].rstrip("/") == norm
        or m["label"] == norm
        or m["source"] == norm
        or m["source"] == dev_cand
    ]
    if not matched:
        print(json.dumps({"status": "error", "message": f"対象のマウント済み USB が見つかりません: {target_arg}"}, ensure_ascii=False))
        sys.exit(0)
    print(json.dumps({"status": "ok", "targets": matched}, ensure_ascii=False))
    sys.exit(0)

if len(mounted) == 1:
    print(json.dumps({"status": "ok", "targets": mounted}, ensure_ascii=False))
    sys.exit(0)

if non_interactive:
    lines = ["複数の USB がマウントされています。対象を指定するか --all を付けて実行してください:"]
    for m in mounted:
        lines.append(f"  - {m['target']} ({m['source']})")
    print(json.dumps({"status": "error", "message": "\n".join(lines)}, ensure_ascii=False))
    sys.exit(0)

sys.stdout.flush()
sys.stderr.flush()
try:
    with (
        open("/dev/tty", "w", encoding="utf-8", errors="replace") as tty_out,
        open("/dev/tty", "r", encoding="utf-8", errors="replace") as tty_in,
    ):
        tty_out.write("アンマウントする USB を選択してください:\n")
        for idx, m in enumerate(mounted, start=1):
            tty_out.write(f"  [{idx}] {m['target']} ({m['source']} / {m.get('fstype') or '-'})\n")
        tty_out.write(f"  [A] すべてアンマウント\n")
        tty_out.write(f"番号または A を入力してください: ")
        tty_out.flush()
        line = tty_in.readline()
        if not line:
            raise EOFError("tty EOF")
        pick = line.strip()
except (OSError, EOFError):
    print(json.dumps({"status": "error", "message": "対話端末 (/dev/tty) から選択を読み取れませんでした。対象パスまたは --all を指定してください。"}, ensure_ascii=False))
    sys.exit(0)

if pick.lower() == "a":
    print(json.dumps({"status": "ok", "targets": mounted}, ensure_ascii=False))
elif pick.isdigit() and 1 <= int(pick) <= len(mounted):
    print(json.dumps({"status": "ok", "targets": [mounted[int(pick) - 1]]}, ensure_ascii=False))
else:
    print(json.dumps({"status": "error", "message": f"無効な選択です: {pick}"}, ensure_ascii=False))
PYEOF
)"

  local parsed_umount sel_status err_msg pairs
  parsed_umount="$(python3 -c 'import json,sys
d = json.loads(sys.stdin.read())
st = str(d.get("status") or "")
print(st)
if st == "error":
    print(str(d.get("message") or "不明なエラー").replace("\r", " ").replace("\n", " "))
elif st == "ok":
    for t in d.get("targets") or []:
        print(t["target"] + "\t" + t["source"])' <<< "$targets_json")"
  sel_status="$(printf '%s\n' "$parsed_umount" | head -n 1)"
  if [ "$sel_status" = "error" ]; then
    err_msg="$(printf '%s\n' "$parsed_umount" | sed -n '2p')"
    echo "[ERROR] $err_msg" >&2
    exit 1
  fi
  if [ "$sel_status" = "empty" ]; then
    echo "[OK] /run/cleangate-usb 配下にマウント中の USB はありません。"
    if [ "$keep_allow" -eq 0 ]; then
      reblock_temp_allowed
    fi
    return 0
  fi

  pairs="$(printf '%s\n' "$parsed_umount" | tail -n +2)"

  local failed=0
  local parent_devs=()

  while IFS=$'\t' read -r m_target m_source; do
    [ -z "$m_target" ] && continue
    echo "[1/3] キャッシュを確定しています (sync)..."
    sync
    echo "[2/3] 安全にアンマウントしています: $m_target ($m_source)"
    if ! umount "$m_target"; then
      echo "[ERROR] アンマウントに失敗しました（使用中 / target is busy の可能性があります）: $m_target" >&2
      echo "  端末の作業フォルダが USB 内にある場合は 'cd ~' を実行してから再実行してください。" >&2
      if command -v fuser >/dev/null 2>&1; then
        fuser -vm "$m_target" 2>&1 || true
      fi
      failed=1
      continue
    fi

    # 自動マウントユニット＆ステート掃除（ベストエフォート）
    if [[ "$m_source" == /dev/* ]]; then
      local dev_short
      dev_short="$(basename "$m_source")"
      if [[ "$dev_short" =~ ^[A-Za-z0-9_.-]+$ ]]; then
        rm -f "$MOUNT_BASE/.state/${dev_short}.path" 2>/dev/null || true
        systemctl stop "cleangate-usb-mount@${dev_short}.service" >/dev/null 2>&1 || true
      fi
      local pk
      pk="$(lsblk -no PKNAME "$m_source" 2>/dev/null | head -n 1 | tr -d '[:space:]' || true)"
      [ -z "$pk" ] && pk="$dev_short"
      if [ -n "$pk" ] && [[ "$pk" =~ ^[A-Za-z0-9_.-]+$ ]]; then
        parent_devs+=("/dev/$pk")
      fi
    fi

    rmdir "$m_target" 2>/dev/null || true
    echo "[OK] アンマウント完了（ダーティビット解除済み）: $m_target"
  done <<< "$pairs"

  if [ "$failed" -ne 0 ]; then
    exit 1
  fi

  # 親ディスクの電源断（同一親ディスクに他マウントがない場合のみ）
  if [ "${#parent_devs[@]}" -gt 0 ] && command -v udisksctl >/dev/null 2>&1; then
    local seen_parents=""
    local pdev
    for pdev in "${parent_devs[@]}"; do
      case " $seen_parents " in
        *" $pdev "*) continue ;;
      esac
      seen_parents="$seen_parents $pdev"
      local still_mounted
      still_mounted="$(lsblk -nr -o MOUNTPOINT "$pdev" 2>/dev/null | grep -v '^$' || true)"
      if [ -z "$still_mounted" ]; then
        echo "[3/3] USB デバイスの電源を安全に切っています: $pdev"
        if udisksctl power-off -b "$pdev" >/dev/null 2>&1; then
          echo "[OK] 電源断完了: $pdev"
        else
          echo "[補足] $pdev の電源断は非対応または既に完了しています（アンマウント済みのため抜去可能です）。"
        fi
      fi
    done
  fi

  # 一時許可した USBGuard デバイスを自動再ブロック
  if [ "$keep_allow" -eq 0 ]; then
    reblock_temp_allowed
  fi

  echo ""
  echo "[完了] USB メモリを安全に取り外しました。そのまま物理的に引き抜いて構いません。"
}

cmd_status() {
  local snap_json
  snap_json="$(collect_usb_snapshot)"
  python3 - "$snap_json" "$(id -u)" <<'PYEOF'
import json
import sys

snap = json.loads(sys.argv[1])
is_root = sys.argv[2] == "0"

print("=== AI CleanGate 保守用 USB ステータス ===")
if not is_root:
    print("  [補足] root 以外での実行のため USBGuard 一覧は省略されます（完全確認: sudo cleangate-usb status）。")

print("")
print("--- 1. マウント中の USB (/run/cleangate-usb) ---")
mounted = snap.get("mounted_usb") or []
if mounted:
    for m in mounted:
        tag = " [UPDATE 検出]" if m.get("has_installer") or m.get("has_archive") else ""
        print(f"  - {m['target']} ({m['source']} / {m.get('fstype') or '-'}){tag}")
else:
    print("  (マウント中の USB なし)")

print("")
print("--- 2. 未マウントの USB パーティション（起動鍵除外） ---")
unmounted = snap.get("unmounted_partitions") or []
if unmounted:
    for u in unmounted:
        print(f"  - /dev/{u['kname']} label={u['label']} ({u['fstype']})")
else:
    print("  (未マウントの USB パーティションなし)")

if is_root:
    print("")
    print("--- 3. USBGuard 純粋マスストレージ状態（起動鍵除外） ---")
    allowed = snap.get("allowed_storage") or []
    blocked = snap.get("blocked_storage") or []
    if allowed:
        for a in allowed:
            tmp_mark = " [一時許可中]" if a.get("temp_allowed") else " [承認済み]"
            print(f"  - [allow] ID={a['id']} {a['vid_pid']} serial={a['serial'] or '-'} ({a['name']}){tmp_mark}")
    if blocked:
        for b in blocked:
            print(f"  - [block] ID={b['id']} {b['vid_pid']} serial={b['serial'] or '-'} ({b['name']})  ※ sudo cleangate-usb mount で一時マウント可")
    if not allowed and not blocked:
        print("  (接続中のデータ／システム USB なし)")
PYEOF
}

case "${1:-}" in
  mount)
    shift
    migrate_legacy_state
    cmd_mount "$@"
    ;;
  umount|unmount)
    shift
    migrate_legacy_state
    cmd_umount "$@"
    ;;
  status)
    shift
    migrate_legacy_state
    cmd_status "$@"
    ;;
  -h|--help|"")
    usage
    exit 0
    ;;
  *)
    echo "[ERROR] 不明なサブコマンドです: $1" >&2
    usage >&2
    exit 1
    ;;
esac
