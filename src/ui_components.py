"""AI CleanGate モダン UI コンポーネント（完全オフライン対応：インライン SVG + CSS）."""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache
import html
from pathlib import Path
import re
from typing import Any, Sequence

from src.ui.warning_jump import deduplicate_warnings, normalize_jump_item_id

# エンティティ種別ごとのハイライト配色（背景色・文字色・表示ラベル）
ENTITY_STYLES: dict[str, tuple[str, str, str]] = {
    "PERSON": ("#DBEAFE", "#1E40AF", "氏名"),
    "JP_PHONE": ("#F3E8FF", "#6B21A8", "電話"),
    "EMAIL_ADDRESS": ("#FCE7F3", "#9D174D", "メール"),
    "JP_POSTAL_CODE": ("#FEF3C7", "#92400E", "〒"),
    "JP_ADDRESS": ("#FFEDD5", "#9A3412", "住所"),
    "JP_MY_NUMBER": ("#FEE2E2", "#991B1B", "個人番号"),
    "JP_DATE": ("#E0F2FE", "#075985", "日付"),
    "DATE_TIME": ("#E0F2FE", "#075985", "日時"),
    "LOCAL_FACILITY": ("#FEF9C3", "#854D0E", "施設"),
    "LOCAL_ORG": ("#ECFCCB", "#3F6212", "団体"),
    "LOCAL_AREA": ("#DCFCE7", "#166534", "地域"),
    "LOCAL_PRODUCT": ("#CCFBF1", "#115E59", "商品"),
    "LOCAL_PROJECT": ("#EDE9FE", "#5B21B6", "案件"),
    "LOCAL_DEPT": ("#E0E7FF", "#3730A3", "部署"),
    "LOCAL_OTHER": ("#F1F5F9", "#334155", "その他"),
    "LOCATION": ("#FFEDD5", "#9A3412", "場所"),
    "ORG": ("#E0E7FF", "#3730A3", "組織"),
    "ORGANIZATION": ("#E0E7FF", "#3730A3", "組織"),
}

# インライン SVG アイコン（完全オフラインで鮮明に表示）
SVG_ICONS: dict[str, str] = {
    "shield": (
        '<svg width="28" height="28" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>'
        '<path d="m9 12 2 2 4-4"/></svg>'
    ),
    "usb": (
        '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<circle cx="10" cy="7" r="1"/><circle cx="4" cy="20" r="1"/>'
        '<path d="M4.7 19.3 19 5"/><path d="m21 3-3 1 2 2Z"/>'
        '<path d="M9.26 7.68 5 12l2 5"/><path d="m10 14 5 2 3.5-3.5"/>'
        '<path d="m18 12 1-1 1 1-1 1Z"/></svg>'
    ),
    "spark": (
        '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="m12 3-1.912 5.813a2 2 0 0 1-1.275 1.275L3 12l5.813 1.912a2 2 0 0 1 1.275 1.275L12 21l1.912-5.813a2 2 0 0 1 1.275-1.275L21 12l-5.813-1.912a2 2 0 0 1-1.275-1.275L12 3Z"/>'
        "</svg>"
    ),
    "eye": (
        '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/>'
        '<circle cx="12" cy="12" r="3"/></svg>'
    ),
    "export": (
        '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>'
        '<polyline points="17 8 12 3 7 8"/><line x1="12" x2="12" y1="3" y2="15"/></svg>'
    ),
    "check": (
        '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">'
        '<polyline points="20 6 9 17 4 12"/></svg>'
    ),
    "arrow": (
        '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">'
        '<line x1="5" x2="19" y1="12" y2="12"/><polyline points="12 5 19 12 12 19"/></svg>'
    ),
    "warn": (
        '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/>'
        '<line x1="12" x2="12" y1="9" y2="13"/><line x1="12" x2="12.01" y1="17" y2="17"/></svg>'
    ),
    "upload": (
        '<svg width="34" height="34" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>'
        '<polyline points="17 8 12 3 7 8"/><line x1="12" x2="12" y1="3" y2="15"/></svg>'
    ),
}


def render_stepper(
    *,
    active_step: int,
    recommended_step: int,
    raw_count: int,
    pending_count: int,
    clean_count: int,
    just_completed: bool = False,
) -> str:
    """旧 4 ステップ UI 互換ステッパー描画（テスト回帰保証のため存置）."""
    steps = [
        (1, "USB 取込", "usb", f"{raw_count} 件", "USB を挿して取込"),
        (2, "AI 匿名化", "spark", f"{raw_count} 件待ち", "自動で一括マスク"),
        (3, "目視確認", "eye", f"{pending_count} 件待ち", "ハイライト確認・承認"),
        (4, "USB 搬出", "export", f"{clean_count} 件", "USB へ書き出し完了"),
    ]

    parts: list[str] = ['<div class="cg-stepper">']
    for idx, (num, title, icon_key, count_badge, default_hint) in enumerate(steps):
        if just_completed:
            state_cls = "is-done"
            num_badge = f"✓ STEP {num}"
            hint = "完了"
        elif num == recommended_step:
            state_cls = "is-recommended"
            num_badge = f"▶ STEP {num}"
            hint = "次に行う操作"
        elif num < recommended_step:
            state_cls = "is-done"
            num_badge = "✓ 完了"
            hint = "済"
        else:
            state_cls = ""
            num_badge = f"STEP {num}"
            hint = default_hint

        viewing_cls = " is-viewing" if active_step == num else ""
        icon_svg = SVG_ICONS["check"] if state_cls == "is-done" else SVG_ICONS[icon_key]

        parts.append(
            f"""
            <div class="cg-step-card {state_cls}{viewing_cls}">
              <div class="cg-step-top">
                <span class="cg-step-num">{num_badge}</span>
                <span class="cg-step-count">{html.escape(count_badge)}</span>
              </div>
              <div class="cg-step-body">
                <div class="cg-step-icon">{icon_svg}</div>
                <div>
                  <div class="cg-step-title">{html.escape(title)}</div>
                  <div class="cg-step-hint">{html.escape(hint)}</div>
                </div>
              </div>
            </div>
            """
        )
        if idx < len(steps) - 1:
            parts.append(f'<div class="cg-step-arrow">{SVG_ICONS["arrow"]}</div>')

    parts.append("</div>")
    return "".join(parts)


def _escape_preview_text(text: str) -> str:
    """プレビュー枠内テキストを HTML エスケープし、空行による Markdown ブロック分断を防ぐ."""
    return html.escape(text).replace("\r\n", "\n").replace("\r", "\n").replace("\n", "&#10;")


def _preview_box_open_tag(pane: str = "", pane_item_id: str = "") -> str:
    attrs = ['class="cg-preview-box"']
    if pane:
        attrs.append(f'data-cg-pane="{html.escape(pane, quote=True)}"')
    if pane_item_id:
        attrs.append(f'data-cg-item-id="{html.escape(normalize_jump_item_id(pane_item_id), quote=True)}"')
    return f"<div {' '.join(attrs)}>"


_SAFE_CSS_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{3,8}$")


def _safe_css_color(raw: str, fallback: str) -> str:
    """CSS インライン配色へ安全に埋め込める #HEX 色値のみ許可し、異常値はフォールバックする."""
    cleaned = str(raw or "").strip()
    return cleaned if _SAFE_CSS_HEX_RE.fullmatch(cleaned) else fallback


def render_highlighted_original(
    text: str,
    matches: list[dict[str, Any]],
    *,
    extra_entity_styles: dict[str, tuple[str, str, str]] | None = None,
    jump_targets: Sequence[Any] | None = None,
    pane_item_id: str = "",
) -> str:
    """原文の検出箇所をカテゴリ別の色付きハイライト HTML に変換する（XSS 安全・ジャンプ対応）."""
    open_tag = _preview_box_open_tag("original" if (jump_targets is not None or pane_item_id) else "", pane_item_id)
    if not text:
        return f"{open_tag}(空)</div>"

    text_len = len(text)
    ordered = sorted(matches, key=lambda m: (int(m.get("start", 0)), -int(m.get("end", 0))))
    match_spans: list[tuple[int, int, str, str, str]] = []
    cursor = 0
    for m in ordered:
        start = max(0, min(text_len, int(m.get("start", 0))))
        end = max(start, min(text_len, int(m.get("end", start))))
        if start < cursor or end <= start:
            continue
        ent = str(m.get("entity_type", "PII"))
        style = ENTITY_STYLES.get(ent)
        if style is None and extra_entity_styles:
            style = extra_entity_styles.get(ent)
        bg, fg, label = style if style is not None else ("#E2E8F0", "#1E293B", ent)
        match_spans.append((start, end, bg, fg, label))
        cursor = end

    # ジャンプ対象スパン（区間）と挿入点ピン（幅0）を収集
    target_spans: list[tuple[int, int, int]] = []
    pin_points: dict[int, list[int]] = {}
    if jump_targets:
        for t in jump_targets:
            t_idx = int(getattr(t, "index", 0))
            os_pos = max(0, min(text_len, int(getattr(t, "orig_start", 0))))
            oe_pos = max(os_pos, min(text_len, int(getattr(t, "orig_end", os_pos))))
            if oe_pos > os_pos:
                target_spans.append((os_pos, oe_pos, t_idx))
            else:
                pin_points.setdefault(os_pos, []).append(t_idx)

    # 単純ケース（ジャンプ対象なし）は高速パス
    if not target_spans and not pin_points:
        chunks: list[str] = []
        cursor = 0
        for start, end, bg, fg, label in match_spans:
            if start > cursor:
                chunks.append(_escape_preview_text(text[cursor:start]))
            snippet = _escape_preview_text(text[start:end])
            bg = _safe_css_color(bg, "#E2E8F0")
            fg = _safe_css_color(fg, "#1E293B")
            chunks.append(
                f'<mark class="cg-hl" style="background:{bg};color:{fg};">'
                f'{snippet}<span class="cg-hl-tag">{html.escape(label)}</span></mark>'
            )
            cursor = end
        if cursor < text_len:
            chunks.append(_escape_preview_text(text[cursor:]))
        return f'{open_tag}{"".join(chunks)}</div>'

    # 境界点分割により、既存マスクハイライトとジャンプ対象が重なっても HTML タグ非交差を保証する
    boundaries: set[int] = {0, text_len}
    for start, end, _, _, _ in match_spans:
        boundaries.add(start)
        boundaries.add(end)
    for ts, te, _ in target_spans:
        boundaries.add(ts)
        boundaries.add(te)
    for pin_pos in pin_points:
        boundaries.add(pin_pos)
    sorted_bounds = sorted(boundaries)

    chunks = []
    for i in range(len(sorted_bounds) - 1):
        seg_s = sorted_bounds[i]
        seg_e = sorted_bounds[i + 1]

        for pin_idx in pin_points.get(seg_s, ()):
            chunks.append(
                f'<span class="cg-orig-jump-pin" data-cg-orig-warn-idx="{pin_idx}"></span>'
            )

        if seg_e <= seg_s:
            continue

        active_match: tuple[int, int, str, str, str] | None = None
        for ms in match_spans:
            if ms[0] <= seg_s and seg_e <= ms[1]:
                active_match = ms
                break

        hit_target_indices = [t_idx for ts, te, t_idx in target_spans if ts <= seg_s and seg_e <= te]
        snippet = _escape_preview_text(text[seg_s:seg_e])

        if active_match is not None:
            _, m_end, bg, fg, label = active_match
            bg = _safe_css_color(bg, "#E2E8F0")
            fg = _safe_css_color(fg, "#1E293B")
            tag_html = f'<span class="cg-hl-tag">{html.escape(label)}</span>' if seg_e == m_end else ""
            if hit_target_indices:
                primary_idx = hit_target_indices[0]
                extra_pins = "".join(
                    f'<span class="cg-orig-jump-pin" data-cg-orig-warn-idx="{extra_i}"></span>'
                    for extra_i in hit_target_indices[1:]
                )
                chunks.append(
                    f"{extra_pins}"
                    f'<mark class="cg-hl cg-orig-warn-target" data-cg-orig-warn-idx="{primary_idx}" '
                    f'title="クリックすると右の匿名化後もこの位置に合わせます" '
                    f'style="background:{bg};color:{fg};">{snippet}{tag_html}</mark>'
                )
            else:
                chunks.append(
                    f'<mark class="cg-hl" style="background:{bg};color:{fg};">{snippet}{tag_html}</mark>'
                )
        elif hit_target_indices:
            primary_idx = hit_target_indices[0]
            extra_pins = "".join(
                f'<span class="cg-orig-jump-pin" data-cg-orig-warn-idx="{extra_i}"></span>'
                for extra_i in hit_target_indices[1:]
            )
            chunks.append(
                f"{extra_pins}"
                f'<mark class="cg-orig-warn-target" data-cg-orig-warn-idx="{primary_idx}" '
                f'title="クリックすると右の匿名化後もこの位置に合わせます">{snippet}</mark>'
            )
        else:
            chunks.append(snippet)

    for pin_idx in pin_points.get(text_len, ()):
        chunks.append(
            f'<span class="cg-orig-jump-pin" data-cg-orig-warn-idx="{pin_idx}"></span>'
        )

    return f'{open_tag}{"".join(chunks)}</div>'


_MASK_TAG_RE = re.compile(r"\[[A-Z0-9_]+_\d{3}\]")


def render_highlighted_anonymized(
    text: str,
    warnings: list[Any],
    *,
    jump_targets: Sequence[Any] | None = None,
    pane_item_id: str = "",
) -> str:
    """匿名化後テキストのマスク済みタグを緑系、残存疑い箇所を赤色で強調表示する（XSS 安全・ジャンプ対応）."""
    open_tag = _preview_box_open_tag("anonymized" if (jump_targets is not None or pane_item_id) else "", pane_item_id)
    if not text:
        return f"{open_tag}(空)</div>"

    # 警告スパンを重複排除して整列（赤強調を最優先・jump_targets があれば単一正本として共有）
    spans: list[tuple[int, int, str, str, int | None]] = []
    if jump_targets is not None:
        text_len = len(text)
        for t in jump_targets:
            s = max(0, min(text_len, int(getattr(t, "anon_start", 0))))
            e = max(s, min(text_len, int(getattr(t, "anon_end", s))))
            if e <= s:
                continue
            if spans and s < spans[-1][1]:
                continue
            spans.append((s, e, "danger", str(getattr(t, "rule_name", "WARN")), int(getattr(t, "index", len(spans)))))
    else:
        for idx, (s, e, rule_name, _, _) in enumerate(deduplicate_warnings(text, warnings)):
            spans.append((s, e, "danger", rule_name, idx))

    # マスク済みタグ [XXX_001] は警告スパンと重ならない部分のみ緑バッジ化
    all_spans = list(spans)
    for m in _MASK_TAG_RE.finditer(text):
        s, e = m.start(), m.end()
        if any(not (e <= ws or s >= we) for ws, we, _, _, _ in spans):
            continue
        all_spans.append((s, e, "masked", "", None))

    all_spans.sort(key=lambda x: x[0])

    chunks: list[str] = []
    cursor = 0
    for s, e, kind, label, warn_idx in all_spans:
        if s < cursor:
            continue
        if s > cursor:
            chunks.append(_escape_preview_text(text[cursor:s]))
        snippet = _escape_preview_text(text[s:e])
        if kind == "danger":
            idx_attr = f' data-cg-anon-warn-idx="{warn_idx}"' if warn_idx is not None else ""
            click_cls = " cg-hl-danger-clickable" if warn_idx is not None else ""
            click_title = ' title="クリックすると左の原文もこの位置に合わせます"' if warn_idx is not None else ""
            chunks.append(
                f'<mark class="cg-hl-danger{click_cls}"{idx_attr}{click_title}>⚠️ {snippet}'
                f'<span class="cg-hl-tag">要確認</span></mark>'
            )
        else:
            chunks.append(f'<span class="cg-hl-masked">{snippet}</span>')
        cursor = e

    if cursor < len(text):
        chunks.append(_escape_preview_text(text[cursor:]))

    return f'{open_tag}{"".join(chunks)}</div>'


def render_legend_chips(
    entity_counts: dict[str, int],
    *,
    extra_entity_styles: dict[str, tuple[str, str, str]] | None = None,
) -> str:
    """検出されたエンティティ種別のカラー凡例チップを描画する."""
    if not entity_counts:
        return ""
    chips: list[str] = ['<div class="cg-chip-wrap">']
    for ent, cnt in entity_counts.items():
        style = ENTITY_STYLES.get(ent)
        if style is None and extra_entity_styles:
            style = extra_entity_styles.get(ent)
        bg, fg, label = style if style is not None else ("#E2E8F0", "#1E293B", ent)
        bg = _safe_css_color(bg, "#E2E8F0")
        fg = _safe_css_color(fg, "#1E293B")
        chips.append(
            f'<span class="cg-legend-chip" style="background:{bg};color:{fg};">'
            f"{html.escape(label)} × {cnt}</span>"
        )
    chips.append("</div>")
    return "".join(chips)


# ==============================================================================
# 公式ブランドロゴ資産（assets/brand/BRAND_GUIDELINES.md 準拠・完全オフライン読込）
# ==============================================================================
BRAND_ASSET_DIR = Path(__file__).resolve().parent.parent / "assets" / "brand"
BRAND_MARK_SVG_PATH = BRAND_ASSET_DIR / "cleangate-mark.svg"
BRAND_APP_ICON_SVG_PATH = BRAND_ASSET_DIR / "cleangate-app-icon-green.svg"
BRAND_FAVICON_PNG_PATH = BRAND_ASSET_DIR / "cleangate-app-icon-green-128.png"

_FALLBACK_BRAND_MARK_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" fill="none" '
    'role="img" aria-label="AI CleanGate Symbol">'
    '<path d="M41 12.5H19.5C15.082 12.5 11.5 16.082 11.5 20.5V43.5C11.5 47.918 15.082 51.5 19.5 51.5'
    'H47C49.761 51.5 52 49.261 52 46.5V33.5H30" stroke="#125440" stroke-width="6.8" '
    'stroke-linecap="butt" stroke-linejoin="round"/>'
    '<rect x="46.2" y="9.1" width="9.2" height="9.2" rx="2.2" fill="#D93848"/>'
    "</svg>"
)

_FALLBACK_BRAND_APP_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" fill="none" '
    'role="img" aria-label="AI CleanGate App Icon (Green)">'
    '<rect x="16" y="16" width="480" height="480" rx="104" fill="#125440"/>'
    '<g transform="translate(77.4, 76) scale(5.625)">'
    '<path d="M41 12.5H19.5C15.082 12.5 11.5 16.082 11.5 20.5V43.5C11.5 47.918 15.082 51.5 19.5 51.5'
    'H47C49.761 51.5 52 49.261 52 46.5V33.5H30" stroke="#FFFFFF" stroke-width="6.8" '
    'stroke-linecap="butt" stroke-linejoin="round"/>'
    '<rect x="46.2" y="9.1" width="9.2" height="9.2" rx="2.2" fill="#D93848" stroke="#FFFFFF" stroke-width="1.5"/>'
    "</g></svg>"
)


@lru_cache(maxsize=1)
def load_brand_mark_svg() -> str:
    """公式シンボルマーク SVG（cleangate-mark.svg）を読み込んで返す."""
    if BRAND_MARK_SVG_PATH.is_file():
        return BRAND_MARK_SVG_PATH.read_text(encoding="utf-8").strip()
    return _FALLBACK_BRAND_MARK_SVG


@lru_cache(maxsize=1)
def load_brand_app_icon_svg() -> str:
    """公式アプリアイコン SVG（cleangate-app-icon-green.svg）を読み込んで返す."""
    if BRAND_APP_ICON_SVG_PATH.is_file():
        return BRAND_APP_ICON_SVG_PATH.read_text(encoding="utf-8").strip()
    return _FALLBACK_BRAND_APP_ICON_SVG


def resolve_page_icon(icon_path: Path | None = None) -> Path | str:
    """Streamlit page_icon 用の公式ロゴ PNG パスを返す（ファイル不在時は絵文字へフォールバック）."""
    target = BRAND_FAVICON_PNG_PATH if icon_path is None else icon_path
    return target if target.is_file() else "🛡️"


# ==============================================================================
# 極限シンプル UI スタイル・コンポーネント (v0.5+)
# ==============================================================================
MINIMAL_CSS_PATH = Path(__file__).resolve().parent / "ui" / "minimal.css"
MINIMAL_CSS_STYLES_DIR = Path(__file__).resolve().parent / "ui" / "styles"
_CSS_IMPORT_RE = re.compile(r'^\s*@import\s+url\(\s*["\']([^"\']+)["\']\s*\)\s*;\s*$')


def _read_inlined_css(entry_path: Path) -> str:
    """CSS マニフェスト内のローカル @import を展開して単一のオフライン CSS テキストへ結合する."""
    base_dir = entry_path.parent.resolve()
    chunks: list[str] = []
    for line in entry_path.read_text(encoding="utf-8").splitlines(keepends=True):
        m = _CSS_IMPORT_RE.match(line)
        if not m:
            chunks.append(line)
            continue
        rel_ref = m.group(1).strip()
        target = (entry_path.parent / rel_ref).resolve()
        try:
            target.relative_to(base_dir)
        except ValueError as exc:
            raise ValueError(f"Disallowed CSS import path outside UI directory: {rel_ref}") from exc
        if not target.is_file():
            raise FileNotFoundError(f"Missing CSS module imported by {entry_path.name}: {rel_ref}")
        chunks.append(target.read_text(encoding="utf-8"))
        if not chunks[-1].endswith("\n"):
            chunks.append("\n")
    return "".join(chunks)


@lru_cache(maxsize=1)
def load_minimal_css() -> str:
    """外出しスタイルシート（src/ui/minimal.css ＆ src/ui/styles/*.css）をインライン結合して <style> ブロックとして返す."""
    css_body = _read_inlined_css(MINIMAL_CSS_PATH)
    return f"\n<style>\n{css_body}</style>\n"


MINIMAL_CSS: str = load_minimal_css()


def render_network_badge(is_isolated: bool) -> str:
    """ヘッダ用の外部通信ステータスバッジを返す（通信可の場合は赤文字で強調）."""
    if is_isolated:
        return (
            '<span class="cg-net-pill cg-net-pill-safe" '
            'title="インターネットや社内ネットワークから遮断された安全な状態です">'
            "● 外部通信 遮断中</span>"
        )
    return (
        '<span class="cg-net-pill cg-net-pill-danger" '
        'title="外部と通信できる状態です。管理者へ確認してください">'
        "⚠️ 外部通信が有効です</span>"
    )


def render_network_warning_banner(reasons: tuple[str, ...] | list[str] = ()) -> str:
    """通信可状態のときにヘッダ直下へ表示する赤文字警告バーを返す."""
    detail_html = ""
    if reasons:
        joined = " ／ ".join(html.escape(r) for r in reasons)
        detail_html = f'<div class="cg-net-alert-sub">検出内容：{joined}</div>'
    return (
        '<div class="cg-net-alert">'
        "⚠️ このパソコンは現在、外部と通信できる状態です。"
        "個人情報を含むファイルを処理する前に、LANケーブルを抜くか Wi-Fi をオフにしてください"
        "（判断に迷う場合は、管理者または導入元の保守窓口へ連絡してください）。"
        f"{detail_html}"
        "</div>"
    )


ROLE_CAPABILITY_ROWS: tuple[tuple[str, str, str], ...] = (
    ("日常業務（ファイル投入・匿名化・確認・手動修正・隔離・USB 出力）", "○", "○"),
    ("端末の電源オフ／再起動・承認済み USB の安全取り外し", "○", "○"),
    ("地元辞書の日常育成（語句の閲覧・追加・無効化・再有効化）", "○", "○"),
    ("敬称チェック誤検出の除外リスト管理・辞書 USB 持ち出し／一括取込", "—", "○"),
    ("ユーザー管理（アカウント追加・PIN 再設定・無効化）", "—", "○"),
    ("動作設定・隔離管理（検出感度・無操作ロック時間・元ファイル削除 等）", "—", "○"),
    ("操作の記録（監査ログの閲覧・改ざん検証・提出用出力）", "—", "○"),
    ("時計の点検・合わせ ／ バックアップと復元 ／ 端末保守（保守モード切替）", "—", "○"),
)

ROLE_SUMMARY_CAPTION = (
    "一般ユーザー：日常の匿名化と地元辞書の語句編集 ／ "
    "管理者：上記に加えユーザー管理・動作設定・監査ログ・辞書持出・時計合わせ・バックアップ・端末保守"
)


def render_role_comparison_html(*, highlight_role: str = "") -> str:
    """一般ユーザーと管理者の役割・権限比較テーブルを HTML で返す."""
    op_cls = "cg-role-col cg-role-col-active" if highlight_role == "operator" else "cg-role-col"
    ad_cls = "cg-role-col cg-role-col-active" if highlight_role == "admin" else "cg-role-col"
    rows_html = "".join(
        (
            "<tr>"
            f"<td>{html.escape(label)}</td>"
            f'<td class="{op_cls}">{html.escape(op_mark)}</td>'
            f'<td class="{ad_cls}">{html.escape(ad_mark)}</td>'
            "</tr>"
        )
        for label, op_mark, ad_mark in ROLE_CAPABILITY_ROWS
    )
    return (
        '<table class="cg-role-table">'
        "<thead><tr>"
        "<th>できること</th>"
        f'<th class="{op_cls}">一般ユーザー</th>'
        f'<th class="{ad_cls}">管理者</th>'
        "</tr></thead>"
        f"<tbody>{rows_html}</tbody>"
        "</table>"
        '<div class="cg-role-note">※監査ログの削除・編集は管理者を含め誰にも許可されていません。</div>'
    )


def render_operator_pill(operator_name: str, operator_role: str = "") -> str:
    """ログイン中のユーザー名と役割タグのピル HTML を返す."""
    if not operator_name:
        return ""
    if operator_role == "admin":
        role_badge = '<span class="cg-role-tag">管理者</span>'
    elif operator_role == "operator":
        role_badge = '<span class="cg-role-tag cg-role-tag-operator">一般ユーザー</span>'
    else:
        role_badge = ""
    return f'<span class="cg-user-pill">👤 {html.escape(operator_name)}{role_badge}</span>'


def render_minimal_brand(
    *,
    is_isolated: bool = True,
    operator_name: str = "",
    operator_role: str = "",
) -> str:
    """ヘッダの公式 AI CleanGate ロゴ・ユーザー表示・外部通信ステータスバッジ."""
    user_html = render_operator_pill(operator_name, operator_role)
    right_group = f'<div class="cg-topbar-right">{user_html}{render_network_badge(is_isolated)}</div>'
    return (
        '<div class="cg-min-topbar">'
        '<div class="cg-min-brand">'
        f'<div class="cg-min-brand-icon">{load_brand_mark_svg()}</div>'
        '<span class="cg-min-brand-name"><span class="cg-min-brand-ai">AI</span> CleanGate</span>'
        "</div>"
        f"{right_group}"
        "</div>"
    )


def render_auth_hero(title: str, subtitle: str = "") -> str:
    """入口認証・初期管理者セットアップ画面のヘッダ（公式アプリアイコン使用）."""
    sub_html = f'<div class="cg-auth-sub">{html.escape(subtitle)}</div>' if subtitle else ""
    return (
        '<div class="cg-auth-hero">'
        f'<div class="cg-auth-icon">{load_brand_app_icon_svg()}</div>'
        f'<div class="cg-auth-title">{html.escape(title)}</div>'
        f"{sub_html}"
        "</div>"
    )


def render_app_footer(version_label: str) -> str:
    """画面下部の控えめなバージョン・ビルド番号フッター HTML を返す."""
    return f'<div class="cg-app-footer">AI CleanGate {html.escape(version_label)}</div>'


def render_pending_owner_guard_card(
    prev_owner_name: str,
    prev_owner_id: str,
    pending_count: int,
    filenames: list[str],
) -> str:
    """別担当者ログイン時の未保存作業警告カード."""
    chips = "".join(
        f'<span class="cg-warn-chip">📄 {html.escape(name)}</span>'
        for name in filenames[:10]
    )
    extra = (
        f'<div class="cg-guard-extra">…ほか {len(filenames) - 10} 件</div>'
        if len(filenames) > 10
        else ""
    )
    return (
        '<div class="cg-guard-box">'
        f'<div class="cg-guard-title">⚠️ 前ユーザー（{html.escape(prev_owner_name)} / {html.escape(prev_owner_id)}）の未保存作業が残っています（{pending_count}件）</div>'
        '<div class="cg-guard-body">'
        "他の方の作業途中のデータは、そのまま開けません。<br>"
        "前ユーザーに引き継ぐ場合は「キャンセルしてログイン画面へ戻る」を、破棄して新しく作業を始める場合は「前ユーザーの未保存作業を破棄して新規開始」を選択してください。"
        "</div>"
        f'<div class="cg-chip-wrap cg-guard-chips">{chips}</div>'
        f"{extra}"
        "</div>"
    )


def render_status_badge(status: str) -> str:
    """状態バッジ（左: 自動チェック状態 ／ 右: 目視確認状態）をペアで返す."""
    if status == "warn":
        left = '<span class="cg-badge cg-badge-warn">⚠️ 要確認</span>'
        right = '<span class="cg-badge cg-badge-unreviewed">未確認</span>'
    elif status == "done":
        left = '<span class="cg-badge cg-badge-auto">✓ 自動チェック済</span>'
        right = '<span class="cg-badge cg-badge-done">✓ 確認済</span>'
    else:
        left = '<span class="cg-badge cg-badge-auto">✓ 自動チェック済</span>'
        right = '<span class="cg-badge cg-badge-unreviewed">未確認</span>'
    return f'<span class="cg-badge-pair">{left}{right}</span>'


def render_file_row_label(
    filename: str,
    status: str,
    conversion_summary: str = "",
    *,
    converted: bool = False,
    show_conversion: bool = False,
) -> str:
    """一覧画面の1行（状態バッジ＋ファイル名＋必要時のみ変換表示）を描画する."""
    wrap_cls = "cg-row-label cg-row-warn-bar" if status == "warn" else "cg-row-label"
    conv_html = ""
    if show_conversion:
        conv_text = conversion_summary.strip() or "入力: UTF-8 / LF（変換なし）"
        conv_cls = "cg-conv-note is-converted" if converted else "cg-conv-note"
        conv_html = f'<div class="{conv_cls}">{html.escape(conv_text)}</div>'
    return (
        f'<div class="{wrap_cls}">'
        f"{render_status_badge(status)}"
        f'<span class="cg-row-filename">{html.escape(filename)}</span>'
        "</div>"
        f"{conv_html}"
    )


def render_drop_hero() -> str:
    """初期画面のドロップ枠ヘッダ."""
    return (
        '<div class="cg-drop-hero">'
        f'<div class="cg-drop-icon">{SVG_ICONS["upload"]}</div>'
        '<div class="cg-drop-title">ファイルをここへ入れるか、下のボタンで選択</div>'
        "</div>"
    )


def render_complete_card(
    exported_count: int,
    dest_label: str,
    deleted_src: int = 0,
    *,
    title: str = "保存しました",
    show_usb_eject_hint: bool = False,
    use_app_eject_button: bool = False,
) -> str:
    """保存完了画面のメイン表示."""
    sub_html = (
        f'<div class="cg-done-sub">USB 内の元ファイル {deleted_src} 件を自動削除しました</div>'
        if deleted_src > 0
        else ""
    )
    if show_usb_eject_hint:
        eject_text = (
            "💡 USB メモリを抜くときは、下の「⏏️ USB を安全に取り外す」ボタンを押してから安全に取り外してください。"
            if use_app_eject_button
            else "💡 USB メモリを抜くときは、ファイル管理画面の取り出しアイコン（⏏️）を押してから安全に取り外してください。"
        )
        eject_html = f'<div class="cg-done-eject">{eject_text}</div>'
    else:
        eject_html = ""
    return (
        '<div class="cg-done-wrap">'
        f'<div class="cg-done-circle">{SVG_ICONS["check"]}</div>'
        f'<div class="cg-done-title">{html.escape(title)}</div>'
        f'<div class="cg-done-dest">{html.escape(dest_label)}（{exported_count}件）</div>'
        f"{sub_html}"
        f"{eject_html}"
        "</div>"
    )


def render_audit_policy_card(
    plan_description: str,
    retention_days: int,
    *,
    fallback_reason: str = "",
) -> str:
    """監査ログ保持ポリシーの読み取り専用表示カード."""
    warn_html = (
        f'<div class="cg-policy-warn">'
        f"⚠️ {html.escape(fallback_reason)}</div>"
        if fallback_reason
        else ""
    )
    return (
        '<div class="cg-policy-box">'
        f"<strong>保持ポリシー（固定設定）:</strong> {html.escape(plan_description)}"
        f"（保持期間: {int(retention_days)} 日間）"
        '<div class="cg-policy-sub">※保持期間は納品時の設定ファイルで固定されており、画面からは変更できません。</div>'
        f"{warn_html}"
        "</div>"
    )


def render_audit_verify_banner(
    *,
    ok: bool,
    total_rows: int,
    verified_rows: int,
    legacy_rows: int,
    tampered_ids: tuple[int, ...] | list[int] = (),
    checked_at: str = "",
) -> str:
    """ハッシュチェーン整合性検証結果のバナー（PASS＝緑／改ざん検知＝赤）."""
    meta = f"総件数 {int(total_rows)} 件（チェーン検証 {int(verified_rows)} 件 / 旧形式移行 {int(legacy_rows)} 件）"
    if checked_at:
        meta += f" ｜ 検証日時: {html.escape(checked_at)}"

    if ok:
        return (
            f'<div class="cg-verdict-pass">{SVG_ICONS["check"]} '
            f'<div><div>PASS：改ざん検知 0 件（記録はすべて正しく保護されています）</div>'
            f'<div class="cg-verdict-meta">{meta}</div></div></div>'
        )

    ids_text = ", ".join(str(i) for i in tampered_ids[:20])
    if len(tampered_ids) > 20:
        ids_text += f" …ほか {len(tampered_ids) - 20} 件"
    return (
        f'<div class="cg-verdict-danger">{SVG_ICONS["warn"]} '
        f'<div><div>FAIL：改ざんまたは記録の欠損を検知しました（{len(tampered_ids)} 件 / 該当 ID: {html.escape(ids_text)}）</div>'
        f'<div class="cg-verdict-meta">{meta}</div></div></div>'
    )


def render_clock_anomaly_banner(
    *,
    anomaly_kind: str,
    message: str,
    now_iso: str,
    reference_iso: str = "",
    is_admin: bool = False,
    can_resolve_by_time_check: bool = False,
) -> str:
    """オフライン時刻異常検知時の赤色警告バナー（匿名化・保存処理一時ブロック通知）."""
    kind_titles = {
        "rollback": "⚠️ 時刻異常を検知しました（時刻の巻き戻し）",
        "future_jump": "⚠️ 時刻異常を検知しました（30 日超の経過・未来飛び）",
        "release_floor": "⚠️ 時刻異常を検知しました（配布パッケージ作成日時より過去）",
    }
    title = kind_titles.get(anomaly_kind, "⚠️ 端末の時刻異常を検知しました")
    if is_admin:
        if can_resolve_by_time_check:
            action_hint = "「⚙️ 管理・保守」の「時計の点検・合わせ」タブから、スマホ等の時計と見比べて正しければ「ズレなし確認」で解除、ズレていれば時刻合わせを行ってください。"
        else:
            action_hint = "「⚙️ 管理・保守」の「時計の点検・合わせ」タブから正しい現在時刻へ合わせてください（頻繁にズレる場合は導入元の保守窓口へ電池交換を相談してください）。"
    else:
        action_hint = "管理者（または導入元の保守窓口）へ連絡し、時計の確認・調整が完了するまでお待ちください。"

    meta_parts = [f"現在の端末時刻: {html.escape(now_iso)}"]
    if reference_iso:
        meta_parts.append(f"基準時刻: {html.escape(reference_iso)}")
    meta_html = " ｜ ".join(meta_parts)

    return (
        '<div class="cg-clock-alert">'
        f'<div class="cg-clock-alert-title">{title}</div>'
        f"<div>{html.escape(message)}</div>"
        f'<div class="cg-clock-alert-meta">{meta_html}<br>{html.escape(action_hint)}</div>'
        "</div>"
    )


def render_clock_reminder_banner(
    *,
    days_since: int | None,
    last_check_iso: str = "",
) -> str:
    """30 日定期時刻点検リマインド（管理者ログイン時の控えめな通知バー）."""
    elapsed_str = f"前回確認から {int(days_since)} 日経過しています。" if days_since is not None else ""
    last_str = f"（最終点検・校正: {html.escape(last_check_iso)}）" if last_check_iso else "（定期点検未実施）"
    return (
        '<div class="cg-clock-remind">'
        f"🕒 定期時刻点検のお知らせ：{html.escape(elapsed_str)}"
        f"スマートフォン等と端末時計を見比べ、ズレがないか確認してください。{last_str}"
        "</div>"
    )


def _format_jst_human(iso_str: str) -> str:
    """ISO 8601 文字列を平易な日本語日時（YYYY年MM月DD日 HH:MM:SS）へ整形する."""
    raw = str(iso_str or "").strip()
    if not raw:
        return ""
    try:
        dt = datetime.fromisoformat(raw)
        return dt.strftime("%Y年%m月%d日 %H:%M:%S")
    except ValueError:
        return raw


def render_clock_status_card(
    *,
    status_ok: bool,
    now_iso: str,
    trusted_latest_iso: str = "",
    last_check_iso: str = "",
    last_check_action: str = "",
    release_floor_text: str = "",
    helper_available: bool = False,
    helper_message: str = "",
) -> str:
    """設定モーダル「時計の点検・合わせ」タブ用の状態サマリーカード.

    正常時は平易な 3 行（状態・現在時刻・最終点検日）のみを表示し、
    異常時のみ診断に必要な技術詳細（基準時刻・リリース下限・OS校正ヘルパー）を展開表示する。
    """
    cls = "cg-clock-card" if status_ok else "cg-clock-card is-anomaly"
    verdict = (
        '<span class="cg-status-ok">● 正常（ブロックなし）</span>'
        if status_ok
        else '<span class="cg-status-danger">⚠️ 時刻異常検知中（業務処理一時停止）</span>'
    )
    now_display = html.escape(_format_jst_human(now_iso))
    if last_check_iso:
        act_label = "時刻合わせ" if last_check_action == "TIME_ADJUST" else "定期点検"
        last_chk_display = f"{html.escape(_format_jst_human(last_check_iso))}（{act_label}）"
    else:
        last_chk_display = "未実施（初回点検をおすすめします）"

    tech_html = ""
    if not status_ok:
        ref_display = html.escape(_format_jst_human(trusted_latest_iso)) if trusted_latest_iso else "記録なし"
        floor_display = html.escape(release_floor_text) if release_floor_text else "参照対象なし"
        helper_cls = "cg-clock-helper is-ok" if helper_available else "cg-clock-helper is-warn"
        tech_html = (
            f"<div><strong>直前の信頼基準時刻：</strong>{ref_display}</div>"
            f"<div><strong>リリース下限日時：</strong>{floor_display}</div>"
            f'<div class="{helper_cls}">'
            f"<strong>OS 時刻校正ヘルパー：</strong>{html.escape(helper_message)}</div>"
        )

    return (
        f'<div class="{cls}">'
        f"<div><strong>時計の状態：</strong>{verdict}</div>"
        f"<div><strong>現在の端末時刻：</strong>{now_display}</div>"
        f"<div><strong>最終点検・合わせ日時：</strong>{last_chk_display}</div>"
        f"{tech_html}"
        "</div>"
    )


def render_sensitive_export_warning(title: str, body: str) -> str:
    """育成辞書持ち出し・BCP パスフレーズ保管用の注意喚起ボックス（XSS 安全）."""
    return (
        '<div class="cg-secret-warn">'
        f"<div>⚠️ {html.escape(title)}</div>"
        f'<div class="cg-secret-warn-body">{html.escape(body)}</div>'
        "</div>"
    )


def render_bcp_inspect_card(
    *,
    archive_name: str,
    created_at: str,
    created_by: str,
    audit_rows: int,
    dict_terms: int,
    users_count: int,
    archive_sha256: str,
    plan_policy_notice: str = "",
) -> str:
    """BCP バックアップ事前検証（①〜④）PASS 時のプレビューカード."""
    policy_html = (
        f'<div class="cg-bcp-notice">⚠️ {html.escape(plan_policy_notice)}</div>'
        if plan_policy_notice
        else ""
    )
    return (
        '<div class="cg-bcp-card">'
        f'<div class="cg-bcp-title">✓ 整合性検証 PASS（改ざん 0 件）：{html.escape(archive_name)}</div>'
        f"<div>作成日時：{html.escape(created_at)} ｜ 作成管理者：{html.escape(created_by)}</div>"
        f"<div>収録件数：監査ログ {int(audit_rows)} 件 ／ 育成辞書 {int(dict_terms)} 語 ／ ユーザー {int(users_count)} 名</div>"
        f'<div class="cg-bcp-hash">SHA-256: <code>{html.escape(archive_sha256[:24])}…</code></div>'
        f"{policy_html}"
        "</div>"
    )
