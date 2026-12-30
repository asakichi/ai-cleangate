"""AI CleanGate UI 共通ヘルパー（純粋ロジック ＆ 重複 UI コンポーネント統合）."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import date
import html
import inspect
import io
from pathlib import Path
import tempfile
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
from src.pipeline import ingest_uploaded_file, item_needs_attention, list_pending_reviews
from src.ui_components import render_bcp_inspect_card

UPLOAD_TYPES = sorted(ext.lstrip(".") for ext in SUPPORTED_EXTENSIONS)

# 設定モーダル内の入力フィールド幅比率（ログイン画面 48% 幅と統一・中央配置）
NARROW_FIELD_COLUMNS: tuple[float, float, float] = (2.6, 4.8, 2.6)

# 地元辞書カテゴリの平易な日本語ラベル（DB 内部キーを一般ユーザーへ直接露出しない）
DICT_CATEGORY_LABELS: dict[str, str] = {
    "LOCAL_FACILITY": "施設名（病院・役所・駅など）",
    "LOCAL_ORG": "団体・企業名",
    "LOCAL_AREA": "地域名（市区町村・町名など）",
}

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


def format_dict_category_label(category: str) -> str:
    """地元辞書の内部カテゴリキーを平易な日本語へ変換する."""
    return DICT_CATEGORY_LABELS.get(category, category)


def format_audit_action_label(action: str) -> str:
    """監査ログの操作種別コードを平易な日本語へ変換する."""
    return AUDIT_ACTION_LABELS.get(action, action)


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


def discover_usb_input_files(
    *,
    usb_mounts: Sequence[Path] | None = None,
    max_files: int = 200,
) -> list[tuple[Path, Path]]:
    """接続中 USB 内の対応ファイル一覧を (USBルート, ファイルパス) の組で安全に返す.

    出力先・隔離・監査・バックアップ等の管理フォルダおよび隠し要素・シンボリックリンクは除外する。
    """
    mounts = list(find_usb_mounts(require_writable=False)) if usb_mounts is None else list(usb_mounts)
    results: list[tuple[Path, Path]] = []

    def _walk(usb_root: Path, directory: Path, depth: int) -> None:
        if len(results) >= max_files or depth > 5:
            return
        try:
            entries = sorted(directory.iterdir(), key=lambda p: (not p.is_file(), p.name.lower()))
        except OSError:
            return
        for entry in entries:
            if len(results) >= max_files:
                return
            if entry.name.startswith(".") or entry.is_symlink():
                continue
            if entry.is_dir():
                if entry.name in _USB_INPUT_EXCLUDED_DIRS:
                    continue
                _walk(usb_root, entry, depth + 1)
            elif entry.is_file() and entry.suffix.lower() in SUPPORTED_EXTENSIONS:
                results.append((usb_root, entry))

    for mount in mounts:
        if mount.is_dir():
            _walk(mount, mount, 0)
    return results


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


def multiselect_no_filter_kwargs() -> dict[str, Any]:
    """Streamlit バージョン差を吸収しつつ st.multiselect の文字検索無効化引数を返す."""
    params = inspect.signature(st.multiselect).parameters
    if "filter_mode" in params:
        return {"filter_mode": None}
    return {}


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
    """要確認 → 自動チェック済 → 確認済の優先順、同順位はファイル名昇順で整列する."""
    order = {"warn": 0, "auto": 1, "done": 2}
    return sorted(items, key=lambda it: (order[item_status(it)], it.get("filename", "")))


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
            st.error(str(exc))
            st.rerun()
            return
        if not outcome.success:
            errors.append(f"{outcome.filename}（読み取り失敗：隔離済み）")
        progress.progress((idx + 1) / total, text=f"匿名化しています…（{idx + 1} / {total}件）")

    progress.empty()
    if errors:
        st.session_state["ingest_errors"] = errors
    st.session_state["uploader_nonce"] += 1
    st.session_state["show_add_uploader"] = False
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
            st.error(str(exc))
            st.rerun()
            return
        if not outcome.success:
            errors.append(f"{outcome.filename}（読み取り失敗：隔離済み）")
        progress.progress((idx + 1) / total, text=f"USB から取り込んで匿名化しています…（{idx + 1} / {total}件）")

    progress.empty()
    if errors:
        st.session_state["ingest_errors"] = errors
    st.session_state["uploader_nonce"] += 1
    st.session_state["show_add_uploader"] = False
    st.session_state.pop("completed_info", None)
    st.session_state.pop("pending_download", None)
    st.session_state.pop("confirm_discard_all", None)
    st.rerun()
