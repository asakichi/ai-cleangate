"""ローカル端末の外部通信遮断状態を判定するモジュール（外部への通信は一切行わない）.

OS のネットワークインターフェース状態・ルーティング・通信カーネルモジュールのみを
ローカルで読み取り、「外部通信 遮断中（安全）」か「外部通信が有効（要注意）」かを判定する。
"""

from __future__ import annotations

import os
import platform
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path

# Ubuntu 評価機・本番機で遮断対象となる主要通信カーネルモジュール
LINUX_NET_MODULES: frozenset[str] = frozenset(
    {
        "iwlmvm",
        "iwlwifi",
        "btusb",
        "btrtl",
        "btintel",
        "btbcm",
        "bluetooth",
        "r8169",
        "e1000e",
        "igc",
        "igb",
        "tg3",
        "realtek",
        "rtw88_core",
        "rtw89_core",
        "ath10k_core",
        "ath11k",
        "mt7921e",
        "cdc_ether",
        "r8152",
        "rndis_host",
    }
)


@dataclass(frozen=True)
class NetworkStatus:
    """端末の外部通信状態."""

    is_isolated: bool
    summary: str
    reasons: tuple[str, ...] = ()


def _is_non_local_ip(ip_str: str) -> bool:
    """ループバック・リンクローカル以外の IP アドレスかを判定する."""
    ip = ip_str.split("/")[0].strip().lower()
    if not ip:
        return False
    if ip.startswith("127.") or ip.startswith("169.254.") or ip == "0.0.0.0":
        return False
    if ip == "::1" or ip.startswith("fe80:") or ip == "::":
        return False
    return True


def _check_linux_status(
    *,
    sys_class_net: Path = Path("/sys/class/net"),
    proc_modules: Path = Path("/proc/modules"),
    proc_net_route: Path = Path("/proc/net/route"),
) -> NetworkStatus:
    """Linux の /sys・/proc を読み取り、外部パケットを一切送らずに遮断状態を判定する."""
    reasons: list[str] = []

    # 1. ループバック以外のネットワークインターフェース状態
    if sys_class_net.is_dir():
        for iface_dir in sorted(sys_class_net.iterdir()):
            name = iface_dir.name
            if name == "lo":
                continue
            operstate_path = iface_dir / "operstate"
            carrier_path = iface_dir / "carrier"
            operstate = ""
            if operstate_path.is_file():
                try:
                    operstate = operstate_path.read_text(encoding="utf-8", errors="ignore").strip().lower()
                except OSError:
                    operstate = ""
            carrier = ""
            if carrier_path.is_file():
                try:
                    carrier = carrier_path.read_text(encoding="utf-8", errors="ignore").strip()
                except OSError:
                    carrier = ""

            if operstate == "up" or (operstate == "unknown" and carrier == "1"):
                reasons.append(f"ネットワーク接続が有効です ({name})")

    # 2. デフォルトルート（IPv4）の有無
    if proc_net_route.is_file():
        try:
            lines = proc_net_route.read_text(encoding="utf-8", errors="ignore").splitlines()
            for line in lines[1:]:
                cols = line.split()
                if len(cols) >= 4 and cols[0] != "lo":
                    destination = cols[1]
                    flags = int(cols[3], 16)
                    # destination == 00000000 かつ RTF_UP (0x1)
                    if destination == "00000000" and (flags & 0x1):
                        reasons.append(f"外部への通信経路が有効です ({cols[0]})")
                        break
        except (OSError, ValueError):
            pass

    # 3. 主要通信カーネルモジュールのロード有無（未接続でも通信可能な状態を検知）
    if proc_modules.is_file():
        try:
            loaded_net: list[str] = []
            for line in proc_modules.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.split()
                if parts and parts[0] in LINUX_NET_MODULES:
                    loaded_net.append(parts[0])
            if loaded_net:
                sample = ", ".join(sorted(loaded_net)[:3])
                reasons.append(f"通信機能が有効になっています ({sample})")
        except OSError:
            pass

    if reasons:
        return NetworkStatus(
            is_isolated=False,
            summary="外部通信が有効です",
            reasons=tuple(reasons),
        )
    return NetworkStatus(
        is_isolated=True,
        summary="外部通信 遮断中",
        reasons=(),
    )


def _check_windows_status() -> NetworkStatus:
    """Windows 環境（開発機等）でのローカルネットワーク判定（外部通信なし）."""
    reasons: list[str] = []
    try:
        hostname = socket.gethostname()
        infos = socket.getaddrinfo(hostname, None)
        non_local_ips = sorted({info[4][0] for info in infos if _is_non_local_ip(str(info[4][0]))})
        if non_local_ips:
            reasons.append(f"ネットワークアドレスが割り当てられています ({non_local_ips[0]})")
    except OSError:
        pass

    if not reasons:
        # フォールバック：ipconfig 出力のローカル確認（ネットワーク通信は発生しない）
        try:
            proc = subprocess.run(
                ["ipconfig"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            for line in proc.stdout.splitlines():
                if "IPv4" in line and ":" in line:
                    ip_val = line.split(":", 1)[1].strip()
                    if _is_non_local_ip(ip_val):
                        reasons.append(f"ネットワークアドレスが割り当てられています ({ip_val})")
                        break
        except (OSError, subprocess.SubprocessError):
            pass

    if reasons:
        return NetworkStatus(
            is_isolated=False,
            summary="外部通信が有効です",
            reasons=tuple(reasons),
        )
    return NetworkStatus(
        is_isolated=True,
        summary="外部通信 遮断中",
        reasons=(),
    )


def check_network_status() -> NetworkStatus:
    """現在の端末の外部通信遮断状態を返す.

    環境変数 `CLEANGATE_FORCE_NET_STATUS` に `offline` または `online` を指定すると
    テスト・画面確認用に判定結果を上書きできる。
    """
    forced = os.environ.get("CLEANGATE_FORCE_NET_STATUS", "").strip().lower()
    if forced in {"offline", "isolated", "safe"}:
        return NetworkStatus(is_isolated=True, summary="外部通信 遮断中", reasons=())
    if forced in {"online", "connected", "unsafe"}:
        return NetworkStatus(
            is_isolated=False,
            summary="外部通信が有効です",
            reasons=("テスト設定により通信可として表示しています",),
        )

    system = platform.system().lower()
    if system == "linux":
        return _check_linux_status()
    if system == "windows":
        return _check_windows_status()

    # その他 OS（macOS 等）：ローカル IP 割り当ての有無で安全側（不明時は通信可寄り）に判定
    return _check_windows_status()
