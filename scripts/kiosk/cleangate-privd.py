#!/usr/bin/env python3
"""AI CleanGate ローカル特権ヘルパーデーモン (cleangate-privd).

cleangate-app.service（User=streamlit-svc, NoNewPrivileges=yes）から
Unix ドメインソケット経由で最小限の特権操作 5 種のみを安全に受理・実行する。

セキュリティ不変条件:
- Python 3 標準ライブラリのみ（外部依存なし）
- 接続ごとに SO_PEERCRED で呼び出し元 UID == streamlit-svc をカーネル検証
- 1 リクエスト最大 1024 バイト・改行終端 JSON・タイムアウト 5 秒
- シェル展開（shell=True）禁止・固定コマンド配列のみ
- 許可アクションは 5 種固定: set_time / eject_usb / power / enter_maintenance / check_bootkey_status
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from typing import Any, Callable

try:
    import grp
    import pwd
except ImportError:  # pragma: no cover - Windows 開発機でのインポート互換
    grp = None  # type: ignore[assignment]
    pwd = None  # type: ignore[assignment]

try:
    import syslog
except ImportError:  # pragma: no cover - Windows 開発機でのインポート互換
    syslog = None  # type: ignore[assignment]

DEFAULT_SOCKET_PATH = Path("/run/cleangate-privd/control.sock")
DEFAULT_ALLOWED_USER = "streamlit-svc"
DEFAULT_USB_MOUNT_BASE = Path("/run/cleangate-usb")
DEFAULT_CLOCK_HELPER = Path("/usr/local/sbin/cleangate-set-time")
DEFAULT_MAINT_HELPER = Path("/usr/local/sbin/cleangate-enter-maintenance")
DEFAULT_MOUNTS_FILE = Path("/proc/mounts")
DEFAULT_BOOTKEY_LEDGER = Path("/etc/cleangate/bootkey-slots.json")
DEFAULT_SYSFS_USB_DIR = Path("/sys/bus/usb/devices")
DEFAULT_DISK_BY_LABEL_DIR = Path("/dev/disk/by-label")
BOOTKEY_LABEL = "CG_BOOTKEY"

MAX_REQUEST_BYTES = 1024
SOCKET_TIMEOUT_SEC = 5.0
DEFERRED_EXEC_DELAY_SEC = 1.0
_MIN_VALID_YEAR = 2020
_MAX_VALID_YEAR = 2099
_DATETIME_RE = re.compile(
    r"^20[2-9][0-9]-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01]) "
    r"([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]$"
)
_OCTAL_ESC_RE = re.compile(r"\\([0-7]{3})")
_ALLOWED_ACTIONS = frozenset(
    {"set_time", "eject_usb", "power", "enter_maintenance", "check_bootkey_status"}
)


def _audit_log(level: str, message: str) -> None:
    """syslog / stderr へ機密情報を含まない監査ログを出力する."""
    safe_msg = message.replace("\r", " ").replace("\n", " ")[:400]
    if syslog is not None:
        prio = syslog.LOG_ERR if level == "ERROR" else (syslog.LOG_WARNING if level == "WARN" else syslog.LOG_INFO)
        try:
            syslog.syslog(prio, f"cleangate-privd [{level}] {safe_msg}")
        except OSError:
            pass
    print(f"[cleangate-privd][{level}] {safe_msg}", file=sys.stderr, flush=True)


def _unescape_proc_mount_field(raw: str) -> str:
    """/proc/mounts の 8 進エスケープ（例: \\040 -> 空白）を復元する."""
    return _OCTAL_ESC_RE.sub(lambda m: chr(int(m.group(1), 8)), raw)


def find_mounted_device_for_path(
    target_mount: Path,
    *,
    mounts_file: Path = DEFAULT_MOUNTS_FILE,
) -> str | None:
    """/proc/mounts を照合し、指定マウントポイントに一致するブロックデバイスパスを返す."""
    if not mounts_file.is_file():
        return None
    try:
        resolved_target = str(target_mount.resolve())
        content = mounts_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    for line in content.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        dev = _unescape_proc_mount_field(parts[0])
        mp = _unescape_proc_mount_field(parts[1])
        if mp == resolved_target:
            return dev
    return None


def validate_target_time(target_time: Any) -> tuple[bool, str]:
    """時刻文字列が 2020〜2099 年の実在暦日時（YYYY-MM-DD HH:MM:SS）か厳格検証する."""
    if not isinstance(target_time, str):
        return False, "日時は文字列で指定してください。"
    cleaned = target_time.strip()
    if not _DATETIME_RE.fullmatch(cleaned):
        return False, "日時形式が不正です（YYYY-MM-DD HH:MM:SS / 2020〜2099 年）。"
    try:
        parsed = datetime.strptime(cleaned, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False, f"存在しない暦日時が指定されました: {cleaned}"
    if not (_MIN_VALID_YEAR <= parsed.year <= _MAX_VALID_YEAR):
        return False, f"年は {_MIN_VALID_YEAR}〜{_MAX_VALID_YEAR} の範囲で指定してください。"
    return True, cleaned


def validate_usb_mount_path(
    raw_mount_path: Any,
    *,
    usb_mount_base: Path = DEFAULT_USB_MOUNT_BASE,
    mounts_file: Path = DEFAULT_MOUNTS_FILE,
) -> tuple[bool, Path | None, str | None, str]:
    """USB 取り外し対象パスが許可ベース直下 1 階層かつ実マウントであることを検証する."""
    if not isinstance(raw_mount_path, str):
        return False, None, None, "マウントパスは文字列で指定してください。"
    if "\x00" in raw_mount_path or "\n" in raw_mount_path or "\r" in raw_mount_path:
        return False, None, None, "マウントパスに不正な制御文字が含まれています。"
    cleaned = raw_mount_path.strip()
    if not cleaned:
        return False, None, None, "マウントパスが空です。"

    candidate = Path(cleaned)
    if not candidate.is_absolute():
        return False, None, None, "マウントパスは絶対パスで指定してください。"
    if ".." in candidate.parts:
        return False, None, None, "マウントパスに上位参照（..）は使用できません。"

    try:
        base_resolved = usb_mount_base.resolve()
        cand_resolved = candidate.resolve()
    except OSError as exc:
        return False, None, None, f"マウントパスの解決に失敗しました: {exc}"

    if cand_resolved == base_resolved or cand_resolved.parent != base_resolved:
        return (
            False,
            None,
            None,
            f"許可されていないマウントパスです（{base_resolved} 直下のみ許可）。",
        )
    if not cand_resolved.name or cand_resolved.name.startswith("."):
        return False, None, None, "マウントディレクトリ名が不正です。"

    device = find_mounted_device_for_path(cand_resolved, mounts_file=mounts_file)
    if device is None:
        return False, None, None, f"指定された USB はマウントされていません: {cand_resolved.name}"

    return True, cand_resolved, device, ""


def _sanitize_memo(raw: Any) -> str:
    """起動鍵メモ文字列から制御文字を除去し安全な表示長へ整形する."""
    text = str(raw or "")
    cleaned = "".join(ch for ch in text if ord(ch) >= 32).strip()
    return cleaned[:64]


def detect_bootkey_presence(
    *,
    bootkey_ledger_path: Path = DEFAULT_BOOTKEY_LEDGER,
    sysfs_usb_dir: Path = DEFAULT_SYSFS_USB_DIR,
    disk_by_label_dir: Path = DEFAULT_DISK_BY_LABEL_DIR,
    bootkey_label: str = BOOTKEY_LABEL,
) -> dict[str, Any]:
    """起動鍵 USB（正鍵・予備合鍵）が現在物理的に接続されているか読み取り専用で判定する.

    USBGuard により起動鍵 USB が OS 起動後に block（ドライバ未バインド）された状態でも、
    sysfs (/sys/bus/usb/devices/*/serial) と bootkey-slots.json の照合により確実に検知する。
    シリアル番号やデバイスパス等の機器固有情報は応答へ含めない。
    """
    active_slots: list[dict[str, str]] = []
    if bootkey_ledger_path.is_file():
        try:
            loaded = json.loads(bootkey_ledger_path.read_text(encoding="utf-8"))
            slots_obj = loaded.get("slots") if isinstance(loaded, dict) else None
            if isinstance(slots_obj, dict):
                for entry in slots_obj.values():
                    if not isinstance(entry, dict):
                        continue
                    if str(entry.get("status") or "").strip().lower() != "active":
                        continue
                    serial = str(entry.get("usb_serial") or entry.get("serial") or "").strip()
                    role = str(entry.get("role") or "unknown").strip().lower()
                    if role not in {"primary", "spare"}:
                        role = "unknown"
                    memo = _sanitize_memo(entry.get("memo"))
                    active_slots.append({"serial": serial, "role": role, "memo": memo})
        except (OSError, ValueError) as exc:
            _audit_log("WARN", f"bootkey ledger unreadable or malformed ({bootkey_ledger_path}): {exc}")

    connected_serials: set[str] = set()
    if sysfs_usb_dir.is_dir():
        try:
            for dev_dir in sysfs_usb_dir.iterdir():
                if ":" in dev_dir.name:
                    continue
                serial_file = dev_dir / "serial"
                if not serial_file.is_file():
                    continue
                try:
                    ser = serial_file.read_text(encoding="utf-8", errors="ignore").strip()
                except OSError:
                    continue
                if ser:
                    connected_serials.add(ser)
        except OSError:
            pass

    matched = [s for s in active_slots if s["serial"] and s["serial"] in connected_serials]
    if matched:
        matched.sort(key=lambda s: (0 if s["role"] == "primary" else (1 if s["role"] == "spare" else 2)))
        top = matched[0]
        return {
            "inserted": True,
            "role": top["role"],
            "memo": top["memo"],
            "matched_count": len(matched),
        }

    # フォールバック: 台帳未配置・シリアル空の環境でも /dev/disk/by-label/CG_BOOTKEY 存在時は検知
    label_dev = disk_by_label_dir / bootkey_label
    try:
        label_exists = label_dev.exists()
    except OSError:
        label_exists = False
    if label_exists:
        if len(active_slots) == 1 and not active_slots[0]["serial"]:
            role = active_slots[0]["role"]
            memo = active_slots[0]["memo"]
        else:
            role = "unknown"
            memo = ""
        return {
            "inserted": True,
            "role": role,
            "memo": memo,
            "matched_count": 1,
        }

    return {
        "inserted": False,
        "role": "",
        "memo": "",
        "matched_count": 0,
    }


@dataclass(frozen=True)
class CommandResult:
    """外部コマンド実行結果."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


CommandRunner = Callable[[list[str], float], CommandResult]


def default_command_runner(argv: list[str], timeout: float = 15.0) -> CommandResult:
    """シェル展開なしで固定コマンド配列を実行する."""
    try:
        proc = subprocess.run(
            argv,
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return CommandResult(returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)
    except subprocess.TimeoutExpired:
        return CommandResult(returncode=124, stderr="コマンドの実行がタイムアウトしました。")
    except OSError as exc:
        return CommandResult(returncode=127, stderr=str(exc))


@dataclass(frozen=True)
class DispatchOutcome:
    """特権リクエスト処理結果（応答送信後に実行する遅延処理を含む）."""

    response: dict[str, Any]
    deferred_fn: Callable[[], None] | None = None


class PrivilegedDispatcher:
    """許可された 5 操作（set_time / eject_usb / power / enter_maintenance / check_bootkey_status）を検証・実行する."""

    def __init__(
        self,
        *,
        usb_mount_base: Path = DEFAULT_USB_MOUNT_BASE,
        clock_helper_path: Path = DEFAULT_CLOCK_HELPER,
        maintenance_helper_path: Path = DEFAULT_MAINT_HELPER,
        mounts_file: Path = DEFAULT_MOUNTS_FILE,
        bootkey_ledger_path: Path = DEFAULT_BOOTKEY_LEDGER,
        sysfs_usb_dir: Path = DEFAULT_SYSFS_USB_DIR,
        disk_by_label_dir: Path = DEFAULT_DISK_BY_LABEL_DIR,
        runner: CommandRunner = default_command_runner,
        deferred_delay_sec: float = DEFERRED_EXEC_DELAY_SEC,
    ) -> None:
        self.usb_mount_base = Path(usb_mount_base)
        self.clock_helper_path = Path(clock_helper_path)
        self.maintenance_helper_path = Path(maintenance_helper_path)
        self.mounts_file = Path(mounts_file)
        self.bootkey_ledger_path = Path(bootkey_ledger_path)
        self.sysfs_usb_dir = Path(sysfs_usb_dir)
        self.disk_by_label_dir = Path(disk_by_label_dir)
        self.runner = runner
        self.deferred_delay_sec = max(0.0, float(deferred_delay_sec))
        self._usb_lock = threading.Lock()

    def handle_raw_request(self, raw_bytes: bytes, *, peer_uid: int | None = None, peer_pid: int | None = None) -> DispatchOutcome:
        """受信バイト列を検証し、ディスパッチ結果を返す."""
        if not raw_bytes:
            return DispatchOutcome({"ok": False, "message": "空のリクエストです。"})
        if len(raw_bytes) > MAX_REQUEST_BYTES:
            return DispatchOutcome({"ok": False, "message": "リクエストサイズが上限（1024バイト）を超えています。"})
        try:
            text = raw_bytes.decode("utf-8").strip()
            payload = json.loads(text)
        except (UnicodeDecodeError, ValueError):
            return DispatchOutcome({"ok": False, "message": "リクエストの JSON 形式が不正です。"})

        if not isinstance(payload, dict):
            return DispatchOutcome({"ok": False, "message": "リクエストは JSON オブジェクトで指定してください。"})

        action = payload.get("action")
        if not isinstance(action, str) or action not in _ALLOWED_ACTIONS:
            _audit_log("WARN", f"rejected unknown action uid={peer_uid} pid={peer_pid}")
            return DispatchOutcome({"ok": False, "message": "許可されていない操作が指定されました。"})

        if action == "set_time":
            return self._handle_set_time(payload, peer_uid=peer_uid, peer_pid=peer_pid)
        if action == "eject_usb":
            return self._handle_eject_usb(payload, peer_uid=peer_uid, peer_pid=peer_pid)
        if action == "power":
            return self._handle_power(payload, peer_uid=peer_uid, peer_pid=peer_pid)
        if action == "check_bootkey_status":
            return self._handle_check_bootkey_status()
        return self._handle_enter_maintenance(peer_uid=peer_uid, peer_pid=peer_pid)

    def _handle_check_bootkey_status(self) -> DispatchOutcome:
        detail = detect_bootkey_presence(
            bootkey_ledger_path=self.bootkey_ledger_path,
            sysfs_usb_dir=self.sysfs_usb_dir,
            disk_by_label_dir=self.disk_by_label_dir,
        )
        msg = "起動鍵 USB が挿入されています。" if detail["inserted"] else "起動鍵 USB は挿入されていません。"
        return DispatchOutcome({"ok": True, "message": msg, "detail": detail})

    def _handle_set_time(
        self,
        payload: dict[str, Any],
        *,
        peer_uid: int | None,
        peer_pid: int | None,
    ) -> DispatchOutcome:
        ok, validated = validate_target_time(payload.get("target_time"))
        if not ok:
            return DispatchOutcome({"ok": False, "message": validated})

        _audit_log("INFO", f"action=set_time target={validated} uid={peer_uid} pid={peer_pid}")

        if self.clock_helper_path.is_file() and os.access(self.clock_helper_path, os.X_OK):
            res = self.runner([str(self.clock_helper_path), validated], 15.0)
            if res.returncode != 0:
                detail = (res.stderr or res.stdout or f"exit={res.returncode}").strip()
                _audit_log("ERROR", f"action=set_time failed rc={res.returncode} detail={detail[:160]}")
                return DispatchOutcome({"ok": False, "message": f"OS 時刻の更新に失敗しました: {detail}"})
            out_msg = (res.stdout or "").strip() or "OS 時刻およびハードウェアクロック（RTC）を更新しました。"
            return DispatchOutcome({"ok": True, "message": out_msg})

        # フォールバック（/usr/local/sbin/cleangate-set-time 未配置環境向け）
        self.runner(["timedatectl", "set-ntp", "false"], 10.0)
        res = self.runner(["timedatectl", "set-time", validated], 15.0)
        if res.returncode != 0:
            detail = (res.stderr or res.stdout or f"exit={res.returncode}").strip()
            _audit_log("ERROR", f"action=set_time fallback failed rc={res.returncode}")
            return DispatchOutcome({"ok": False, "message": f"OS 時刻の更新に失敗しました: {detail}"})
        hw_res = self.runner(["hwclock", "--systohc"], 10.0)
        if hw_res.returncode != 0:
            hw_detail = (hw_res.stderr or hw_res.stdout or f"exit={hw_res.returncode}").strip()
            _audit_log("WARN", f"action=set_time hwclock sync failed rc={hw_res.returncode} detail={hw_detail[:160]}")
        return DispatchOutcome({"ok": True, "message": f"OS 時刻を {validated} へ更新しました。"})

    def _resolve_parent_block_device(self, device: str) -> str | None:
        if not device.startswith("/dev/"):
            return None
        res = self.runner(["lsblk", "-no", "PKNAME", device], 5.0)
        if res.returncode == 0:
            pk = (res.stdout or "").strip().splitlines()
            if pk and pk[0].strip():
                cand = f"/dev/{pk[0].strip()}"
                if re.fullmatch(r"/dev/[A-Za-z0-9_.-]+", cand):
                    return cand
        return device

    def _handle_eject_usb(
        self,
        payload: dict[str, Any],
        *,
        peer_uid: int | None,
        peer_pid: int | None,
    ) -> DispatchOutcome:
        with self._usb_lock:
            return self._handle_eject_usb_locked(payload, peer_uid=peer_uid, peer_pid=peer_pid)

    def _handle_eject_usb_locked(
        self,
        payload: dict[str, Any],
        *,
        peer_uid: int | None,
        peer_pid: int | None,
    ) -> DispatchOutcome:
        ok, mount_path, device, err = validate_usb_mount_path(
            payload.get("mount_path"),
            usb_mount_base=self.usb_mount_base,
            mounts_file=self.mounts_file,
        )
        if not ok or mount_path is None:
            _audit_log("WARN", f"action=eject_usb rejected uid={peer_uid} pid={peer_pid} reason={err}")
            return DispatchOutcome({"ok": False, "message": err})

        _audit_log(
            "INFO",
            f"action=eject_usb label={mount_path.name} dev={device or 'unknown'} uid={peer_uid} pid={peer_pid}",
        )

        # 1. キャッシュ書出し完了を保証
        self.runner(["sync"], 15.0)

        # 2. 安全アンマウント
        umount_res = self.runner(["umount", str(mount_path)], 15.0)
        if umount_res.returncode != 0:
            detail = (umount_res.stderr or umount_res.stdout or f"exit={umount_res.returncode}").strip()
            _audit_log("ERROR", f"action=eject_usb umount failed label={mount_path.name} rc={umount_res.returncode}")
            return DispatchOutcome(
                {
                    "ok": False,
                    "message": (
                        f"USB メモリ（{mount_path.name}）の取り外しに失敗しました。"
                        f"処理中でないことを確認してから再実行してください（{detail}）。"
                    ),
                }
            )

        # 3. systemd 自動マウントユニット状態＆ステートファイルのクリーンアップ（ベストエフォート）
        if device and device.startswith("/dev/"):
            dev_short = Path(device).name
            if re.fullmatch(r"[A-Za-z0-9_.-]+", dev_short):
                state_file = self.usb_mount_base / ".state" / f"{dev_short}.path"
                try:
                    if state_file.is_file():
                        state_file.unlink()
                except OSError:
                    pass
                self.runner(["systemctl", "stop", f"cleangate-usb-mount@{dev_short}.service"], 10.0)

        # 4. 物理電源断（ベストエフォート：udisksctl power-off）
        powered_off = False
        if device and device.startswith("/dev/"):
            parent_dev = self._resolve_parent_block_device(device)
            if parent_dev:
                po_res = self.runner(["udisksctl", "power-off", "-b", parent_dev], 10.0)
                powered_off = po_res.returncode == 0

        # 5. 空マウントディレクトリ撤去（ベストエフォート）
        try:
            mount_path.rmdir()
        except OSError:
            pass

        return DispatchOutcome(
            {
                "ok": True,
                "message": f"USB メモリ（{mount_path.name}）を安全に取り外しました。そのまま抜いて構いません。",
                "detail": {"label": mount_path.name, "powered_off": powered_off},
            }
        )

    def _handle_power(
        self,
        payload: dict[str, Any],
        *,
        peer_uid: int | None,
        peer_pid: int | None,
    ) -> DispatchOutcome:
        mode = payload.get("mode")
        if mode not in {"poweroff", "reboot"}:
            return DispatchOutcome({"ok": False, "message": "電源操作モードは poweroff または reboot を指定してください。"})

        _audit_log("INFO", f"action=power mode={mode} uid={peer_uid} pid={peer_pid}")

        def _deferred() -> None:
            if self.deferred_delay_sec > 0:
                time.sleep(self.deferred_delay_sec)
            res = self.runner(["systemctl", mode], 15.0)
            if res.returncode != 0:
                detail = (res.stderr or res.stdout or f"exit={res.returncode}").strip()
                _audit_log("ERROR", f"action=power mode={mode} failed rc={res.returncode} detail={detail[:160]}")

        msg = "端末の電源を切ります…" if mode == "poweroff" else "端末を再起動します…"
        return DispatchOutcome({"ok": True, "message": msg, "detail": {"mode": mode}}, deferred_fn=_deferred)

    def _handle_enter_maintenance(
        self,
        *,
        peer_uid: int | None,
        peer_pid: int | None,
    ) -> DispatchOutcome:
        if not self.maintenance_helper_path.is_file() or not os.access(self.maintenance_helper_path, os.X_OK):
            return DispatchOutcome(
                {
                    "ok": False,
                    "message": (
                        "保守モード切替スクリプトが配置されていません。"
                        f"導入元の保守窓口へ連絡してください（{self.maintenance_helper_path}）。"
                    ),
                }
            )

        _audit_log("INFO", f"action=enter_maintenance uid={peer_uid} pid={peer_pid}")

        def _deferred() -> None:
            if self.deferred_delay_sec > 0:
                time.sleep(self.deferred_delay_sec)
            res = self.runner([str(self.maintenance_helper_path)], 30.0)
            if res.returncode != 0:
                detail = (res.stderr or res.stdout or f"exit={res.returncode}").strip()
                _audit_log("ERROR", f"action=enter_maintenance failed rc={res.returncode} detail={detail[:160]}")

        return DispatchOutcome(
            {
                "ok": True,
                "message": "保守モードへ切り替えます。まもなく保守管理者（cg-admin）のログイン画面が表示されます…",
            },
            deferred_fn=_deferred,
        )


def get_peer_credentials(conn: socket.socket) -> tuple[int, int, int]:
    """Unix ドメインソケット接続元の (pid, uid, gid) を SO_PEERCRED (struct ucred) で取得する（Linux 専用）."""
    so_peercred = getattr(socket, "SO_PEERCRED", 17)
    raw = conn.getsockopt(socket.SOL_SOCKET, so_peercred, struct.calcsize("iII"))
    pid, uid, gid = struct.unpack("iII", raw)
    return int(pid), int(uid), int(gid)


def _read_request_line(conn: socket.socket) -> bytes:
    """ソケットから最大 MAX_REQUEST_BYTES + 1 バイト（改行終端）を読み取る."""
    chunks: list[bytes] = []
    total = 0
    while total <= MAX_REQUEST_BYTES:
        chunk = conn.recv(min(256, MAX_REQUEST_BYTES + 1 - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if b"\n" in chunk:
            break
    data = b"".join(chunks)
    if b"\n" in data:
        data = data.split(b"\n", 1)[0]
    return data


class PrivdServer:
    """Unix ドメインソケット上で動作する特権ヘルパーデーモン本体."""

    def __init__(
        self,
        *,
        socket_path: Path = DEFAULT_SOCKET_PATH,
        allowed_uid: int,
        allowed_gid: int | None = None,
        dispatcher: PrivilegedDispatcher | None = None,
        peer_cred_fn: Callable[[socket.socket], tuple[int, int, int]] = get_peer_credentials,
    ) -> None:
        self.socket_path = Path(socket_path)
        self.allowed_uid = int(allowed_uid)
        self.allowed_gid = int(allowed_gid) if allowed_gid is not None else None
        self.dispatcher = dispatcher or PrivilegedDispatcher()
        self.peer_cred_fn = peer_cred_fn
        self._stop_event = threading.Event()
        self._sock: socket.socket | None = None
        self._deferred_lock = threading.Lock()
        self._deferred_threads: list[threading.Thread] = []
        self._max_workers = 4

    def stop(self) -> None:
        self._stop_event.set()
        sock = self._sock
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def join_deferred(self, *, timeout: float = 5.0) -> None:
        """起動済みの遅延実行スレッド（power / enter_maintenance）の完了を有限時間で待機する."""
        with self._deferred_lock:
            threads = list(self._deferred_threads)
            self._deferred_threads = [t for t in threads if t.is_alive()]
        deadline = time.monotonic() + max(0.0, float(timeout))
        for t in threads:
            rem = max(0.0, deadline - time.monotonic())
            if rem <= 0.0:
                break
            t.join(timeout=rem)

    def _prepare_socket(self) -> socket.socket:
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self.socket_path.exists() or self.socket_path.is_symlink():
            self.socket_path.unlink()

        old_umask = os.umask(0o077)
        try:
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(self.socket_path))
            if self.allowed_gid is not None and hasattr(os, "chown") and os.geteuid() == 0:
                os.chown(self.socket_path, 0, self.allowed_gid)
            os.chmod(self.socket_path, 0o660)
            srv.listen(8)
            srv.settimeout(0.5)
        finally:
            os.umask(old_umask)
        return srv

    def _handle_client(self, conn: socket.socket) -> None:
        deferred_fn: Callable[[], None] | None = None
        try:
            conn.settimeout(SOCKET_TIMEOUT_SEC)
            try:
                peer_pid, peer_uid, _peer_gid = self.peer_cred_fn(conn)
            except OSError as exc:
                _audit_log("ERROR", f"SO_PEERCRED failed: {exc}")
                self._send_json(conn, {"ok": False, "message": "接続元の認証情報を取得できませんでした。"})
                return

            if peer_uid != self.allowed_uid:
                _audit_log(
                    "WARN",
                    f"unauthorized peer rejected uid={peer_uid} expected_uid={self.allowed_uid} pid={peer_pid}",
                )
                self._send_json(conn, {"ok": False, "message": "この操作を実行する権限がありません。"})
                return

            raw = _read_request_line(conn)
            outcome = self.dispatcher.handle_raw_request(raw, peer_uid=peer_uid, peer_pid=peer_pid)
            self._send_json(conn, outcome.response)
            deferred_fn = outcome.deferred_fn
        except socket.timeout:
            self._send_json(conn, {"ok": False, "message": "リクエスト受信がタイムアウトしました。"})
        except Exception as exc:  # pragma: no cover - 防御的キャッチ
            _audit_log("ERROR", f"unexpected error: {exc}")
            self._send_json(conn, {"ok": False, "message": "特権ヘルパー内部でエラーが発生しました。"})
        finally:
            try:
                conn.close()
            except OSError:
                pass

        if deferred_fn is not None:
            t = threading.Thread(target=deferred_fn, daemon=False)
            with self._deferred_lock:
                self._deferred_threads = [th for th in self._deferred_threads if th.is_alive()]
                self._deferred_threads.append(t)
                t.start()

    @staticmethod
    def _send_json(conn: socket.socket, obj: dict[str, Any]) -> None:
        try:
            encoded = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
            conn.sendall(encoded)
        except OSError:
            pass

    def serve_forever(self) -> None:
        self._sock = self._prepare_socket()
        _audit_log(
            "INFO",
            f"listening on {self.socket_path} (allowed_uid={self.allowed_uid}, allowed_gid={self.allowed_gid})",
        )
        # 長時間操作（eject_usb 等）が短時間照会（check_bootkey_status）を詰まらせないよう有界ワーカーで処理
        try:
            with ThreadPoolExecutor(max_workers=self._max_workers, thread_name_prefix="privd-worker") as pool:
                while not self._stop_event.is_set():
                    try:
                        conn, _ = self._sock.accept()
                    except socket.timeout:
                        continue
                    except OSError:
                        if self._stop_event.is_set():
                            break
                        raise
                    pool.submit(self._handle_client, conn)
        finally:
            try:
                self._sock.close()
            except OSError:
                pass
            try:
                if self.socket_path.exists():
                    self.socket_path.unlink()
            except OSError:
                pass
            self.join_deferred(timeout=5.0)
            _audit_log("INFO", "stopped cleanly")


def resolve_allowed_ids(allowed_user: str, allowed_uid: int | None, allowed_gid: int | None) -> tuple[int, int | None]:
    """許可 UID / GID を解決する."""
    if allowed_uid is not None:
        return int(allowed_uid), (int(allowed_gid) if allowed_gid is not None else None)
    if pwd is None:
        raise RuntimeError("Linux 以外の環境では --allowed-uid を明示指定してください。")
    pw = pwd.getpwnam(allowed_user)
    gid = int(allowed_gid) if allowed_gid is not None else int(pw.pw_gid)
    if grp is not None and allowed_gid is None:
        try:
            gid = int(grp.getgrnam(allowed_user).gr_gid)
        except KeyError:
            pass
    return int(pw.pw_uid), gid


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI CleanGate ローカル特権ヘルパーデーモン (cleangate-privd)")
    parser.add_argument("--socket", type=Path, default=DEFAULT_SOCKET_PATH, help="待受 Unix ソケットパス")
    parser.add_argument("--allowed-user", default=DEFAULT_ALLOWED_USER, help="接続を許可する OS ユーザー名")
    parser.add_argument("--allowed-uid", type=int, default=None, help="接続を許可する UID（指定時は --allowed-user より優先）")
    parser.add_argument("--allowed-gid", type=int, default=None, help="ソケット所有 GID")
    parser.add_argument("--usb-mount-base", type=Path, default=DEFAULT_USB_MOUNT_BASE, help="許可 USB マウント親ディレクトリ")
    parser.add_argument("--clock-helper", type=Path, default=DEFAULT_CLOCK_HELPER, help="時刻設定ヘルパーパス")
    parser.add_argument("--maintenance-helper", type=Path, default=DEFAULT_MAINT_HELPER, help="保守モード切替スクリプトパス")
    args = parser.parse_args(argv)

    uid, gid = resolve_allowed_ids(args.allowed_user, args.allowed_uid, args.allowed_gid)
    dispatcher = PrivilegedDispatcher(
        usb_mount_base=args.usb_mount_base,
        clock_helper_path=args.clock_helper,
        maintenance_helper_path=args.maintenance_helper,
    )
    server = PrivdServer(
        socket_path=args.socket,
        allowed_uid=uid,
        allowed_gid=gid,
        dispatcher=dispatcher,
    )

    def _on_signal(_signum: int, _frame: Any) -> None:
        server.stop()

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
