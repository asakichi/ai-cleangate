"""AI CleanGate ローカル特権ヘルパー（cleangate-privd）クライアント連携モジュール.

キオスク構成（cleangate-app.service: NoNewPrivileges=yes）から Unix ソケット経由で
許可された 5 操作（set_time / eject_usb / power / enter_maintenance / check_bootkey_status）のみを呼び出し、
監査ログおよび管理者 PIN 再認証と統合する。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import platform
import socket
import stat
from typing import Any, Callable, Literal

from src.audit_log import AuditLogger, sanitize_audit_note_value
from src.auth import AuthStore, AuthUser, has_permission, verify_admin_reauth
from src.config import get_privd_socket_path

DEFAULT_PRIVD_TIMEOUT_SEC = 10.0
_MAX_RESPONSE_BYTES = 4096


@dataclass(frozen=True)
class PrivResponse:
    """cleangate-privd からの応答."""

    ok: bool
    message: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BootkeyStatus:
    """起動鍵 USB（正鍵・予備合鍵）の現在接続状態."""

    inserted: bool
    role: str = ""
    memo: str = ""
    available: bool = False


def format_bootkey_display_label(status: BootkeyStatus) -> str:
    """起動鍵 USB の種別と管理メモを平易な表示名へ整形する."""
    if status.role == "primary":
        kind = "正鍵 USB"
    elif status.role == "spare":
        kind = "予備合鍵 USB"
    else:
        kind = "起動鍵 USB"
    memo = status.memo.strip()
    return f"{kind}（{memo}）" if memo else kind


def resolve_privd_socket_path(socket_path: Path | None = None) -> Path:
    """使用する特権ヘルパーソケットのパスを返す."""
    if socket_path is not None:
        return Path(socket_path)
    return get_privd_socket_path()


def is_privd_available(socket_path: Path | None = None) -> bool:
    """Linux 上で cleangate-privd の Unix ソケットが接続可能な状態にあるか判定する."""
    if platform.system().lower() != "linux" or not hasattr(socket, "AF_UNIX"):
        return False
    path = resolve_privd_socket_path(socket_path)
    try:
        st_mode = path.stat().st_mode
    except OSError:
        return False
    if not stat.S_ISSOCK(st_mode):
        return False
    return os.access(path, os.R_OK | os.W_OK)


def send_priv_request(
    payload: dict[str, Any],
    *,
    socket_path: Path | None = None,
    timeout: float = DEFAULT_PRIVD_TIMEOUT_SEC,
) -> PrivResponse:
    """cleangate-privd へ JSON リクエストを 1 行送信し、応答を受信する."""
    if not hasattr(socket, "AF_UNIX"):
        return PrivResponse(
            ok=False,
            message="この操作は専用端末（Ubuntu）でのみ実行できます。",
        )

    sock_path = resolve_privd_socket_path(socket_path)
    if not sock_path.exists():
        return PrivResponse(
            ok=False,
            message="特権ヘルパーサービス（cleangate-privd）が起動していません。保守窓口へ連絡してください。",
        )

    encoded = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as cli:
            cli.settimeout(float(timeout))
            cli.connect(str(sock_path))
            cli.sendall(encoded)
            chunks: list[bytes] = []
            total = 0
            while total < _MAX_RESPONSE_BYTES:
                chunk = cli.recv(min(512, _MAX_RESPONSE_BYTES - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if b"\n" in chunk:
                    break
    except PermissionError:
        return PrivResponse(ok=False, message="特権ヘルパーへの接続権限がありません。")
    except ConnectionRefusedError:
        return PrivResponse(
            ok=False,
            message="特権ヘルパーサービス（cleangate-privd）へ接続できません。サービスが稼働しているか確認してください。",
        )
    except FileNotFoundError:
        return PrivResponse(
            ok=False,
            message="特権ヘルパーサービス（cleangate-privd）が起動していません。保守窓口へ連絡してください。",
        )
    except (socket.timeout, TimeoutError):
        return PrivResponse(ok=False, message="特権ヘルパーからの応答がタイムアウトしました。")
    except OSError:
        return PrivResponse(
            ok=False,
            message="特権ヘルパーとの通信に失敗しました。端末状態を確認して再試行してください。",
        )

    raw_resp = b"".join(chunks).split(b"\n", 1)[0].decode("utf-8", errors="replace").strip()
    if not raw_resp:
        return PrivResponse(ok=False, message="特権ヘルパーから空の応答が返されました。")
    try:
        data = json.loads(raw_resp)
    except ValueError:
        return PrivResponse(ok=False, message="特権ヘルパーの応答形式が不正です。")
    if not isinstance(data, dict):
        return PrivResponse(ok=False, message="特権ヘルパーの応答形式が不正です。")

    ok = bool(data.get("ok", False))
    msg = str(data.get("message") or ("完了しました。" if ok else "操作に失敗しました。"))
    detail = data.get("detail") if isinstance(data.get("detail"), dict) else {}
    return PrivResponse(ok=ok, message=msg, detail=detail)


def _dispatch_priv_action(
    payload: dict[str, Any],
    *,
    socket_path: Path | None = None,
    requester: Callable[[dict[str, Any]], PrivResponse] | None = None,
    timeout: float = DEFAULT_PRIVD_TIMEOUT_SEC,
) -> PrivResponse:
    """特権ヘルパー操作の共通ディスパッチャ."""
    if requester is not None:
        return requester(payload)
    return send_priv_request(payload, socket_path=socket_path, timeout=timeout)


def request_set_time(
    target_time_str: str,
    *,
    socket_path: Path | None = None,
    requester: Callable[[dict[str, Any]], PrivResponse] | None = None,
) -> PrivResponse:
    """cleangate-privd 経由で OS 時刻・RTC を校正する."""
    return _dispatch_priv_action(
        {"action": "set_time", "target_time": str(target_time_str).strip()},
        socket_path=socket_path,
        requester=requester,
    )


def request_eject_usb(
    mount_path: Path | str,
    *,
    socket_path: Path | None = None,
    requester: Callable[[dict[str, Any]], PrivResponse] | None = None,
) -> PrivResponse:
    """cleangate-privd 経由で承認済み USB メモリを安全に取り外す."""
    return _dispatch_priv_action(
        {"action": "eject_usb", "mount_path": str(mount_path)},
        socket_path=socket_path,
        requester=requester,
    )


def request_power(
    mode: Literal["poweroff", "reboot"],
    *,
    socket_path: Path | None = None,
    requester: Callable[[dict[str, Any]], PrivResponse] | None = None,
) -> PrivResponse:
    """cleangate-privd 経由で端末の電源オフまたは再起動を実行する."""
    if mode not in ("poweroff", "reboot"):
        return PrivResponse(ok=False, message="電源操作モードが不正です。")
    return _dispatch_priv_action(
        {"action": "power", "mode": mode},
        socket_path=socket_path,
        requester=requester,
    )


def request_enter_maintenance(
    *,
    socket_path: Path | None = None,
    requester: Callable[[dict[str, Any]], PrivResponse] | None = None,
) -> PrivResponse:
    """cleangate-privd 経由で保守管理者ログイン画面へ切り替える."""
    return _dispatch_priv_action(
        {"action": "enter_maintenance"},
        socket_path=socket_path,
        requester=requester,
    )


def request_bootkey_status(
    *,
    socket_path: Path | None = None,
    requester: Callable[[dict[str, Any]], PrivResponse] | None = None,
    timeout: float = 2.0,
) -> BootkeyStatus:
    """cleangate-privd 経由で起動鍵 USB が挿入されたままかを確認する（非キオスク環境では安全に未挿入扱い）."""
    if requester is None and not is_privd_available(socket_path=socket_path):
        return BootkeyStatus(inserted=False, available=False)
    resp = _dispatch_priv_action(
        {"action": "check_bootkey_status"},
        socket_path=socket_path,
        requester=requester,
        timeout=timeout,
    )
    if not resp.ok:
        return BootkeyStatus(inserted=False, available=False)
    detail = resp.detail if isinstance(resp.detail, dict) else {}
    return BootkeyStatus(
        inserted=bool(detail.get("inserted", False)),
        role=str(detail.get("role") or "").strip(),
        memo=str(detail.get("memo") or "").strip(),
        available=True,
    )


def _operator_fields(current_user: AuthUser | None) -> dict[str, str]:
    if current_user is None:
        return {
            "operator_id": "SYSTEM",
            "operator_name": "未ログイン画面",
            "operator_role": "system",
        }
    return {
        "operator_id": current_user.operator_id,
        "operator_name": current_user.display_name,
        "operator_role": current_user.role,
    }


def execute_usb_eject(
    mount_path: Path | str,
    logger: AuditLogger,
    current_user: AuthUser | None = None,
    *,
    socket_path: Path | None = None,
    requester: Callable[[dict[str, Any]], PrivResponse] | None = None,
) -> PrivResponse:
    """USB の安全な取り外しを実行し、結果を USB_EJECT として監査ログへ記録する."""
    mp = Path(mount_path)
    resp = request_eject_usb(mp, socket_path=socket_path, requester=requester)
    note = f"label={sanitize_audit_note_value(mp.name)}"
    if not resp.ok:
        note += f"; error={sanitize_audit_note_value(resp.message[:160])}"
    logger.log_event(
        action="USB_EJECT",
        status="PASS" if resp.ok else "ERROR",
        note=note,
        **_operator_fields(current_user),
    )
    return resp


def execute_power_action(
    mode: Literal["poweroff", "reboot"],
    logger: AuditLogger,
    current_user: AuthUser | None = None,
    *,
    socket_path: Path | None = None,
    requester: Callable[[dict[str, Any]], PrivResponse] | None = None,
) -> PrivResponse:
    """電源オフ／再起動を実行し、SYSTEM_POWEROFF または SYSTEM_REBOOT を監査ログへ記録する."""
    if mode not in ("poweroff", "reboot"):
        return PrivResponse(ok=False, message="電源操作モードが不正です。")
    action = "SYSTEM_POWEROFF" if mode == "poweroff" else "SYSTEM_REBOOT"
    resp = request_power(mode, socket_path=socket_path, requester=requester)
    note = f"mode={mode}; source={'logged_in' if current_user is not None else 'login_screen'}"
    if not resp.ok:
        note += f"; error={sanitize_audit_note_value(resp.message[:160])}"
    logger.log_event(
        action=action,
        status="INFO" if resp.ok else "ERROR",
        note=note,
        **_operator_fields(current_user),
    )
    return resp


def execute_enter_maintenance(
    *,
    admin_pin: str,
    auth_store: AuthStore,
    logger: AuditLogger,
    current_user: AuthUser,
    socket_path: Path | None = None,
    requester: Callable[[dict[str, Any]], PrivResponse] | None = None,
) -> PrivResponse:
    """管理者 PIN 再認証および DB 実ロール検証のうえ保守モードへ切り替え、監査ログへ記録する."""
    if not has_permission(current_user.role, "manage_maintenance"):
        return PrivResponse(ok=False, message="保守モードへの切替は管理者のみ実行できます。")

    reauth = verify_admin_reauth(
        auth_store,
        logger,
        operator_id=current_user.operator_id,
        admin_pin=admin_pin,
        required_permission="manage_maintenance",
        context="maintenance_mode_enter",
        operator_name=current_user.display_name,
        operator_role=current_user.role,
        permission_error_message="保守モードへの切替は有効な管理者アカウントのみ実行できます。",
        raise_on_permission_error=False,
    )
    if not reauth.ok or reauth.user is None:
        return PrivResponse(ok=False, message=reauth.error)

    resp = request_enter_maintenance(socket_path=socket_path, requester=requester)
    note = "trigger=admin_settings_reauth"
    if not resp.ok:
        note += f"; error={sanitize_audit_note_value(resp.message[:160])}"
    logger.log_event(
        action="MAINTENANCE_MODE_ENTER",
        status="INFO" if resp.ok else "ERROR",
        note=note,
        operator=reauth.user.to_context(),
    )
    return resp
