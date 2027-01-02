"""確認画面の要確認ジャンプ機能（原文⇔匿名化後の精密位置マッピング・UI・連動 JS）."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
import html
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from src.common import format_anonymized_tag


# 編集済み巨大テキストで SequenceMatcher が極端に遅くならないための安全上限
_MAX_DIFF_CHARS = 40_000

WARNING_JUMP_JS_PATH = Path(__file__).resolve().parent / "assets" / "warning_jump.js"
_CFG_PLACEHOLDER = "__CG_WARN_JUMP_CFG__"


@lru_cache(maxsize=1)
def load_warning_jump_js() -> str:
    """外出しされた要確認ジャンプ連動 JS テンプレートを読み込む（完全オフライン）."""
    return WARNING_JUMP_JS_PATH.read_text(encoding="utf-8")


@dataclass(frozen=True)
class WarningJumpTarget:
    """確認画面でジャンプ対象となる 1 件の要確認箇所（匿名化後 ⇔ 原文対応）."""

    index: int
    rule_name: str
    matched_text: str
    message: str
    anon_start: int
    anon_end: int
    orig_start: int
    orig_end: int


def deduplicate_warnings(
    text: str,
    warnings: Sequence[Any],
) -> list[tuple[int, int, str, str, str]]:
    """再検査警告を位置順に整列・重複排除し (start, end, rule_name, matched_text, message) を返す.

    同一開始位置では長いスパンを優先し、先行スパンと重なる後続警告は統合する。
    """
    text_len = len(text)
    if text_len == 0 or not warnings:
        return []

    ordered = sorted(
        warnings,
        key=lambda x: (int(getattr(x, "start", 0)), -int(getattr(x, "end", 0))),
    )
    selected: list[tuple[int, int, str, str, str]] = []
    for w in ordered:
        s = max(0, min(text_len, int(getattr(w, "start", 0))))
        e = max(s, min(text_len, int(getattr(w, "end", s))))
        if e <= s:
            continue
        if selected and s < selected[-1][1]:
            continue
        rule_name = str(getattr(w, "rule_name", "WARN"))
        matched_text = text[s:e]
        message = str(getattr(w, "message", ""))
        selected.append((s, e, rule_name, matched_text, message))
    return selected


def _build_initial_anonymized_segments(
    original_text: str,
    matches: Sequence[Mapping[str, Any]],
) -> tuple[str, list[tuple[int, int, int, int, bool]]]:
    """原文と matches から初期匿名化テキストおよび区間対応表を構築する.

    JapaneseAnonymizer.anonymize() と同一の決定論的タグ採番規則を用いて、
    (orig_start, orig_end, anon_start, anon_end, is_replaced) の非重複セグメント列を返す。
    """
    orig_len = len(original_text)
    if orig_len == 0:
        return "", []

    ordered = sorted(
        matches,
        key=lambda m: (int(m.get("start", 0)), -int(m.get("end", 0))),
    )

    value_to_tag: dict[tuple[str, str], str] = {}
    type_counters: dict[str, int] = {}
    segments: list[tuple[int, int, int, int, bool]] = []
    out_chunks: list[str] = []
    orig_cursor = 0
    anon_cursor = 0

    for m in ordered:
        start = max(0, min(orig_len, int(m.get("start", 0))))
        end = max(start, min(orig_len, int(m.get("end", start))))
        if start < orig_cursor or end <= start:
            continue

        if start > orig_cursor:
            gap = original_text[orig_cursor:start]
            out_chunks.append(gap)
            next_anon = anon_cursor + len(gap)
            segments.append((orig_cursor, start, anon_cursor, next_anon, False))
            anon_cursor = next_anon

        ent = str(m.get("entity_type", "PII"))
        matched_val = str(m.get("text", "")) or original_text[start:end]
        key = (ent, matched_val)
        if key not in value_to_tag:
            cnt = type_counters.get(ent, 0) + 1
            type_counters[ent] = cnt
            value_to_tag[key] = format_anonymized_tag(ent, cnt)
        tag = value_to_tag[key]

        out_chunks.append(tag)
        next_anon = anon_cursor + len(tag)
        segments.append((start, end, anon_cursor, next_anon, True))
        anon_cursor = next_anon
        orig_cursor = end

    if orig_cursor < orig_len:
        tail = original_text[orig_cursor:orig_len]
        out_chunks.append(tail)
        next_anon = anon_cursor + len(tail)
        segments.append((orig_cursor, orig_len, anon_cursor, next_anon, False))

    return "".join(out_chunks), segments


def _map_edited_span_to_base(
    span_start: int,
    span_end: int,
    *,
    edited_len: int,
    base_len: int,
    opcodes: Sequence[tuple[str, int, int, int, int]] | None,
) -> tuple[int, int]:
    """編集後テキスト上の区間 [span_start, span_end) を初期匿名化テキスト上の区間へ写像する."""
    if opcodes is None:
        s = max(0, min(base_len, span_start))
        e = max(s, min(base_len, span_end))
        return s, e

    mapped_starts: list[int] = []
    mapped_ends: list[int] = []

    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "delete":
            continue
        if j2 <= span_start or j1 >= span_end:
            continue

        ov_s = max(span_start, j1)
        ov_e = min(span_end, j2)
        if tag == "equal":
            mapped_starts.append(i1 + (ov_s - j1))
            mapped_ends.append(i1 + (ov_e - j1))
        elif tag == "insert":
            mapped_starts.append(i1)
            mapped_ends.append(i1)
        elif tag == "replace":
            j_len = max(1, j2 - j1)
            i_len = max(0, i2 - i1)
            if i_len == 0:
                mapped_starts.append(i1)
                mapped_ends.append(i1)
            else:
                rel_s = (ov_s - j1) / j_len
                rel_e = (ov_e - j1) / j_len
                bs = i1 + int(rel_s * i_len)
                be = i1 + int(round(rel_e * i_len))
                if be <= bs and bs < i2:
                    be = min(i2, bs + 1)
                mapped_starts.append(max(i1, min(i2, bs)))
                mapped_ends.append(max(i1, min(i2, be)))

    if mapped_starts and mapped_ends:
        bs = max(0, min(base_len, min(mapped_starts)))
        be = max(bs, min(base_len, max(mapped_ends)))
        return bs, be

    # フォールバック（空文字列や境界外など）
    if edited_len <= 0 or base_len <= 0:
        return 0, 0
    approx_s = int((span_start / edited_len) * base_len)
    approx_e = int((span_end / edited_len) * base_len)
    approx_s = max(0, min(base_len, approx_s))
    approx_e = max(approx_s, min(base_len, approx_e))
    return approx_s, approx_e


def _map_base_point_to_original(
    pos: int,
    segments: Sequence[tuple[int, int, int, int, bool]],
    orig_len: int,
) -> int:
    """初期匿名化テキスト上の単一オフセットを原文上のオフセットへ変換する."""
    if not segments or orig_len <= 0:
        return 0
    if pos <= 0:
        return 0

    for orig_s, orig_e, anon_s, anon_e, is_replaced in segments:
        if pos < anon_s:
            return max(0, min(orig_len, orig_s))
        if anon_s <= pos <= anon_e:
            if not is_replaced:
                return max(0, min(orig_len, orig_s + (pos - anon_s)))
            if pos == anon_e:
                return max(0, min(orig_len, orig_e))
            return max(0, min(orig_len, orig_s))
    return orig_len


def _map_base_span_to_original(
    base_start: int,
    base_end: int,
    segments: Sequence[tuple[int, int, int, int, bool]],
    orig_len: int,
) -> tuple[int, int]:
    """初期匿名化テキスト上の区間 [base_start, base_end) を原文上の対応区間へ変換する."""
    if orig_len <= 0 or not segments:
        return 0, 0

    if base_end <= base_start:
        pt = _map_base_point_to_original(base_start, segments, orig_len)
        return pt, pt

    orig_starts: list[int] = []
    orig_ends: list[int] = []
    for orig_s, orig_e, anon_s, anon_e, is_replaced in segments:
        if anon_e <= base_start or anon_s >= base_end:
            continue
        if not is_replaced:
            ov_s = max(base_start, anon_s)
            ov_e = min(base_end, anon_e)
            orig_starts.append(orig_s + (ov_s - anon_s))
            orig_ends.append(orig_s + (ov_e - anon_s))
        else:
            orig_starts.append(orig_s)
            orig_ends.append(orig_e)

    if orig_starts and orig_ends:
        os_pos = max(0, min(orig_len, min(orig_starts)))
        oe_pos = max(os_pos, min(orig_len, max(orig_ends)))
        return os_pos, oe_pos

    pt = _map_base_point_to_original(base_start, segments, orig_len)
    return pt, pt


def build_warning_jump_targets(
    original_text: str,
    matches: Sequence[Mapping[str, Any]],
    edited_text: str,
    warnings: Sequence[Any],
) -> list[WarningJumpTarget]:
    """重複排除された要確認一覧と、それぞれの対となる原文対応区間を構築する."""
    deduped = deduplicate_warnings(edited_text, warnings)
    if not deduped:
        return []

    initial_anon, segments = _build_initial_anonymized_segments(original_text, matches)
    orig_len = len(original_text)
    edited_len = len(edited_text)
    base_len = len(initial_anon)

    opcodes: list[tuple[str, int, int, int, int]] | None = None
    if edited_text != initial_anon:
        autojunk = (base_len + edited_len) > _MAX_DIFF_CHARS
        matcher = SequenceMatcher(None, initial_anon, edited_text, autojunk=autojunk)
        opcodes = matcher.get_opcodes()

    targets: list[WarningJumpTarget] = []
    for idx, (a_start, a_end, rule_name, matched_text, message) in enumerate(deduped):
        b_start, b_end = _map_edited_span_to_base(
            a_start,
            a_end,
            edited_len=edited_len,
            base_len=base_len,
            opcodes=opcodes,
        )
        o_start, o_end = _map_base_span_to_original(b_start, b_end, segments, orig_len)
        targets.append(
            WarningJumpTarget(
                index=idx,
                rule_name=rule_name,
                matched_text=matched_text,
                message=message,
                anon_start=a_start,
                anon_end=a_end,
                orig_start=o_start,
                orig_end=o_end,
            )
        )
    return targets


def normalize_jump_item_id(item_id: str) -> str:
    """DOM 属性・JS 間で完全一致する単一行 item_id へ正規化する（先頭/末尾空白は保持）."""
    return str(item_id).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")


def _normalize_inline_text(text: str) -> str:
    """属性値・単一行表示用に改行文字（\\r / \\n）を半角スペースへ正規化する."""
    return " ".join(str(text).splitlines()).strip()


def _truncate_snippet(text: str, max_chars: int = 26) -> str:
    cleaned = _normalize_inline_text(text)
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 1] + "…"


def render_warning_jump_bar(
    item_id: str,
    targets: Sequence[WarningJumpTarget],
) -> str:
    """左右プレビュー直上に表示する要確認ジャンプ操作バーの 1 行 HTML を返す（XSS 安全）."""
    total = len(targets)
    if total == 0:
        return ""

    first = targets[0]
    esc_item_id = html.escape(normalize_jump_item_id(item_id), quote=True)
    esc_first_snippet = html.escape(_truncate_snippet(first.matched_text))
    esc_first_title = html.escape(
        _normalize_inline_text(first.message or first.matched_text),
        quote=True,
    )

    if total == 1:
        nav_html = (
            '<button type="button" class="cg-jump-nav-btn cg-jump-nav-btn-primary" '
            'data-cg-jump-action="goto" data-cg-jump-idx="0" '
            'title="要確認箇所と原文の位置へ移動（Alt+↓ / Alt+J）" '
            'aria-label="要確認箇所と原文の位置へ移動">📍 要確認箇所へ移動</button>'
        )
    else:
        nav_html = (
            '<button type="button" class="cg-jump-nav-btn" '
            'data-cg-jump-action="prev" '
            'title="前の要確認箇所へ移動（Alt+↑ / Alt+K）" '
            'aria-label="前の要確認箇所へ移動">◀ 前の箇所</button>'
            '<button type="button" class="cg-jump-nav-btn cg-jump-nav-btn-primary" '
            'data-cg-jump-action="next" '
            'title="次の要確認箇所へ移動（Alt+↓ / Alt+J）" '
            'aria-label="次の要確認箇所へ移動">次の箇所 ▶</button>'
        )

    return (
        f'<div class="cg-jump-bar" data-cg-jump-bar="1" data-cg-item-id="{esc_item_id}" data-cg-total="{total}">'
        '<div class="cg-jump-bar-info">'
        '<span class="cg-jump-bar-label">⚠️ 要確認箇所へジャンプ</span>'
        f'<span class="cg-jump-counter" data-cg-jump-counter="1">1 / {total}</span>'
        f'<span class="cg-jump-snippet" data-cg-jump-snippet="1" title="{esc_first_title}">「{esc_first_snippet}」</span>'
        "</div>"
        f'<div class="cg-jump-bar-actions">{nav_html}</div>'
        "</div>"
    )


def render_warning_jump_chips(
    item_id: str,
    targets: Sequence[WarningJumpTarget],
    *,
    max_visible: int = 20,
) -> str:
    """クリックで該当の要確認位置＋原文位置へ同時ジャンプできるチップ群の 1 行 HTML を返す（XSS 安全）."""
    if not targets:
        return ""

    esc_item_id = html.escape(normalize_jump_item_id(item_id), quote=True)
    buttons: list[str] = []
    for t in targets[:max_visible]:
        active_cls = " is-active" if t.index == 0 else ""
        esc_text = html.escape(_truncate_snippet(t.matched_text, max_chars=36))
        inline_matched = _normalize_inline_text(t.matched_text)
        inline_message = _normalize_inline_text(t.message)
        title_raw = f"{t.index + 1}件目へ移動：{inline_matched}"
        if inline_message:
            title_raw += f"（{inline_message}）"
        esc_title = html.escape(title_raw, quote=True)
        buttons.append(
            f'<button type="button" class="cg-warn-chip cg-warn-chip-btn{active_cls}" '
            f'data-cg-jump-idx="{t.index}" data-cg-item-id="{esc_item_id}" '
            f'title="{esc_title}" aria-label="{esc_title}">'
            f'<span class="cg-warn-chip-no">{t.index + 1}</span>'
            f"<span>⚠️ {esc_text}</span>"
            "</button>"
        )

    return (
        f'<div class="cg-chip-wrap" data-cg-jump-chips="1" data-cg-item-id="{esc_item_id}">'
        f'{"".join(buttons)}'
        "</div>"
    )


def build_warning_jump_script(
    item_id: str,
    targets: Sequence[WarningJumpTarget],
    *,
    edit_mode: bool,
    auto_jump_first: bool = True,
) -> str:
    """親ドキュメント上で左右ペイン同時スクロール・強調・textarea選択を行う完全オフライン JS HTML を生成する."""
    payload = {
        "itemId": normalize_jump_item_id(item_id),
        "editMode": bool(edit_mode),
        "autoJumpFirst": bool(auto_jump_first),
        "targets": [
            {
                "index": t.index,
                "start": t.anon_start,
                "end": t.anon_end,
                "text": t.matched_text,
                "snippet": _truncate_snippet(t.matched_text),
                "message": t.message,
            }
            for t in targets
        ],
    }
    safe_json = (
        json.dumps(payload, ensure_ascii=False)
        .replace("</", "<\\/")
        .replace("<!--", "\\u003c!--")
    )
    js_body = load_warning_jump_js().replace(_CFG_PLACEHOLDER, safe_json, 1)
    return f"<script>\n{js_body}</script>"
