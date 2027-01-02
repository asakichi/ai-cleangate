#!/usr/bin/env bash
# AI CleanGate キオスク化 (M2): 承認済みデータ交換 USB ホワイトリスト管理コマンド
# 配置先: /usr/local/sbin/cleangate-usbguard (root:root 0755)
#
# 機能:
#   - 承認済みデータ交換 USB を台帳 (/etc/cleangate/usb-whitelist.json) へ安全登録・失効
#   - VID:PID + 固有シリアル（ダミー値拒否）+ マスストレージ限定 (08:06:50 / UASP 08:06:62) のみ許可
#   - 起動鍵 USB (LABEL=CG_BOOTKEY および /etc/cleangate/bootkey-slots.json 記載シリアル) の誤登録を防止
#   - 内蔵カメラ (0e:*) / Bluetooth (e0:01:01) / 未登録 HID (BadUSB) / USB-NIC を即時 reject
#   - 未登録マスストレージは block（ドライバ・マウント完全遮断しつつ sysfs 残存で新規 enroll 可能）
#   - OEM 機の内蔵 USB ハブ (09:00:00 hardwired) および --allow-internal-hid ルールを台帳へ永続保持
#   - 非常時解除 (emergency-disable) で即座に USBGuard 停止＆カーネル認可復元
#
# Usage:
#   sudo cleangate-usbguard enroll [--label "総務部USB-1号"] [--non-interactive]
#   sudo cleangate-usbguard revoke <SERIAL>
#   sudo cleangate-usbguard list
#   sudo cleangate-usbguard rebuild [--dry-run] [--allow-internal-hid]
#   sudo cleangate-usbguard status
#   sudo cleangate-usbguard emergency-disable

set -euo pipefail

LEDGER_DIR="/etc/cleangate"
LEDGER_FILE="/etc/cleangate/usb-whitelist.json"
BOOTKEY_LEDGER="/etc/cleangate/bootkey-slots.json"
RULES_FILE="/etc/usbguard/rules.conf"
BOOTKEY_LABEL="CG_BOOTKEY"

usage() {
  cat <<'EOF'
AI CleanGate USBGuard 承認 USB 管理ツール (cleangate-usbguard)

使い方:
  sudo cleangate-usbguard enroll [--label "管理名"] [--non-interactive]
      現在接続中のデータ交換 USB（マスストレージ限定・固有シリアル付き・起動鍵 USB 以外）を
      対話選択してホワイトリスト台帳へ登録し、USBGuard ポリシーを再生成・反映する。

  sudo cleangate-usbguard revoke <SERIAL>
      指定シリアルの USB を台帳から失効させ、USBGuard ポリシーを即時再生成・反映する。

  sudo cleangate-usbguard list
      台帳に登録されている承認済み USB 一覧を表示する。

  sudo cleangate-usbguard rebuild [--dry-run] [--allow-internal-hid]
      台帳と現在のハードウェア構成から /etc/usbguard/rules.conf を再生成する。

  sudo cleangate-usbguard status
      USBGuard サービス状態・ルール権限・接続中デバイスを表示する。

  sudo cleangate-usbguard emergency-disable
      緊急時用：USBGuard を停止し全 USB ポートのカーネル認可 (authorized_default=1) を復元する。
EOF
}

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください。" >&2
    exit 1
  fi
}

scan_mass_storage_candidates() {
  python3 - "$BOOTKEY_LABEL" "$BOOTKEY_LEDGER" <<'PYEOF'
import json
from pathlib import Path
import subprocess
import sys

bootkey_label = sys.argv[1]
bootkey_ledger_path = Path(sys.argv[2])

# 起動鍵 USB のシリアル集合を取得（lsblk と bootkey-slots.json の両面から除外し、block 状態でも誤登録防止）
bootkey_serials = set()

if bootkey_ledger_path.is_file():
    try:
        bk_data = json.loads(bootkey_ledger_path.read_text(encoding="utf-8"))
        for slot_info in (bk_data.get("slots") or {}).values():
            if isinstance(slot_info, dict):
                for key in ("serial", "usb_serial"):
                    val = str(slot_info.get(key) or "").strip()
                    if val:
                        bootkey_serials.add(val)
    except Exception:
        pass

try:
    raw_lsblk = subprocess.check_output(
        ["lsblk", "-J", "-o", "NAME,TYPE,TRAN,SERIAL,LABEL"],
        text=True,
        stderr=subprocess.DEVNULL,
    )
    data = json.loads(raw_lsblk)
    def _walk(node, parent_serial=""):
        ser = (node.get("serial") or parent_serial or "").strip()
        if (node.get("label") or "").strip() == bootkey_label and ser:
            bootkey_serials.add(ser)
        for ch in node.get("children") or []:
            _walk(ch, ser)
    for dev in data.get("blockdevices", []):
        _walk(dev)
except Exception:
    pass

def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""

def is_valid_serial(serial: str) -> tuple[bool, str]:
    s = serial.strip()
    if not s:
        return False, "シリアル番号なし"
    if len(s) < 4 or len(s) > 128:
        return False, "シリアル長が規定外 (4〜128文字)"
    if any(ord(c) < 32 or c in '"\\`\n\r' for c in s):
        return False, "不正文字を含む"
    low = s.lower()
    if len(set(low)) == 1 or low in {"0123456789", "12345678", "123456789", "serial", "unknown", "default"}:
        return False, "ダミーシリアル"
    return True, "OK"

ALLOWED_STORAGE_IFACES = {"08:06:50", "08:06:62"}

# 引用符内リテラル（攻撃者が偽装可能な name "..." 等）を 1 トークンとして分離し、
# 実 id / serial / with-interface のみを厳密抽出するトークナイザ
import re as _re
_TOKEN_RE = _re.compile(r'"(?:\\.|[^"\\])*"|\{[^}]*\}|\S+')

def _parse_usbguard_tokens(line: str) -> dict:
    tokens = _TOKEN_RE.findall(line)
    vid_pid = ""
    serial = ""
    ifaces = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        if tok == "id" and not vid_pid and _re.fullmatch(r"[0-9a-fA-F]{4}:[0-9a-fA-F]{4}", nxt):
            vid_pid = nxt.lower()
            i += 2
            continue
        if tok == "serial" and not serial and len(nxt) >= 2 and nxt.startswith('"') and nxt.endswith('"'):
            serial = nxt[1:-1].replace('\\"', '"').replace('\\\\', '\\').strip()
            i += 2
            continue
        if tok == "with-interface" and nxt:
            val_tok = nxt
            step = 2
            if nxt in {"equals", "equals-ordered", "one-of", "all-of", "none-of"} and i + 2 < len(tokens):
                val_tok = tokens[i + 2]
                step = 3
            if val_tok.startswith("{") and val_tok.endswith("}"):
                raw_items = val_tok[1:-1].split()
                if raw_items and all(_re.fullmatch(r"[0-9a-fA-F]{2}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}", x) for x in raw_items):
                    ifaces = sorted({x.lower() for x in raw_items})
                else:
                    ifaces = []
            elif _re.fullmatch(r"[0-9a-fA-F]{2}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}", val_tok):
                ifaces = [val_tok.lower()]
            i += step
            continue
        i += 1
    return {"vid_pid": vid_pid, "serial": serial, "interfaces": ifaces}

# usbguard list-devices / generate-policy から実記述子の全 altsetting インターフェース集合を優先取得（UASP 対応）
usbguard_ifaces_by_key = {}
for ug_cmd in (["usbguard", "list-devices"], ["usbguard", "generate-policy"]):
    try:
        ug_out = subprocess.check_output(ug_cmd, text=True, stderr=subprocess.DEVNULL)
    except Exception:
        continue
    if not ug_out.strip():
        continue
    for line in ug_out.splitlines():
        parsed = _parse_usbguard_tokens(line)
        if not parsed["vid_pid"] or not parsed["serial"] or not parsed["interfaces"]:
            continue
        key = (parsed["vid_pid"], parsed["serial"])
        merged = set(usbguard_ifaces_by_key.get(key, [])) | set(parsed["interfaces"])
        usbguard_ifaces_by_key[key] = sorted(merged)
    if usbguard_ifaces_by_key:
        break

root = Path("/sys/bus/usb/devices")
if not root.is_dir():
    sys.exit(0)

candidates = []
for entry in sorted(root.iterdir(), key=lambda p: p.name):
    if not entry.is_dir() or ":" in entry.name:
        continue
    vid = _read(entry / "idVendor").lower()
    pid = _read(entry / "idProduct").lower()
    if not vid or not pid:
        continue
    if _read(entry / "bDeviceClass").lower() == "09":
        continue
    serial = _read(entry / "serial")
    vid_pid = f"{vid}:{pid}"
    if (vid_pid, serial) in usbguard_ifaces_by_key:
        unique_ifaces = usbguard_ifaces_by_key[(vid_pid, serial)]
    else:
        ifaces = []
        for child in sorted(root.glob(f"{entry.name}:*"), key=lambda p: p.name):
            ic = _read(child / "bInterfaceClass").lower()
            isc = _read(child / "bInterfaceSubClass").lower()
            ipr = _read(child / "bInterfaceProtocol").lower()
            if ic:
                ifaces.append(f"{ic}:{isc}:{ipr}")
        unique_ifaces = sorted(set(ifaces))
    # BOT (08:06:50) および UASP (08:06:62) のみの純粋マスストレージだけ許可（HID 併設 BadUSB を厳格拒否）
    if not unique_ifaces or not set(unique_ifaces).issubset(ALLOWED_STORAGE_IFACES):
        continue
    if serial in bootkey_serials:
        continue
    ok_ser, ser_reason = is_valid_serial(serial)
    candidates.append({
        "bus_dev": entry.name,
        "vid_pid": vid_pid,
        "serial": serial,
        "serial_ok": ok_ser,
        "serial_reason": ser_reason,
        "manufacturer": _read(entry / "manufacturer") or "-",
        "product": _read(entry / "product") or "-",
        "interfaces": unique_ifaces,
    })

print(json.dumps(candidates, ensure_ascii=False))
PYEOF
}

build_rules_from_ledger() {
  local ledger_path="$1"
  local allow_internal_hid="$2"
  local persist_hid="$3"
  local policy_raw=""
  if command -v usbguard >/dev/null 2>&1; then
    policy_raw="$(usbguard generate-policy 2>/dev/null || true)"
  fi

  python3 - "$ledger_path" "$allow_internal_hid" "$persist_hid" "$policy_raw" <<'PYEOF'
import json
from pathlib import Path
import re
import sys

ledger_path = Path(sys.argv[1])
allow_internal_hid = sys.argv[2] == "1"
persist_hid = sys.argv[3] == "1"
policy_raw = sys.argv[4]

ALLOWED_STORAGE_IFACES = {"08:06:50", "08:06:62"}

ledger = {"version": 1, "approved_usb": [], "internal_hids": []}
if ledger_path.is_file():
    try:
        loaded = json.loads(ledger_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            ledger.update(loaded)
    except Exception as exc:
        print(f"[ERROR] 台帳 JSON の読込に失敗しました: {exc}", file=sys.stderr)
        sys.exit(1)

lines = [
    "# AI CleanGate USBGuard Policy (auto-generated by cleangate-usbguard)",
    "# Do NOT edit manually; use 'sudo cleangate-usbguard enroll/revoke/rebuild'.",
    "",
    "# 1. USB Root Hubs & Hardwired Internal Hubs (09:00:00)",
]

# 引用符内リテラル（攻撃者が偽装可能な name "..." 等）を 1 トークンとして分離し、
# 実 id / with-interface / with-connect-type のみを厳密抽出するトークナイザ（BadUSB ポリシー注入対策）
_TOKEN_RE = re.compile(r'"(?:\\.|[^"\\])*"|\{[^}]*\}|\S+')
_IFACE_RE = re.compile(r"[0-9a-fA-F]{2}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}")
_VIDPID_RE = re.compile(r"[0-9a-fA-F]{4}:[0-9a-fA-F]{4}")
_CAMERA_BT_IFACES = {"0e:01:00", "0e:02:00", "e0:01:01"}

def _parse_policy_line(line: str) -> dict:
    tokens = _TOKEN_RE.findall(line)
    target = tokens[0].lower() if tokens else ""
    vid_pid = ""
    connect_type = ""
    ifaces = []
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        if tok == "id" and not vid_pid and _VIDPID_RE.fullmatch(nxt):
            vid_pid = nxt.lower()
            i += 2
            continue
        if tok == "with-connect-type" and len(nxt) >= 2 and nxt.startswith('"') and nxt.endswith('"'):
            connect_type = nxt[1:-1].replace('\\"', '"').replace('\\\\', '\\').strip().lower()
            i += 2
            continue
        if tok == "with-interface" and nxt:
            # 修飾子（equals / one-of / all-of 等）の直後にも対応
            val_tok = nxt
            step = 2
            if nxt in {"equals", "equals-ordered", "one-of", "all-of", "none-of"} and i + 2 < len(tokens):
                val_tok = tokens[i + 2]
                step = 3
            if val_tok.startswith("{") and val_tok.endswith("}"):
                raw_items = val_tok[1:-1].split()
                if raw_items and all(_IFACE_RE.fullmatch(x) for x in raw_items):
                    ifaces = sorted({x.lower() for x in raw_items})
                else:
                    ifaces = []
            elif _IFACE_RE.fullmatch(val_tok):
                ifaces = [val_tok.lower()]
            i += step
            continue
        # その他の引用符付き属性（name / serial / hash / parent-hash / via-port 等）は値ごとスキップ
        if tok in {"name", "serial", "hash", "parent-hash", "via-port"} and nxt:
            i += 2
            continue
        i += 1
    return {
        "target": target,
        "vid_pid": vid_pid,
        "connect_type": connect_type,
        "interfaces": ifaces,
    }

hub_rules = []
hardwired_hid_rules = []
camera_bt_rejects = []

for raw_line in policy_raw.splitlines():
    s = raw_line.strip()
    if not s or s.startswith("#"):
        continue
    parsed = _parse_policy_line(s)
    if parsed["target"] != "allow":
        continue
    vid_pid = parsed["vid_pid"]
    connect_type = parsed["connect_type"]
    ifaces = parsed["interfaces"]
    if not ifaces:
        continue

    # ルートハブ (1d6b:0002/0003) およびマザーボード内蔵 hardwired ハブ（純粋ハブ 09:* のみ）を許可
    is_pure_hub = ("09:00:00" in ifaces) and all(x.startswith("09:") for x in ifaces)
    if is_pure_hub and (vid_pid in {"1d6b:0002", "1d6b:0003"} or connect_type == "hardwired"):
        hub_rules.append(s)
        continue
    # 内蔵カメラ (0e:*)・Bluetooth (e0:01:01) は明示的に reject
    if any(x in _CAMERA_BT_IFACES for x in ifaces):
        if vid_pid:
            camera_bt_rejects.append(f"reject id {vid_pid}")
        continue
    # 外販機等で内蔵キーボード・タッチパネルが USB hardwired 接続されている場合（純粋 HID 03:* のみ）
    if allow_internal_hid and connect_type == "hardwired" and all(x.startswith("03:") for x in ifaces):
        hardwired_hid_rules.append(s)

# --allow-internal-hid 指定かつ非ドライラン時は検出済み内蔵 HID ルールを台帳へ永続保存（次回 enroll/revoke 時のロックアウト防止）
if allow_internal_hid and persist_hid and hardwired_hid_rules:
    existing_hids = list(ledger.get("internal_hids") or [])
    changed = False
    for hr in hardwired_hid_rules:
        if hr not in existing_hids:
            existing_hids.append(hr)
            changed = True
    if changed:
        ledger["internal_hids"] = existing_hids
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        try:
            ledger_path.chmod(0o600)
        except OSError:
            pass

if hub_rules:
    lines.extend(hub_rules)
else:
    lines.append("allow id 1d6b:0002 with-interface equals { 09:00:00 }")
    lines.append("allow id 1d6b:0003 with-interface equals { 09:00:00 }")

lines.append("")
lines.append("# 2. Explicitly Reject Internal Camera & Bluetooth")
seen_rejects = set()
for r in camera_bt_rejects:
    if r not in seen_rejects:
        lines.append(r)
        seen_rejects.add(r)
lines.append("reject with-interface one-of { 0e:01:00 0e:02:00 e0:01:01 }")

combined_hids = list(hardwired_hid_rules) + list(ledger.get("internal_hids") or [])
if combined_hids:
    lines.append("")
    lines.append("# 3. Authorized Hardwired Internal HID Devices (OEM Models Only)")
    seen_hid = set()
    for r in combined_hids:
        if r not in seen_hid:
            lines.append(r)
            seen_hid.add(r)

lines.append("")
lines.append("# 4. Approved Data-Exchange USB Storage (VID:PID + Unique Serial + Storage-Only Interfaces)")
valid_count = 0
for item in ledger.get("approved_usb", []):
    if not isinstance(item, dict) or item.get("status", "active") != "active":
        continue
    vid_pid = str(item.get("vid_pid", "")).strip().lower()
    serial = str(item.get("serial", "")).strip()
    label = str(item.get("label", "")).replace("\n", " ").strip()
    raw_ifaces = item.get("interfaces") or ["08:06:50"]
    clean_ifaces = sorted({str(x).strip().lower() for x in raw_ifaces if str(x).strip().lower() in ALLOWED_STORAGE_IFACES})
    if not clean_ifaces:
        clean_ifaces = ["08:06:50"]
    if not re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{4}", vid_pid):
        continue
    if not serial or any(c in serial for c in '"\\`\n\r'):
        continue
    if label:
        lines.append(f"# Approved USB: {label}")
    # USB 3.0 UASP (08:06:62) / BOT (08:06:50) 両対応しつつ HID 等の併設を完全遮断（equals は順序不問・厳密集合一致）
    iface_clause = " ".join(clean_ifaces)
    lines.append(f'allow id {vid_pid} serial "{serial}" with-interface equals {{ {iface_clause} }}')
    valid_count += 1

if valid_count == 0:
    lines.append("# (No approved data-exchange USB enrolled yet)")

lines.append("")
lines.append("# 5. Immediate Reject for BadUSB HID / USB-NIC, Block Unapproved Storage (allows future enroll), Default Block")
lines.append("reject with-interface one-of { 03:01:01 03:01:02 02:06:00 e0:01:03 }")
lines.append("block with-interface one-of { 08:06:50 08:06:62 }")
lines.append("block")
lines.append("")

print("\n".join(lines))
PYEOF
}

apply_rules_file() {
  local allow_internal_hid="$1"
  local dry_run="$2"
  local persist_hid=1
  [ "$dry_run" -eq 1 ] && persist_hid=0

  local rendered
  rendered="$(build_rules_from_ledger "$LEDGER_FILE" "$allow_internal_hid" "$persist_hid")"

  if [ "$dry_run" -eq 1 ]; then
    echo "=== USBGuard ルール生成ドライラン（未適用） ==="
    printf '%s\n' "$rendered"
    return 0
  fi

  install -d -o root -g root -m 0700 /etc/usbguard
  local tmp_rules
  tmp_rules="$(mktemp)"
  printf '%s\n' "$rendered" > "$tmp_rules"
  install -o root -g root -m 0600 "$tmp_rules" "$RULES_FILE"
  rm -f "$tmp_rules"

  if systemctl is-active usbguard.service >/dev/null 2>&1; then
    systemctl restart usbguard.service
    echo "[OK] $RULES_FILE を更新し、usbguard.service を再起動して反映しました。"
  else
    echo "[OK] $RULES_FILE を更新しました（usbguard.service は現在停止中です）。"
  fi
}

cmd_enroll() {
  require_root
  local custom_label=""
  local non_interactive=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --label)
        if [ $# -lt 2 ]; then
          echo "[ERROR] オプション --label には引数値が必要です。" >&2
          exit 1
        fi
        custom_label="$2"; shift 2 ;;
      --non-interactive) non_interactive=1; shift ;;
      *) echo "[ERROR] 不明なオプション: $1" >&2; exit 1 ;;
    esac
  done

  local cand_json
  cand_json="$(scan_mass_storage_candidates)"

  install -d -o root -g root -m 0700 "$LEDGER_DIR"

  python3 - "$LEDGER_FILE" "$cand_json" "$custom_label" "$non_interactive" <<'PYEOF'
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import sys

ledger_path = Path(sys.argv[1])
candidates = json.loads(sys.argv[2] or "[]")
custom_label = sys.argv[3].strip()
non_interactive = sys.argv[4] == "1"

valid = [c for c in candidates if c.get("serial_ok")]
rejected = [c for c in candidates if not c.get("serial_ok")]

if rejected:
    print("[注意] 以下の USB は固有シリアル検証を満たさないため登録対象外です:")
    for r in rejected:
        print(f"  - {r['bus_dev']} {r['vid_pid']} ({r['product']}) : {r['serial_reason']}")

if not valid:
    print("[ERROR] 登録可能なデータ交換 USB（マスストレージ限定・固有シリアル付き・起動鍵 USB 以外）が見つかりません。", file=sys.stderr)
    sys.exit(1)

def prompt_tty(prompt_text: str) -> str:
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        with (
            open("/dev/tty", "w", encoding="utf-8", errors="replace") as tty_out,
            open("/dev/tty", "r", encoding="utf-8", errors="replace") as tty_in,
        ):
            tty_out.write(prompt_text)
            tty_out.flush()
            line = tty_in.readline()
            if not line:
                raise EOFError("tty EOF")
            return line.strip()
    except (OSError, EOFError):
        print(
            "[ERROR] 対話端末 (/dev/tty) から入力を読み取れませんでした。"
            "非対話環境では --non-interactive（必要に応じて --label も併用）を指定してください。",
            file=sys.stderr,
        )
        sys.exit(1)

chosen = None
if len(valid) == 1 and non_interactive:
    chosen = valid[0]
else:
    print("接続中の登録可能なデータ交換 USB:")
    for idx, c in enumerate(valid, start=1):
        ifaces_str = ",".join(c.get("interfaces") or ["08:06:50"])
        print(f"  [{idx}] {c['vid_pid']} serial={c['serial']} ifaces={ifaces_str} ({c['manufacturer']} / {c['product']})")
    if non_interactive:
        print("[ERROR] 複数台の USB が接続されているため --non-interactive では自動選択できません。", file=sys.stderr)
        sys.exit(1)
    pick = prompt_tty(f"登録する番号を入力してください (1-{len(valid)}): ")
    if not pick.isdigit() or not (1 <= int(pick) <= len(valid)):
        print("[ERROR] 無効な番号です。", file=sys.stderr)
        sys.exit(1)
    chosen = valid[int(pick) - 1]

label = custom_label
if not label and not non_interactive:
    label = prompt_tty(f"管理ラベルを入力してください（例: 総務部USB-1号 / 既定: {chosen['product']}）: ")
if not label:
    label = chosen["product"] or chosen["vid_pid"]

ledger = {"version": 1, "approved_usb": [], "internal_hids": []}
if ledger_path.is_file():
    ledger.update(json.loads(ledger_path.read_text(encoding="utf-8")))

jst = timezone(timedelta(hours=9))
now_iso = datetime.now(jst).isoformat(timespec="seconds")

entries = [e for e in ledger.get("approved_usb", []) if e.get("serial") != chosen["serial"]]
entries.append({
    "vid_pid": chosen["vid_pid"],
    "serial": chosen["serial"],
    "interfaces": chosen.get("interfaces") or ["08:06:50"],
    "label": label,
    "manufacturer": chosen["manufacturer"],
    "product": chosen["product"],
    "status": "active",
    "enrolled_at": now_iso,
    "revoked_at": "",
})
ledger["approved_usb"] = entries
ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
ledger_path.chmod(0o600)
print(f"[OK] 台帳へ登録しました: {label} ({chosen['vid_pid']} serial={chosen['serial']})")
PYEOF

  # 既存の internal_hids は台帳から自動継承されるため OEM 機の HID も安全に維持される
  apply_rules_file 0 0

  # 登録直後の自動マウント反映を短時間待機し、安全運用ガイドを表示する
  udevadm settle --timeout=5 2>/dev/null || true
  sleep 1
  local mounted_usb=""
  mounted_usb="$(findmnt -rn -o TARGET 2>/dev/null | awk 'index($1, "/run/cleangate-usb/") == 1' || true)"
  if [ -n "$mounted_usb" ]; then
    echo ""
    echo "[マウント確認] 承認済み USB はそのまま利用可能です（抜き差し不要）:"
    printf '%s\n' "$mounted_usb" | sed 's/^/  - /'
    echo "  ※物理的に取り外す場合は、必ず 'sudo umount /run/cleangate-usb/<名前>'（キオスク稼働中は画面の「USB を安全に取り外す」）を実行してから抜いてください。"
  else
    echo ""
    echo "[案内] 現在 /run/cleangate-usb 配下にマウントされていません。USB が未マウント状態であることを確認したうえで抜き差ししてください。"
  fi
}

cmd_revoke() {
  require_root
  local target_serial="${1:-}"
  if [ -z "$target_serial" ]; then
    echo "[ERROR] 失効する USB のシリアル番号を指定してください。" >&2
    exit 1
  fi
  if [ ! -f "$LEDGER_FILE" ]; then
    echo "[ERROR] 台帳ファイルが存在しません: $LEDGER_FILE" >&2
    exit 1
  fi

  python3 - "$LEDGER_FILE" "$target_serial" <<'PYEOF'
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import sys

ledger_path = Path(sys.argv[1])
target_serial = sys.argv[2].strip()
ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
jst = timezone(timedelta(hours=9))
now_iso = datetime.now(jst).isoformat(timespec="seconds")

found = False
for item in ledger.get("approved_usb", []):
    if item.get("serial") == target_serial and item.get("status", "active") == "active":
        item["status"] = "revoked"
        item["revoked_at"] = now_iso
        found = True

if not found:
    print(f"[ERROR] 有効な登録シリアルが見つかりません: {target_serial}", file=sys.stderr)
    sys.exit(1)

ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
ledger_path.chmod(0o600)
print(f"[OK] シリアル {target_serial} を失効しました。")
PYEOF

  apply_rules_file 0 0
}

cmd_list() {
  if [ ! -f "$LEDGER_FILE" ]; then
    echo "(承認済み USB 台帳は未作成です: $LEDGER_FILE)"
    return 0
  fi
  python3 - "$LEDGER_FILE" <<'PYEOF'
import json
from pathlib import Path
import sys

ledger = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
items = ledger.get("approved_usb", [])
if not items:
    print("(承認済み USB は登録されていません)")
    sys.exit(0)
print(f"{'STATUS':<8} {'VID:PID':<10} {'SERIAL':<24} {'LABEL'}")
for it in items:
    print(f"{it.get('status','active'):<8} {it.get('vid_pid',''):<10} {it.get('serial',''):<24} {it.get('label','')}")
PYEOF
}

cmd_rebuild() {
  require_root
  local dry_run=0
  local allow_hid=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --dry-run) dry_run=1; shift ;;
      --allow-internal-hid) allow_hid=1; shift ;;
      *) echo "[ERROR] 不明なオプション: $1" >&2; exit 1 ;;
    esac
  done
  apply_rules_file "$allow_hid" "$dry_run"
}

cmd_status() {
  echo "=== AI CleanGate USBGuard ステータス ==="
  printf "  usbguard.service : enabled=%s active=%s\n" \
    "$(systemctl is-enabled usbguard.service 2>/dev/null || echo 'unknown')" \
    "$(systemctl is-active usbguard.service 2>/dev/null || echo 'unknown')"
  if [ -f "$RULES_FILE" ]; then
    printf "  rules.conf       : %s\n" "$(stat -c '%U:%G %a (%s bytes)' "$RULES_FILE")"
  else
    echo "  rules.conf       : (未配置)"
  fi
  echo ""
  echo "--- 承認済み USB 台帳 ---"
  cmd_list
  if command -v usbguard >/dev/null 2>&1 && systemctl is-active usbguard.service >/dev/null 2>&1; then
    echo ""
    echo "--- 現在の接続デバイス (usbguard list-devices) ---"
    usbguard list-devices 2>/dev/null || true
  fi
}

cmd_emergency_disable() {
  require_root
  echo "[EMERGENCY] USBGuard を停止し、全 USB コントローラの認可を復元しています..."
  systemctl disable --now usbguard.service 2>/dev/null || true
  systemctl disable --now usbguard-dbus.service 2>/dev/null || true
  for p in /sys/bus/usb/devices/usb*/authorized_default; do
    [ -w "$p" ] && echo 1 > "$p" 2>/dev/null || true
  done
  for p in /sys/bus/usb/devices/*/authorized; do
    [ -w "$p" ] && echo 1 > "$p" 2>/dev/null || true
  done
  echo "[OK] USBGuard を安全停止し、カーネル USB 認可を復元しました。"
}

SUBCMD="${1:-}"
shift || true

case "$SUBCMD" in
  enroll) cmd_enroll "$@" ;;
  revoke) cmd_revoke "$@" ;;
  list) cmd_list ;;
  rebuild) cmd_rebuild "$@" ;;
  status) cmd_status ;;
  emergency-disable) cmd_emergency_disable ;;
  -h|--help|help|"") usage ;;
  *) echo "[ERROR] 不明なサブコマンド: $SUBCMD" >&2; usage; exit 1 ;;
esac
