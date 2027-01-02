"""cleangate-privd ソケット境界・SO_PEERCRED 認可・send_priv_request エラー正規化テスト."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import queue
import socket
import sys
import threading
import time

import pytest

import src.priv_helper as priv_helper_mod

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PRIVD_PATH = PROJECT_ROOT / "scripts" / "kiosk" / "cleangate-privd.py"


def _load_privd_module():
    spec = importlib.util.spec_from_file_location("cleangate_privd_sock_mod", PRIVD_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class _FakeConn:
    """AF_UNIX ソケット対向を模擬するインメモリ接続オブジェクト."""

    def __init__(self, payload: bytes, *, peer_uid: int = 1000, peer_pid: int = 4242) -> None:
        self._buf = payload
        self._pos = 0
        self.sent = bytearray()
        self.closed = False
        self.timeout: float | None = None
        self.peer_uid = peer_uid
        self.peer_pid = peer_pid

    def settimeout(self, t: float) -> None:
        self.timeout = t

    def recv(self, n: int) -> bytes:
        if self._pos >= len(self._buf):
            return b""
        chunk = self._buf[self._pos : self._pos + n]
        self._pos += len(chunk)
        return chunk

    def sendall(self, data: bytes) -> None:
        self.sent.extend(data)

    def close(self) -> None:
        self.closed = True


def test_privd_server_peercred_auth_and_framing(tmp_path: Path) -> None:
    """PrivdServer._handle_client が SO_PEERCRED UID 検証・フレーム上限・JSON 応答を厳格処理すること."""
    privd = _load_privd_module()
    dispatcher = privd.PrivilegedDispatcher(
        usb_mount_base=tmp_path / "usb",
        clock_helper_path=tmp_path / "missing-clock",
        maintenance_helper_path=tmp_path / "missing-maint",
        mounts_file=tmp_path / "mounts",
        runner=lambda argv, timeout=15.0: privd.CommandResult(returncode=0, stdout="OK\n"),
        deferred_delay_sec=0.0,
    )
    server = privd.PrivdServer(
        socket_path=tmp_path / "control.sock",
        dispatcher=dispatcher,
        allowed_uid=1000,
        peer_cred_fn=lambda conn: (conn.peer_pid, conn.peer_uid, conn.peer_uid),
    )

    # 1. 非許可 UID（例: 2000）の接続は即時拒否されること
    conn_denied = _FakeConn(b'{"action":"check_bootkey_status"}\n', peer_uid=2000)
    server._handle_client(conn_denied)
    resp_denied = json.loads(conn_denied.sent.decode("utf-8"))
    assert resp_denied["ok"] is False
    assert "権限" in resp_denied["message"] or "許可" in resp_denied["message"]
    assert conn_denied.closed is True

    # 2. 許可 UID (1000) からのサイズ上限超過リクエストが拒否されること
    conn_big = _FakeConn(b"a" * (privd.MAX_REQUEST_BYTES + 128) + b"\n", peer_uid=1000)
    server._handle_client(conn_big)
    resp_big = json.loads(conn_big.sent.decode("utf-8"))
    assert resp_big["ok"] is False
    assert conn_big.closed is True

    # 3. 許可 UID (1000) からの正常リクエストが応答され、ソケットが閉じられること
    conn_ok = _FakeConn(b'{"action":"set_time","target_time":"2027-01-02 15:00:00"}\n', peer_uid=1000)
    server._handle_client(conn_ok)
    resp_ok = json.loads(conn_ok.sent.decode("utf-8"))
    assert resp_ok["ok"] is True
    assert conn_ok.closed is True

    # 4. peer_cred_fn が OSError を送出した場合は認証取得失敗として拒否すること
    server_bad_cred = privd.PrivdServer(
        socket_path=tmp_path / "control_badcred.sock",
        dispatcher=dispatcher,
        allowed_uid=1000,
        peer_cred_fn=lambda _conn: (_ for _ in ()).throw(OSError("SO_PEERCRED unavailable")),
    )
    conn_cred_err = _FakeConn(b'{"action":"check_bootkey_status"}\n', peer_uid=1000)
    server_bad_cred._handle_client(conn_cred_err)
    resp_cred_err = json.loads(conn_cred_err.sent.decode("utf-8"))
    assert resp_cred_err["ok"] is False
    assert "認証情報" in resp_cred_err["message"]
    assert conn_cred_err.closed is True

    # 5. クライアント受信タイムアウト時にタイムアウト応答を返してソケットを閉じること
    class _TimeoutConn(_FakeConn):
        def recv(self, n: int) -> bytes:
            raise socket.timeout("timed out")

    conn_to = _TimeoutConn(b"", peer_uid=1000)
    server._handle_client(conn_to)
    resp_to = json.loads(conn_to.sent.decode("utf-8"))
    assert resp_to["ok"] is False
    assert "タイムアウト" in resp_to["message"]
    assert conn_to.closed is True


def test_privd_server_serve_forever_pool_stop_and_deferred_drain(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PrivdServer.serve_forever() の ThreadPoolExecutor 処理・stop()・ソケット削除・join_deferred を検証."""
    privd = _load_privd_module()
    deferred_done = threading.Event()

    class _CountingDispatcher:
        def handle_raw_request(self, raw: bytes, *, peer_uid: int, peer_pid: int):
            req = json.loads(raw.decode("utf-8"))
            if req.get("action") == "power":
                def _deferred():
                    time.sleep(0.05)
                    deferred_done.set()

                return privd.DispatchOutcome({"ok": True, "message": "power scheduled"}, deferred_fn=_deferred)
            return privd.DispatchOutcome({"ok": True, "message": "checked"})

    sock_file = tmp_path / "loop.sock"
    sock_file.write_text("", encoding="utf-8")

    conn_q: queue.Queue[_FakeConn | None] = queue.Queue()
    conn1 = _FakeConn(b'{"action":"check_bootkey_status"}\n', peer_uid=1000)
    conn2 = _FakeConn(b'{"action":"power","mode":"poweroff"}\n', peer_uid=1000)
    conn_q.put(conn1)
    conn_q.put(conn2)

    class _FakeServerSocket:
        def __init__(self) -> None:
            self.closed = False

        def accept(self):
            if self.closed:
                raise OSError("closed")
            try:
                item = conn_q.get(timeout=0.05)
            except queue.Empty:
                raise socket.timeout()
            if item is None:
                raise OSError("stopped")
            return item, ("", 0)

        def close(self) -> None:
            self.closed = True
            conn_q.put(None)

    fake_srv_sock = _FakeServerSocket()
    server = privd.PrivdServer(
        socket_path=sock_file,
        dispatcher=_CountingDispatcher(),
        allowed_uid=1000,
        peer_cred_fn=lambda conn: (conn.peer_pid, conn.peer_uid, conn.peer_uid),
    )
    monkeypatch.setattr(server, "_prepare_socket", lambda: fake_srv_sock)

    t_srv = threading.Thread(target=server.serve_forever)
    t_srv.start()

    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and (not conn1.closed or not conn2.closed):
        time.sleep(0.01)

    server.stop()
    t_srv.join(timeout=3.0)
    assert not t_srv.is_alive()
    assert json.loads(conn1.sent.decode("utf-8"))["ok"] is True
    assert json.loads(conn2.sent.decode("utf-8"))["ok"] is True
    assert deferred_done.is_set()
    assert not sock_file.exists()


def test_send_priv_request_error_handling_and_roundtrip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """send_priv_request の未稼働・接続拒否・不正 JSON 応答・正常送受信を検証."""
    # 1. ソケット未存在時は例外送出せず ok=False を返すこと
    missing_sock = tmp_path / "missing.sock"
    res_missing = priv_helper_mod.send_priv_request({"action": "check_bootkey_status"}, socket_path=missing_sock)
    assert res_missing.ok is False

    # 2. AF_UNIX ソケット通信を模擬し、ConnectionRefusedError / 正常応答 / 不正 JSON を検証
    fake_sock_path = tmp_path / "fake.sock"
    fake_sock_path.write_text("", encoding="utf-8")

    class _RefusedSocket:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            pass

        def settimeout(self, t: float) -> None:
            pass

        def connect(self, addr: str) -> None:
            raise ConnectionRefusedError("Connection refused")

    monkeypatch.setattr(priv_helper_mod.socket, "AF_UNIX", 1, raising=False)
    monkeypatch.setattr(priv_helper_mod.socket, "socket", _RefusedSocket)
    res_refused = priv_helper_mod.send_priv_request({"action": "check_bootkey_status"}, socket_path=fake_sock_path)
    assert res_refused.ok is False

    # 3. 正常 JSON 応答および破損 JSON 応答のハンドリング
    def _make_reply_socket(reply_bytes: bytes):
        class _ReplySocket:
            def __init__(self, *args, **kwargs) -> None:
                self._sent = bytearray()
                self._served = False

            def __enter__(self):
                return self

            def __exit__(self, *args) -> None:
                pass

            def settimeout(self, t: float) -> None:
                pass

            def connect(self, addr: str) -> None:
                pass

            def sendall(self, data: bytes) -> None:
                self._sent.extend(data)

            def shutdown(self, how: int) -> None:
                pass

            def recv(self, n: int) -> bytes:
                if self._served:
                    return b""
                self._served = True
                return reply_bytes

        return _ReplySocket

    monkeypatch.setattr(
        priv_helper_mod.socket,
        "socket",
        _make_reply_socket(b'{"ok":true,"message":"done","detail":{"inserted":false}}\n'),
    )
    res_ok = priv_helper_mod.send_priv_request({"action": "check_bootkey_status"}, socket_path=fake_sock_path)
    assert res_ok.ok is True
    assert res_ok.message == "done"
    assert res_ok.detail == {"inserted": False}

    monkeypatch.setattr(priv_helper_mod.socket, "socket", _make_reply_socket(b"{broken json"))
    res_bad = priv_helper_mod.send_priv_request({"action": "check_bootkey_status"}, socket_path=fake_sock_path)
    assert res_bad.ok is False

    # 4. PermissionError / FileNotFoundError / socket.timeout / 応答サイズ上限境界
    def _make_error_socket(exc_obj: BaseException):
        class _ErrSocket:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args) -> None:
                pass

            def settimeout(self, t: float) -> None:
                pass

            def connect(self, addr: str) -> None:
                raise exc_obj

        return _ErrSocket

    monkeypatch.setattr(priv_helper_mod.socket, "socket", _make_error_socket(PermissionError("denied")))
    res_perm = priv_helper_mod.send_priv_request({"action": "check_bootkey_status"}, socket_path=fake_sock_path)
    assert res_perm.ok is False and "権限" in res_perm.message

    monkeypatch.setattr(priv_helper_mod.socket, "socket", _make_error_socket(FileNotFoundError("gone")))
    res_fnf = priv_helper_mod.send_priv_request({"action": "check_bootkey_status"}, socket_path=fake_sock_path)
    assert res_fnf.ok is False and "起動していません" in res_fnf.message

    monkeypatch.setattr(priv_helper_mod.socket, "socket", _make_error_socket(socket.timeout("timeout")))
    res_to = priv_helper_mod.send_priv_request({"action": "check_bootkey_status"}, socket_path=fake_sock_path)
    assert res_to.ok is False and "タイムアウト" in res_to.message

    # _MAX_RESPONSE_BYTES を超える巨大応答（改行なし）でもメモリ暴走せず安全に parse 失敗すること
    oversized = b'{"ok":true,"message":"' + (b"x" * (priv_helper_mod._MAX_RESPONSE_BYTES + 2048)) + b'"}\n'

    class _ChunkedHugeSocket:
        def __init__(self, *args, **kwargs) -> None:
            self._pos = 0

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            pass

        def settimeout(self, t: float) -> None:
            pass

        def connect(self, addr: str) -> None:
            pass

        def sendall(self, data: bytes) -> None:
            pass

        def recv(self, n: int) -> bytes:
            chunk = oversized[self._pos : self._pos + n]
            self._pos += len(chunk)
            return chunk

    monkeypatch.setattr(priv_helper_mod.socket, "socket", _ChunkedHugeSocket)
    res_huge = priv_helper_mod.send_priv_request({"action": "check_bootkey_status"}, socket_path=fake_sock_path)
    assert res_huge.ok is False
