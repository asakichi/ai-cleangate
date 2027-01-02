"""ローカル端末の外部通信遮断状態を判定するモジュール（外部への通信は一切行わない）.

OS のネットワークインターフェース状態・ルーティング・通信カーネルモジュールのみを
ローカルで読み取り、「外部通信 遮断中（安全）」か「外部通信が有効（要注意）」かを判定する。
"""

from __future__ import annotations

import ipaddress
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
    """有効な IP アドレスかつループバック・リンクローカル・未指定以外かを厳格判定する."""
    raw = ip_str.split("/")[0].split("%")[0].strip()
    if not raw:
        return False
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if addr.is_loopback or addr.is_link_local or addr.is_unspecified:
        return False
    return True


def _check_linux_status(
    *,
    sys_class_net: Path = Path("/sys/class/net"),
    proc_modules: Path = Path("/proc/modules"),
    proc_net_route: Path = Path("/proc/net/route"),
    proc_net_ipv6_route: Path | None = None,
) -> NetworkStatus:
    """Linux の /sys・/proc を読み取り、外部パケットを一切送らずに遮断状態を判定する（検査不能時は Fail-Closed）."""
    reasons: list[str] = []
    if proc_net_ipv6_route is None:
        if proc_net_route == Path("/proc/net/route"):
            resolved_ipv6_route = Path("/proc/net/ipv6_route")
        else:
            resolved_ipv6_route = proc_net_route.parent / "ipv6_route"
    else:
        resolved_ipv6_route = proc_net_ipv6_route

    # 1. ループバック以外のネットワークインターフェース状態
    if not sys_class_net.is_dir():
        reasons.append("ネットワーク機器の状態を確認できませんでした")
    else:
        try:
            iface_dirs = sorted(sys_class_net.iterdir())
        except OSError:
            reasons.append("ネットワーク機器の状態を確認できませんでした")
            iface_dirs = []
        for iface_dir in iface_dirs:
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
                    reasons.append(f"ネットワーク機器の状態を確認できませんでした ({name})")
                    continue
            carrier = ""
            if carrier_path.is_file():
                try:
                    carrier = carrier_path.read_text(encoding="utf-8", errors="ignore").strip()
                except OSError:
                    carrier = ""

            if operstate == "up" or (operstate == "unknown" and carrier == "1"):
                reasons.append(f"ネットワーク接続が有効です ({name})")

    # 2. デフォルトルート（IPv4）の有無
    if not proc_net_route.is_file():
        reasons.append("外部への通信経路（IPv4）を確認できませんでした")
    else:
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
            reasons.append("外部への通信経路（IPv4）を確認できませんでした")

    # 2b. デフォルトルート（IPv6）の有無（IPv6 無効カーネルではファイル不在を正常とみなす）
    if resolved_ipv6_route.exists():
        try:
            v6_lines = resolved_ipv6_route.read_text(encoding="utf-8", errors="ignore").splitlines()
            for line in v6_lines:
                cols = line.split()
                if len(cols) >= 10 and cols[9] != "lo":
                    destination = cols[0].lower()
                    prefix_len = cols[1].lower()
                    flags = int(cols[8], 16)
                    # 宛先 :: /0 かつ RTF_UP (0x1)
                    if destination == "0" * 32 and prefix_len == "00" and (flags & 0x1):
                        reasons.append(f"外部への通信経路（IPv6）が有効です ({cols[9]})")
                        break
        except (OSError, ValueError):
            reasons.append("外部への通信経路（IPv6）を確認できませんでした")

    # 3. 主要通信カーネルモジュールのロード有無（未接続でも通信可能な状態を検知）
    if not proc_modules.is_file():
        reasons.append("通信機能（カーネルモジュール）の状態を確認できませんでした")
    else:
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
            reasons.append("通信機能（カーネルモジュール）の状態を確認できませんでした")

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
    """Windows 環境（開発機等）でのローカルネットワーク判定（外部通信なし・検査不能時は Fail-Closed）."""
    reasons: list[str] = []
    addrinfo_ok = False
    try:
        hostname = socket.gethostname()
        infos = socket.getaddrinfo(hostname, None)
        addrinfo_ok = True
        non_local_ips = sorted({info[4][0] for info in infos if _is_non_local_ip(str(info[4][0]))})
        if non_local_ips:
            reasons.append(f"ネットワークアドレスが割り当てられています ({non_local_ips[0]})")
    except OSError:
        addrinfo_ok = False

    ipconfig_ok = False
    if not reasons:
        # フォールバック：ipconfig 出力のローカル確認（ネットワーク通信は発生しない）
        try:
            proc = subprocess.run(
                ["ipconfig"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=2,
                check=False,
            )
            if proc.returncode == 0:
                ipconfig_ok = True
                for line in proc.stdout.splitlines():
                    if ("IPv4" in line or "IPv6" in line) and ":" in line:
                        ip_val = line.split(":", 1)[1].strip()
                        # Windows ipconfig の "(優先)" / "%12" 等の装飾を除去して判定
                        ip_token = ip_val.split("(")[0].split("%")[0].strip()
                        if _is_non_local_ip(ip_token):
                            reasons.append(f"ネットワークアドレスが割り当てられています ({ip_token})")
                            break
        except (OSError, subprocess.SubprocessError):
            ipconfig_ok = False

        # 全アダプタを直接検査する ipconfig 自体が実行不能な場合のみ Fail-Closed（オフライン NIC 無効時の過剰検知を回避）
        if not reasons and not ipconfig_ok:
            reasons.append("ネットワーク状態を確認できませんでした")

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


def _check_unsupported_os_status(system_name: str) -> NetworkStatus:
    """Linux / Windows 以外の OS では自動遮断確認ができないため Fail-Closed で判定する."""
    reasons: list[str] = []
    try:
        hostname = socket.gethostname()
        infos = socket.getaddrinfo(hostname, None)
        non_local_ips = sorted({info[4][0] for info in infos if _is_non_local_ip(str(info[4][0]))})
        if non_local_ips:
            reasons.append(f"ネットワークアドレスが割り当てられています ({non_local_ips[0]})")
    except OSError:
        pass
    reasons.append(f"この OS（{system_name or '不明'}）では外部通信遮断状態を自動確認できません")
    return NetworkStatus(
        is_isolated=False,
        summary="外部通信が有効です",
        reasons=tuple(reasons),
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

    # その他 OS（macOS 等）：自動確認不能のため安全側（Fail-Closed）で通信可寄りに判定
    return _check_unsupported_os_status(platform.system())
