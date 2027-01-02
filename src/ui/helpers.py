"""AI CleanGate UI 共通ヘルパー（純粋ロジック ＆ 重複 UI コンポーネント統合）."""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import date
import html
import inspect
import io
from pathlib import Path
import tempfile
import time
import unicodedata
import zipfile
from typing import Any

import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger, ClockAnomalyError
from src.auth import AppSettings, AuthUser
from src.bcp_backup import BcpInspectResult
from src.clock_guard import ClockStatus
from src.config import (
    SUPPORTED_EXTENSIONS,
    USB_AUDIT_EXPORT_DIRNAME,
    USB_BACKUP_EXPORT_DIRNAME,
    USB_DICT_EXPORT_DIRNAME,
    USB_ERROR_DIRNAME,
    USB_OUTPUT_DIRNAME,
    find_usb_mounts,
)
from src.dictionary import STANDARD_DICTIONARY_CATEGORY_LABELS
from src.pipeline import ingest_uploaded_file, item_needs_attention, list_pending_reviews
from src.ui.session import set_flash
from src.ui_components import render_bcp_inspect_card

UPLOAD_TYPES = sorted(ext.lstrip(".") for ext in SUPPORTED_EXTENSIONS)
USB_PICKER_MAX_FILES = 1000
USB_ALL_FOLDERS_KEY = "__ALL__"

# 管理・保守モーダル内の入力フィールド幅比率（左右対称 76% 幅・中央配置）
NARROW_FIELD_COLUMNS: tuple[float, float, float] = (1.2, 7.6, 1.2)

# 地元辞書カテゴリの平易な日本語ラベル（DB 内部キーを一般ユーザーへ直接露出しない）
DICT_CATEGORY_LABELS: dict[str, str] = dict(STANDARD_DICTIONARY_CATEGORY_LABELS)

# 監査ログ操作種別の平易な日本語ラベル
AUDIT_ACTION_LABELS: dict[str, str] = {
    "ALL": "すべて表示",
    "ANONYMIZE": "匿名化の実行",
    "APPROVE_EXPORT": "USB へ保存",
    "APPROVE_DOWNLOAD": "PC へダウンロード",
    "QUARANTINE": "問題あり（隔離）",
    "DISCARD": "作業をやり直し（破棄）",
    "DICT_ADD": "辞書へ語句を追加",
    "DICT_DELETE": "辞書から語句を除外",
    "DICT_CATEGORY_ADD": "辞書の種類を追加",
    "DICT_CATEGORY_DISABLE": "辞書の種類を無効化",
    "RECHECK_EXCL_ADD": "誤検出除外リストへ追加",
    "RECHECK_EXCL_DELETE": "誤検出除外リストから解除",
    "DICT_EXPORT": "辞書の USB 書き出し",
    "DICT_IMPORT": "他拠点辞書の取込",
    "DICT_PACK_IMPORT": "更新辞書パックの取込",
    "LOGIN_OK": "ログイン",
    "LOGIN_FAIL": "ログイン失敗",
    "LOGOUT": "ログアウト",
    "AUTO_LOCK": "無操作による自動ロック",
    "USER_ADD": "ユーザーの追加",
    "USER_DISABLE": "ユーザーの削除（無効化）",
    "USER_PIN_RESET": "PIN の再設定",
    "SETTINGS_UPDATE": "設定の変更",
    "AUDIT_VERIFY": "記録の改ざんチェック",
    "AUDIT_EXPORT": "操作記録の USB 出力",
    "RETENTION_PRUNE": "保存期限切れ記録の自動整理",
    "BACKUP_EXPORT": "バックアップの作成",
    "BACKUP_RESTORE": "バックアップからの復元",
    "TIME_CHECK": "時計の点検（ズレなし確認）",
    "TIME_ADJUST": "時計の合わせ（校正）",
    "CLOCK_ANOMALY": "時計の異常を検知",
    "USB_EJECT": "USB の安全な取り外し",
    "SYSTEM_POWEROFF": "端末の電源オフ",
    "SYSTEM_REBOOT": "端末の再起動",
    "MAINTENANCE_MODE_ENTER": "保守モードへ切替",
}

AUDIT_STATUS_LABELS: dict[str, str] = {
    "PASS": "正常",
    "WARN": "注意",
    "INFO": "記録",
    "BLOCKED": "制限中",
    "ERROR": "エラー",
    "FAIL": "異常",
}

AUDIT_COLUMN_LABELS: dict[str, str] = {
    "id": "番号",
    "timestamp": "日時",
    "operator_id": "ユーザーID",
    "operator_name": "担当者",
    "action": "操作内容",
    "status": "結果",
    "filename": "ファイル名",
    "manual_edited": "手動修正",
    "recheck_warnings_count": "要確認数",
    "input_sha256": "元データ識別値",
    "output_sha256": "出力識別値",
    "dictionary_sha256": "辞書識別値",
    "note": "詳細メモ",
}

# AI 検出感度の直感的な 3 段階プリセット（内部は score_threshold：低いほど厳格）
DETECTION_PRESETS: tuple[tuple[str, str, float], ...] = (
    ("strict", "厳しめ（見落としを減らす・誤検出は増えやすい）", 0.30),
    ("standard", "標準（おすすめ）", 0.50),
    ("relaxed", "やや緩め（誤検出を減らす）", 0.70),
)

_USB_INPUT_EXCLUDED_DIRS: frozenset[str] = frozenset(
    {
        USB_OUTPUT_DIRNAME,
        USB_ERROR_DIRNAME,
        USB_AUDIT_EXPORT_DIRNAME,
        USB_DICT_EXPORT_DIRNAME,
        USB_BACKUP_EXPORT_DIRNAME,
        "辞書_更新",
        "UPDATE_DICT",
        "UPDATE",
        "04_CleanData",
        "05_Error_Files",
        "System Volume Information",
        "$RECYCLE.BIN",
    }
)


def normalize_pin_input(raw: str) -> str:
    """全角数字や前後空白で入力された PIN を半角へ自動正規化する."""
    return unicodedata.normalize("NFKC", str(raw or "")).strip()


def normalize_id_input(raw: str) -> str:
    """全角英数字や前後空白で入力されたユーザー ID を半角へ自動正規化する."""
    return unicodedata.normalize("NFKC", str(raw or "")).strip()


def format_dict_category_label(
    category: str,
    custom_categories: Mapping[str, Any] | None = None,
) -> str:
    """地元辞書の内部カテゴリキーを平易な日本語へ変換する（カスタムカテゴリ対応）."""
    if category in DICT_CATEGORY_LABELS:
        return DICT_CATEGORY_LABELS[category]
    if custom_categories and category in custom_categories:
        meta = custom_categories[category]
        label = getattr(meta, "display_label", None)
        if isinstance(label, str) and label.strip():
            return label.strip()
        if isinstance(meta, Mapping):
            raw_lbl = str(meta.get("display_label", "")).strip()
            if raw_lbl:
                return raw_lbl
    return category


def build_dict_category_options(
    existing_categories: Sequence[str] = (),
    *,
    active_custom_categories: Sequence[str] = (),
    inactive_custom_categories: Collection[str] = (),
) -> list[str]:
    """辞書フォーム／一覧用の種類キー一覧を構築する（標準定義順＋有効カスタム＋未知カテゴリ）."""
    inactive_set = {str(c).strip() for c in inactive_custom_categories if str(c).strip()}
    options = list(DICT_CATEGORY_LABELS.keys())
    seen = set(options)
    for cat in active_custom_categories:
        cleaned = str(cat).strip()
        if cleaned and cleaned not in seen and cleaned not in inactive_set:
            options.append(cleaned)
            seen.add(cleaned)
    for cat in existing_categories:
        cleaned = str(cat).strip()
        if cleaned and cleaned not in seen and cleaned not in inactive_set:
            options.append(cleaned)
            seen.add(cleaned)
    return options


def format_audit_action_label(action: str) -> str:
    """監査ログの操作種別コードを平易な日本語へ変換する."""
    return AUDIT_ACTION_LABELS.get(action, action)


def format_audit_status_label(status: str) -> str:
    """監査ログの結果コードを平易な日本語へ変換する."""
    cleaned = str(status or "").strip()
    return AUDIT_STATUS_LABELS.get(cleaned, cleaned)


def threshold_to_preset_key(threshold: float) -> str:
    """現在の score_threshold に最も近い 3 段階プリセットキーを返す."""
    val = float(threshold)
    best_key = "standard"
    best_diff = 999.0
    for key, _, target in DETECTION_PRESETS:
        diff = abs(val - target)
        if diff < best_diff:
            best_diff = diff
            best_key = key
    return best_key


def preset_key_to_threshold(preset_key: str) -> float:
    """3 段階プリセットキーを内部の score_threshold へ変換する."""
    for key, _, target in DETECTION_PRESETS:
        if key == preset_key:
            return target
    return 0.50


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
                if entry.name in _USB_INPUT_EXCLUDED_DIRS:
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

    # (root_index, rel_posix, is_direct_only) -> list[Path]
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
            # 単一 USB でサブフォルダが存在しない場合は「すべてのフォルダ」と完全重複するため省略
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


def container_align_kwargs(
    *,
    horizontal: bool = False,
    horizontal_alignment: str = "left",
    vertical_alignment: str = "top",
) -> dict[str, Any]:
    """Streamlit バージョン差を吸収しつつ st.container の整列引数を組み立てる."""
    params = inspect.signature(st.container).parameters
    kwargs: dict[str, Any] = {}
    if horizontal and "horizontal" in params:
        kwargs["horizontal"] = True
    if "horizontal_alignment" in params:
        kwargs["horizontal_alignment"] = horizontal_alignment
    if "vertical_alignment" in params:
        kwargs["vertical_alignment"] = vertical_alignment
    return kwargs


def dataframe_stretch_kwargs() -> dict[str, Any]:
    """Streamlit バージョン差を吸収しつつ st.dataframe の全幅表示引数を組み立てる."""
    params = inspect.signature(st.dataframe).parameters
    width_param = params.get("width")
    if width_param is not None and width_param.default == "stretch":
        return {"width": "stretch"}
    return {"use_container_width": True}


def render_hidden_html_script(html_doc: str, *, title: str = "補助スクリプト") -> None:
    """非表示の連動スクリプト HTML を Streamlit バージョン差を吸収して埋め込む."""
    iframe_fn = getattr(st, "iframe", None)
    if callable(iframe_fn):
        params = inspect.signature(iframe_fn).parameters
        kwargs: dict[str, Any] = {"height": 1}
        if "width" in params:
            kwargs["width"] = 1
        if "tab_index" in params:
            kwargs["tab_index"] = -1
        if "alt" in params:
            kwargs["alt"] = title
        iframe_fn(html_doc, **kwargs)
        return
    import streamlit.components.v1 as components

    components.html(html_doc, height=0, scrolling=False)


def operator_kwargs(user: AuthUser) -> dict[str, str]:
    """AuthUser を各サービス呼び出し用の operator_* キーワード引数辞書へ変換する."""
    return user.to_context().as_kwargs()


def item_status(item: dict[str, Any]) -> str:
    """処理待ちアイテムの表示ステータス（warn / done / auto）を判定する."""
    if item_needs_attention(item):
        return "warn"
    if item.get("reviewed"):
        return "done"
    return "auto"


def sort_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """投入時の要確認有無とファイル名昇順で整列する（確認未／済の切替で並び順を変えない）."""

    def _sort_key(it: dict[str, Any]) -> tuple[int, str, str]:
        if "initial_warn" in it:
            is_warn_group = bool(it.get("initial_warn"))
        else:
            is_warn_group = bool(it.get("recheck_warnings"))
        return (0 if is_warn_group else 1, str(it.get("filename", "")), str(it.get("item_id", "")))

    return sorted(items, key=_sort_key)


def summarize_pending_counts(items: Sequence[dict[str, Any]]) -> tuple[int, int, int, int]:
    """処理待ち一覧の件数 (全件, 要確認, 自動チェック済, 確認済) を独立軸で集計する.

    人間が目視確認（reviewed=True）しても自動チェック済の件数は減算しない。
    """
    total = len(items)
    warn_count = sum(1 for it in items if item_needs_attention(it))
    auto_count = total - warn_count
    done_count = sum(1 for it in items if bool(it.get("reviewed", False)))
    return total, warn_count, auto_count, done_count


def filter_pending_items(
    ordered: Sequence[dict[str, Any]],
    filter_mode: str,
) -> list[dict[str, Any]]:
    """2ペイン左一覧の絞り込み条件（all / unreviewed / warn）でアイテムを抽出する."""
    if filter_mode == "warn":
        return [it for it in ordered if item_needs_attention(it)]
    if filter_mode == "unreviewed":
        return [it for it in ordered if not bool(it.get("reviewed", False))]
    return list(ordered)


def resolve_selected_pending_id(
    items: Sequence[dict[str, Any]],
    current_id: str | None,
) -> str | None:
    """現在選択中の item_id が有効なら維持し、未選択・消滅時は優先順で初期選択 ID を返す."""
    if not items:
        return None
    valid_ids = {str(it["item_id"]) for it in items}
    if current_id and str(current_id) in valid_ids:
        return str(current_id)
    for it in items:
        if item_needs_attention(it):
            return str(it["item_id"])
    for it in items:
        if not bool(it.get("reviewed", False)):
            return str(it["item_id"])
    return str(items[0]["item_id"])


def find_next_item_id(
    ordered: Sequence[dict[str, Any]],
    current_id: str,
    *,
    mode: str,
) -> str | None:
    """整列済み一覧から現在アイテムに対する次の遷移先 item_id を返す.

    mode:
      - "unreviewed": 他の未確認ファイル（現在位置より後ろを優先し末尾後は先頭へ折り返し）
      - "warn": 他の要確認ファイル（現在位置より後ろを優先し末尾後は先頭へ折り返し）
      - "next": 一覧上の直後のファイル（折り返しなし）
      - "prev": 一覧上の直前のファイル（折り返しなし）
      - "after_remove": 現在ファイルを隔離・削除した後の遷移先（他未確認優先 → 次行 → 前行）
    """
    if not ordered:
        return None
    ids = [str(it["item_id"]) for it in ordered]
    try:
        cur_idx = ids.index(str(current_id))
    except ValueError:
        return resolve_selected_pending_id(ordered, None)

    if mode == "prev":
        return ids[cur_idx - 1] if cur_idx > 0 else None
    if mode == "next":
        return ids[cur_idx + 1] if cur_idx + 1 < len(ids) else None

    wrapped_indices = list(range(cur_idx + 1, len(ordered))) + list(range(0, cur_idx))
    if mode == "unreviewed":
        for idx in wrapped_indices:
            if not bool(ordered[idx].get("reviewed", False)):
                return ids[idx]
        return None
    if mode == "warn":
        for idx in wrapped_indices:
            if item_needs_attention(ordered[idx]):
                return ids[idx]
        return None
    if mode == "after_remove":
        for idx in wrapped_indices:
            if not bool(ordered[idx].get("reviewed", False)):
                return ids[idx]
        if cur_idx + 1 < len(ids):
            return ids[cur_idx + 1]
        if cur_idx > 0:
            return ids[cur_idx - 1]
        return None
    raise ValueError(f"Unsupported navigation mode: {mode}")


def format_pane_list_item_label(index_1based: int, item: dict[str, Any]) -> str:
    """2ペイン左一覧の各行表示ラベル（状態アイコン＋連番＋ファイル名）を生成する."""
    status = item_status(item)
    if status == "warn":
        icon = "⚠️"
    elif status == "done":
        icon = "✓"
    else:
        icon = "○"
    return f"{icon} {index_1based}. {item.get('filename', '')}"


def build_download_payload(files: list[tuple[str, bytes]]) -> tuple[str, bytes, str]:
    """ダウンロード用の単体テキストまたは ZIP バイト列を構築する."""
    if len(files) == 1:
        name, payload = files[0]
        return name, payload, "text/plain; charset=utf-8"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, payload in files:
            zf.writestr(name, payload)
    return "安全化済みファイル.zip", buf.getvalue(), "application/zip"


def resolve_safe_clock_input_date(now_date: date, clock_status: ClockStatus) -> date:
    """CMOS 電池切れ（1970年）や 2099 年超でも st.date_input が有効レンジ内に収まる既定日付を返す."""
    min_d = date(2020, 1, 1)
    max_d = date(2099, 12, 31)
    if min_d <= now_date <= max_d:
        return now_date
    if clock_status.trusted_latest is not None:
        ref_d = clock_status.trusted_latest.date()
        if min_d <= ref_d <= max_d:
            return ref_d
    if clock_status.release_floor is not None:
        fl_d = clock_status.release_floor.built_at.date()
        if min_d <= fl_d <= max_d:
            return fl_d
    return date(2026, 1, 1)


def sanitize_uploaded_filename(raw_name: str, fallback: str) -> str:
    """アップロードファイル名からディレクトリ要素を取り除いた安全なファイル名を返す."""
    cleaned = Path(str(raw_name or "").replace("\\", "/")).name.strip()
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    return cleaned


@contextmanager
def stage_uploaded_payloads(
    entries: Sequence[tuple[str, bytes]],
    *,
    prefix: str = "cleangate_up_",
) -> Iterator[list[Path]]:
    """アップロードされた (ファイル名, バイト列) 群を一時ディレクトリへ安全に書き出して提供する."""
    with tempfile.TemporaryDirectory(prefix=prefix) as tmp_str:
        tmp_dir = Path(tmp_str)
        paths: list[Path] = []
        for idx, (raw_name, payload) in enumerate(entries):
            safe_name = sanitize_uploaded_filename(raw_name, f"upload_{idx}.bin")
            target = tmp_dir / safe_name
            target.write_bytes(payload)
            paths.append(target)
        yield paths


def render_chips(names: list[str], *, icon: str = "📄", css_class: str = "cg-file-chip") -> None:
    if not names:
        return
    chips = "".join(
        f'<span class="{css_class}">{icon} {html.escape(name)}</span>'
        for name in names
    )
    st.markdown(f'<div class="cg-chip-wrap">{chips}</div>', unsafe_allow_html=True)


def find_pending_item(item_id: str) -> dict[str, Any] | None:
    for it in list_pending_reviews():
        if it["item_id"] == item_id:
            return it
    return None


def select_target_usb(
    subdir_dirname: str,
    *,
    key: str,
    select_label: str = "出力先 USB",
    empty_caption: str = "",
    show_single_caption: bool = True,
    usb_mounts: Sequence[Path] | None = None,
) -> Path | None:
    """書き込み可能な USB 出力先を単一／複数で共通選択し、対象パスを返す."""
    mounts = list(find_usb_mounts()) if usb_mounts is None else list(usb_mounts)
    if len(mounts) == 1:
        target = mounts[0]
        if show_single_caption:
            st.caption(f"出力先：{target.name or str(target)} / {subdir_dirname}")
        return target
    if len(mounts) > 1:
        return st.selectbox(
            select_label,
            options=mounts,
            format_func=lambda p: p.name or str(p),
            key=key,
        )
    if empty_caption:
        st.caption(empty_caption)
    return None


def render_bcp_inspect_preview(
    insp: BcpInspectResult | None,
    picked_path: Path,
    *,
    compact_policy_notice: bool = False,
) -> list[tuple[str, str]]:
    """BCP 事前検証結果のプレビューカード（またはエラー）を描画し、有効管理者一覧を返す."""
    if insp is None or insp.archive_path != picked_path:
        return []
    if not insp.ok or insp.counts is None:
        st.error(insp.message)
        return []

    policy_notice = ""
    if insp.plan_policy_differs and insp.backup_plan_policy and insp.local_plan_policy:
        b_plan = insp.backup_plan_policy.get("plan", "")
        l_plan = insp.local_plan_policy.plan
        if compact_policy_notice:
            policy_notice = (
                f"バックアップ元（{b_plan}）とこの端末（{l_plan}）の保持ポリシーが異なります"
                "（この端末の設定を維持します）。"
            )
        else:
            policy_notice = (
                f"バックアップ元の保持ポリシー（{b_plan}）とこの端末の固定設定（{l_plan}）が異なります。"
                "復元時はこの端末の固定設定が維持されます。"
            )
    st.markdown(
        render_bcp_inspect_card(
            archive_name=insp.archive_path.name,
            created_at=insp.created_at,
            created_by=f"{insp.created_by_name} ({insp.created_by_id})",
            audit_rows=insp.counts.get("audit_logs", 0),
            dict_terms=insp.counts.get("dictionary_terms", 0),
            users_count=insp.counts.get("users", 0),
            archive_sha256=insp.archive_sha256,
            plan_policy_notice=policy_notice,
        ),
        unsafe_allow_html=True,
    )
    return list(insp.active_admins)


def process_uploaded_files(
    uploaded_files: list[Any],
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
) -> None:
    """ドロップ／選択されたファイルを即座に匿名化・自動チェックする."""
    if not uploaded_files:
        return

    threshold = float(app_settings.score_threshold)
    total = len(uploaded_files)
    progress = st.progress(0.0, text=f"匿名化しています…（0 / {total}件）")
    errors: list[str] = []

    for idx, uf in enumerate(uploaded_files):
        try:
            outcome = ingest_uploaded_file(
                uf.name,
                uf.getvalue(),
                anonymizer,
                logger,
                score_threshold=threshold,
                **operator_kwargs(current_user),
            )
        except ClockAnomalyError as exc:
            progress.empty()
            set_flash("workspace", "error", str(exc))
            st.rerun()
            return
        if not outcome.success:
            errors.append(f"{outcome.filename}（読み取り失敗：隔離済み）")
        if st.session_state.get("last_activity_ts") is not None:
            st.session_state["last_activity_ts"] = time.time()
        progress.progress((idx + 1) / total, text=f"匿名化しています…（{idx + 1} / {total}件）")

    progress.empty()
    if errors:
        st.session_state["ingest_errors"] = errors
    st.session_state["uploader_nonce"] += 1
    st.session_state["show_add_uploader"] = False
    if st.session_state.get("last_activity_ts") is not None:
        st.session_state["last_activity_ts"] = time.time()
    st.session_state.pop("completed_info", None)
    st.session_state.pop("pending_download", None)
    st.session_state.pop("confirm_discard_all", None)
    st.rerun()


def process_usb_selected_files(
    selected_paths: Sequence[Path],
    anonymizer: JapaneseAnonymizer,
    logger: AuditLogger,
    current_user: AuthUser,
    app_settings: AppSettings,
) -> None:
    """USB 一覧から選ばれたファイルを読み込んで即座に匿名化・自動チェックする."""
    paths_list = [Path(p) for p in selected_paths]
    if not paths_list:
        return

    threshold = float(app_settings.score_threshold)
    total = len(paths_list)
    progress = st.progress(0.0, text=f"USB から取り込んで匿名化しています…（0 / {total}件）")
    errors: list[str] = []

    for idx, fpath in enumerate(paths_list):
        try:
            payload = fpath.read_bytes()
        except OSError:
            errors.append(f"{fpath.name}（USB からの読み取りに失敗しました）")
            if st.session_state.get("last_activity_ts") is not None:
                st.session_state["last_activity_ts"] = time.time()
            progress.progress((idx + 1) / total, text=f"USB から取り込んで匿名化しています…（{idx + 1} / {total}件）")
            continue
        try:
            outcome = ingest_uploaded_file(
                fpath.name,
                payload,
                anonymizer,
                logger,
                score_threshold=threshold,
                **operator_kwargs(current_user),
            )
        except ClockAnomalyError as exc:
            progress.empty()
            set_flash("workspace", "error", str(exc))
            st.rerun()
            return
        if not outcome.success:
            errors.append(f"{outcome.filename}（読み取り失敗：隔離済み）")
        if st.session_state.get("last_activity_ts") is not None:
            st.session_state["last_activity_ts"] = time.time()
        progress.progress((idx + 1) / total, text=f"USB から取り込んで匿名化しています…（{idx + 1} / {total}件）")

    progress.empty()
    if errors:
        st.session_state["ingest_errors"] = errors
    st.session_state["uploader_nonce"] += 1
    st.session_state["show_add_uploader"] = False
    for prefix in ("init", "addmore"):
        st.session_state.pop(f"{prefix}_usb_selected_paths", None)
        st.session_state.pop(f"{prefix}_usb_editor_nonce", None)
    if st.session_state.get("last_activity_ts") is not None:
        st.session_state["last_activity_ts"] = time.time()
    st.session_state.pop("completed_info", None)
    st.session_state.pop("pending_download", None)
    st.session_state.pop("confirm_discard_all", None)
    st.rerun()
