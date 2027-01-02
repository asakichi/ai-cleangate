"""USB 内元ファイルの事前インデックス化と SHA-256 完全一致安全削除モジュール."""

from __future__ import annotations

from pathlib import Path

from src.common import compute_file_sha256 as compute_sha256
from src.config import USB_EXCLUDED_SCAN_DIRS

USB_SOURCE_DELETE_EXCLUDED_DIRS: frozenset[str] = USB_EXCLUDED_SCAN_DIRS


def index_usb_candidate_paths(
    usb_mount: Path,
    target_names: set[str],
) -> dict[str, list[Path]]:
    """USB 内を 1 回だけ走査し、除外フォルダ外の同名候補ファイル一覧をインデックス化する."""
    indexed: dict[str, list[Path]] = {}
    if not target_names or not usb_mount.is_dir():
        return indexed

    def _walk(directory: Path) -> None:
        try:
            entries = list(directory.iterdir())
        except OSError:
            return
        for entry in entries:
            if entry.name.startswith("."):
                continue
            if entry.is_dir():
                if entry.name in USB_SOURCE_DELETE_EXCLUDED_DIRS:
                    continue
                _walk(entry)
            elif entry.is_file() and entry.name in target_names:
                indexed.setdefault(entry.name, []).append(entry)

    _walk(usb_mount)
    return indexed


def find_matching_from_index(
    indexed_paths: dict[str, list[Path]],
    filename: str,
    expected_hashes: set[str],
) -> list[Path]:
    """事前インデックス済みの候補パスから SHA-256 完全一致ファイル一覧を非破壊で特定する."""
    candidates = indexed_paths.get(filename)
    if not candidates or not expected_hashes:
        return []
    matched: list[Path] = []
    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            if compute_sha256(candidate) in expected_hashes:
                matched.append(candidate)
        except OSError:
            continue
    return matched


def delete_paths_from_index(
    indexed_paths: dict[str, list[Path]],
    filename: str,
    targets: list[Path],
) -> int:
    """特定済みの一致パス群を実削除し、インデックスから除外する."""
    if not targets:
        return 0
    target_set = set(targets)
    deleted = 0
    failed: set[Path] = set()
    for target in targets:
        try:
            if target.is_file():
                target.unlink(missing_ok=True)
                deleted += 1
        except OSError:
            failed.add(target)
    if filename in indexed_paths:
        indexed_paths[filename] = [
            p for p in indexed_paths[filename] if (p not in target_set) or (p in failed)
        ]
    return deleted


def delete_matching_from_index(
    indexed_paths: dict[str, list[Path]],
    filename: str,
    expected_hashes: set[str],
) -> int:
    """事前インデックス済みの候補パスから SHA-256 完全一致ファイルのみを安全削除する."""
    matched = find_matching_from_index(indexed_paths, filename, expected_hashes)
    return delete_paths_from_index(indexed_paths, filename, matched)


def delete_matching_usb_sources(
    usb_mount: Path,
    targets: list[tuple[str, str]],
) -> int:
    """USB 内から (ファイル名, SHA-256) が完全一致する元ファイルのみを安全に削除する."""
    if not targets or not usb_mount.is_dir():
        return 0

    target_map: dict[str, set[str]] = {}
    for fname, sha in targets:
        if fname and sha:
            target_map.setdefault(fname, set()).add(sha)
    if not target_map:
        return 0

    indexed = index_usb_candidate_paths(usb_mount, set(target_map.keys()))
    deleted = 0
    for fname, hashes in target_map.items():
        deleted += delete_matching_from_index(indexed, fname, hashes)
    return deleted
