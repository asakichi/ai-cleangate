#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI CleanGate バージョン＆ビルド番号カウントアップスクリプト.

仕様:
  - APP_VERSION: "X.YY" 形式（例: 1.01 -> 1.02 -> ... -> 1.99 -> 2.00）
  - APP_BUILD_NUMBER: "YYYYMMDDNN" 形式（年月日8桁 + 当日連番2桁 01〜99）
    * 同日の再更新時は末尾2桁を +1（例: 2026122701 -> 2026122702）
    * 日付が変わった場合は当日 + "01" にリセット（例: 2026122801）
  - BUILD_TIMESTAMP: "YYYY-MM-DD HH:MM JST" も同時更新

使い方:
  python scripts/bump_version.py
  python scripts/bump_version.py --dry-run
  python scripts/bump_version.py --date 20261228
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re

JST = timezone(timedelta(hours=9))
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "src" / "config.py"

_VERSION_LINE_RE = re.compile(r'^(APP_VERSION\s*=\s*")([0-9]+\.[0-9]{2})(")$', re.MULTILINE)
_BUILD_NO_LINE_RE = re.compile(r'^(APP_BUILD_NUMBER\s*=\s*")([0-9]{10})(")$', re.MULTILINE)
_BUILD_TS_LINE_RE = re.compile(r'^(BUILD_TIMESTAMP\s*=\s*")([^"]+)(")$', re.MULTILINE)


def bump_version_str(current_version: str) -> str:
    """'X.YY' 形式のバージョン末尾を +1 カウントアップする（.99 の次は (X+1).00）."""
    m = re.fullmatch(r"([0-9]+)\.([0-9]{2})", current_version.strip())
    if not m:
        raise ValueError(f"Unsupported APP_VERSION format: {current_version!r} (expected 'X.YY')")
    major = int(m.group(1))
    minor = int(m.group(2)) + 1
    if minor >= 100:
        major += 1
        minor = 0
    return f"{major}.{minor:02d}"


def bump_build_number(current_build: str, date_yyyymmdd: str) -> str:
    """'YYYYMMDDNN' 形式のビルド番号を更新する（同日は +1、別日は 01 にリセット）."""
    if not re.fullmatch(r"[0-9]{8}", date_yyyymmdd):
        raise ValueError(f"Invalid date format: {date_yyyymmdd!r} (expected YYYYMMDD)")
    cur = current_build.strip()
    if re.fullmatch(r"[0-9]{10}", cur) and cur[:8] == date_yyyymmdd:
        seq = int(cur[8:]) + 1
        if seq > 99:
            raise ValueError(f"Daily build sequence exceeded 99 for {date_yyyymmdd}")
        return f"{date_yyyymmdd}{seq:02d}"
    return f"{date_yyyymmdd}01"


def bump_config_file(
    config_path: Path = DEFAULT_CONFIG_PATH,
    *,
    date_yyyymmdd: str | None = None,
    now_jst: datetime | None = None,
    dry_run: bool = False,
) -> tuple[str, str, str, str]:
    """src/config.py の APP_VERSION / APP_BUILD_NUMBER / BUILD_TIMESTAMP を更新する.

    Returns:
        (old_version, new_version, old_build, new_build)
    """
    now = now_jst or datetime.now(JST)
    target_date = date_yyyymmdd or now.strftime("%Y%m%d")
    raw_bytes = config_path.read_bytes()
    newline = "\r\n" if b"\r\n" in raw_bytes else "\n"
    text = raw_bytes.decode("utf-8").replace("\r\n", "\n")

    m_ver = _VERSION_LINE_RE.search(text)
    m_bld = _BUILD_NO_LINE_RE.search(text)
    if not m_ver:
        raise ValueError(f"APP_VERSION not found in {config_path}")
    if not m_bld:
        raise ValueError(f"APP_BUILD_NUMBER not found in {config_path}")

    old_ver = m_ver.group(2)
    old_bld = m_bld.group(2)
    new_ver = bump_version_str(old_ver)
    new_bld = bump_build_number(old_bld, target_date)
    new_ts = now.strftime("%Y-%m-%d %H:%M JST")

    updated = _VERSION_LINE_RE.sub(rf"\g<1>{new_ver}\g<3>", text, count=1)
    updated = _BUILD_NO_LINE_RE.sub(rf"\g<1>{new_bld}\g<3>", updated, count=1)
    if _BUILD_TS_LINE_RE.search(updated):
        updated = _BUILD_TS_LINE_RE.sub(rf"\g<1>{new_ts}\g<3>", updated, count=1)

    if not dry_run:
        config_path.write_bytes(updated.replace("\n", newline).encode("utf-8"))

    return old_ver, new_ver, old_bld, new_bld


def main() -> None:
    parser = argparse.ArgumentParser(description="Bump AI CleanGate APP_VERSION and APP_BUILD_NUMBER")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="Path to src/config.py")
    parser.add_argument("--date", type=str, default=None, help="Override build date (YYYYMMDD)")
    parser.add_argument("--dry-run", action="store_true", help="Preview next version/build without writing")
    args = parser.parse_args()

    old_ver, new_ver, old_bld, new_bld = bump_config_file(
        args.config,
        date_yyyymmdd=args.date,
        dry_run=args.dry_run,
    )
    prefix = "[DRY-RUN] " if args.dry_run else ""
    print(f"{prefix}Version : {old_ver} -> {new_ver}")
    print(f"{prefix}Build No: {old_bld} -> {new_bld}")
    print(f"{prefix}Display : Version {new_ver} (Build {new_bld})")


if __name__ == "__main__":
    main()
