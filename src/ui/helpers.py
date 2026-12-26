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
import zipfile
from typing import Any

import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger, ClockAnomalyError
from src.auth import AppSettings, AuthUser
from src.bcp_backup import BcpInspectResult
from src.clock_guard import ClockStatus
from src.config import SUPPORTED_EXTENSIONS, find_usb_mounts
from src.pipeline import ingest_uploaded_file, item_needs_attention, list_pending_reviews
from src.ui_components import render_bcp_inspect_card

UPLOAD_TYPES = sorted(ext.lstrip(".") for ext in SUPPORTED_EXTENSIONS)

# 設定モーダル内の入力フィールド幅比率（ログイン画面 48% 幅と統一・中央配置）
NARROW_FIELD_COLUMNS: tuple[float, float, float] = (2.6, 4.8, 2.6)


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


def step_wrapped_int(current: int, delta: int, *, min_value: int, max_value: int) -> int:
    """範囲 [min_value, max_value] 内で整数を循環増減する（時 0-23 / 分・秒 0-59 用）."""
    span = max_value - min_value + 1
    return min_value + ((int(current) - min_value + delta) % span)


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
    progress = st.progress(0.0, text="匿名化しています…")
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
        progress.progress((idx + 1) / len(uploaded_files))

    progress.empty()
    if errors:
        st.session_state["ingest_errors"] = errors
    st.session_state["uploader_nonce"] += 1
    st.session_state["show_add_uploader"] = False
    st.session_state.pop("completed_info", None)
    st.session_state.pop("pending_download", None)
    st.rerun()
