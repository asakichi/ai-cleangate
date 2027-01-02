"""USB 入力ファイル探索・フォルダ階層絞り込み・番号範囲一括選択ヘルパー（純粋ロジック）."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from src.config import (
    SUPPORTED_EXTENSIONS,
    USB_EXCLUDED_SCAN_DIRS,
    find_usb_mounts,
)

USB_PICKER_MAX_FILES = 1000
USB_ALL_FOLDERS_KEY = "__ALL__"
USB_INPUT_EXCLUDED_DIRS: frozenset[str] = USB_EXCLUDED_SCAN_DIRS


def discover_usb_input_files_with_limit(
    *,
    usb_mounts: Sequence[Path] | None = None,
    max_files: int = USB_PICKER_MAX_FILES,
) -> tuple[list[tuple[Path, Path]], bool]:
    """接続中 USB 内の対応ファイル一覧と上限超過フラグを安全に返す.

    出力先・隔離・監査・バックアップ等の管理フォルダおよび隠し要素・シンボリックリンクは除外する。
    """
    mounts = list(find_usb_mounts(require_writable=False)) if usb_mounts is None else list(usb_mounts)
    limit = max(1, int(max_files))
    results: list[tuple[Path, Path]] = []
    truncated = False

    def _walk(usb_root: Path, directory: Path, depth: int) -> None:
        nonlocal truncated
        if truncated or depth > 5:
            return
        try:
            entries = sorted(directory.iterdir(), key=lambda p: (not p.is_file(), p.name.lower()))
        except OSError:
            return
        for entry in entries:
            if truncated:
                return
            if entry.name.startswith(".") or entry.is_symlink():
                continue
            if entry.is_dir():
                if entry.name in USB_INPUT_EXCLUDED_DIRS:
                    continue
                _walk(usb_root, entry, depth + 1)
            elif entry.is_file() and entry.suffix.lower() in SUPPORTED_EXTENSIONS:
                if len(results) >= limit:
                    truncated = True
                    return
                results.append((usb_root, entry))

    for mount in mounts:
        if mount.is_dir():
            _walk(mount, mount, 0)
            if truncated:
                break
    return results, truncated


def discover_usb_input_files(
    *,
    usb_mounts: Sequence[Path] | None = None,
    max_files: int = USB_PICKER_MAX_FILES,
) -> list[tuple[Path, Path]]:
    """接続中 USB 内の対応ファイル一覧を (USBルート, ファイルパス) の組で安全に返す."""
    files, _ = discover_usb_input_files_with_limit(usb_mounts=usb_mounts, max_files=max_files)
    return files


def build_usb_folder_options(
    usb_files: Sequence[tuple[Path, Path]],
) -> list[tuple[str, str, list[Path]]]:
    """USB 内のフォルダ階層（サブフォルダ再帰含む）ごとの一括選択候補を返す.

    戻り値は (folder_key, 表示ラベル, 対象ファイルパス一覧) のリスト。
    """
    all_paths = [fpath for _, fpath in usb_files]
    options: list[tuple[str, str, list[Path]]] = [
        (USB_ALL_FOLDERS_KEY, f"📁 すべてのフォルダ（{len(all_paths)}件）", all_paths)
    ]
    if not usb_files:
        return options

    unique_roots: list[Path] = []
    seen_roots: set[Path] = set()
    for root, _ in usb_files:
        if root not in seen_roots:
            seen_roots.add(root)
            unique_roots.append(root)
    multi_root = len(unique_roots) > 1

    folder_map: dict[tuple[Path, str, bool], list[Path]] = {}
    root_has_subdirs: set[Path] = set()

    for root, fpath in usb_files:
        try:
            rel_parent = fpath.parent.relative_to(root)
            parts = rel_parent.parts
        except ValueError:
            parts = ()

        if multi_root:
            folder_map.setdefault((root, "", False), []).append(fpath)

        if not parts:
            folder_map.setdefault((root, "", True), []).append(fpath)
        else:
            root_has_subdirs.add(root)
            for depth in range(1, len(parts) + 1):
                rel_key = "/".join(parts[:depth])
                folder_map.setdefault((root, rel_key, False), []).append(fpath)

    ordered_keys = sorted(
        folder_map.keys(),
        key=lambda item: (item[0].name.lower(), item[2], item[1].lower()),
    )
    for root, rel_key, is_direct_only in ordered_keys:
        paths = folder_map[(root, rel_key, is_direct_only)]
        if is_direct_only:
            if not multi_root and root not in root_has_subdirs:
                continue
            label_prefix = f"{root.name} / " if multi_root else ""
            key = f"direct::{root}"
            label = f"📁 {label_prefix}(直下のみ)（{len(paths)}件）"
        elif rel_key == "":
            key = f"root::{root}"
            label = f"📁 {root.name}（配下すべて：{len(paths)}件）"
        else:
            label_prefix = f"{root.name} / " if multi_root else ""
            key = f"dir::{root}::{rel_key}"
            label = f"📁 {label_prefix}{rel_key}（{len(paths)}件）"
        options.append((key, label, paths))

    return options


def filter_usb_files_by_folder(
    usb_files: Sequence[tuple[Path, Path]],
    folder_options: Sequence[tuple[str, str, list[Path]]],
    chosen_folder_key: str,
) -> list[tuple[Path, Path]]:
    """選択中のフォルダキーに一致する (USBルート, ファイルパス) のみに絞り込む."""
    if chosen_folder_key == USB_ALL_FOLDERS_KEY:
        return list(usb_files)
    allowed_strs: set[str] | None = None
    for key, _, paths in folder_options:
        if key == chosen_folder_key:
            allowed_strs = {str(p) for p in paths}
            break
    if allowed_strs is None:
        return list(usb_files)
    return [(root, fpath) for root, fpath in usb_files if str(fpath) in allowed_strs]


def apply_usb_range_selection(
    ordered_paths: Sequence[Path],
    current_selected: set[str],
    start_no: int,
    end_no: int,
    *,
    select: bool = True,
) -> set[str]:
    """1 始まりの番号範囲（両端含む）で USB ファイル選択状態を一括追加または解除する."""
    updated = set(current_selected)
    total = len(ordered_paths)
    if total == 0:
        return updated

    lo = max(1, min(int(start_no), int(end_no)))
    hi = min(total, max(int(start_no), int(end_no)))
    if lo > total or hi < 1:
        return updated

    for idx in range(lo - 1, hi):
        key = str(ordered_paths[idx])
        if select:
            updated.add(key)
        else:
            updated.discard(key)
    return updated


def build_usb_picker_rows(
    usb_files: Sequence[tuple[Path, Path]],
    selected_keys: set[str],
) -> list[dict[str, Any]]:
    """USB 一覧テーブル（st.data_editor）向けの行データ一覧を構築する."""
    multi_root = len({root for root, _ in usb_files}) > 1
    rows: list[dict[str, Any]] = []
    for idx, (root, fpath) in enumerate(usb_files, start=1):
        try:
            rel_parent = fpath.parent.relative_to(root).as_posix()
        except ValueError:
            rel_parent = "."
        if rel_parent in ("", "."):
            folder_disp = f"{root.name} / (直下)" if multi_root else "(直下)"
        else:
            folder_disp = f"{root.name} / {rel_parent}" if multi_root else rel_parent
        rows.append(
            {
                "選択": str(fpath) in selected_keys,
                "No.": idx,
                "フォルダ": folder_disp,
                "ファイル名": fpath.name,
            }
        )
    return rows
