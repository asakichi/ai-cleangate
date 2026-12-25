"""AI CleanGate モダン UI コンポーネント（完全オフライン対応：インライン SVG + CSS）."""

from __future__ import annotations

import html
import re
from typing import Any

# エンティティ種別ごとのハイライト配色（背景色・文字色・表示ラベル）
ENTITY_STYLES: dict[str, tuple[str, str, str]] = {
    "PERSON": ("#DBEAFE", "#1E40AF", "氏名"),
    "JP_PHONE": ("#F3E8FF", "#6B21A8", "電話"),
    "EMAIL_ADDRESS": ("#FCE7F3", "#9D174D", "メール"),
    "JP_POSTAL_CODE": ("#FEF3C7", "#92400E", "〒"),
    "JP_ADDRESS": ("#FFEDD5", "#9A3412", "住所"),
    "JP_MY_NUMBER": ("#FEE2E2", "#991B1B", "個人番号"),
    "JP_DATE": ("#E0F2FE", "#075985", "日付"),
    "LOCAL_FACILITY": ("#FEF9C3", "#854D0E", "施設"),
    "LOCAL_ORG": ("#ECFCCB", "#3F6212", "団体"),
    "LOCAL_AREA": ("#DCFCE7", "#166534", "地域"),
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

MODERN_CSS = """
<style>
/* ===== Base Typography & Layout ===== */
.stApp {
    background-color: #F8FAFC;
    color: #0F172A;
}
.block-container {
    padding-top: 3.2rem !important;
    padding-bottom: 2.5rem !important;
    max-width: 1280px !important;
}
[data-testid="stDeployButton"] {
    display: none !important;
}
html, body, [class*="css"] {
    font-family: "Noto Sans CJK JP", "Ubuntu", "Hiragino Kaku Gothic ProN", "Meiryo", sans-serif;
    font-size: 17px;
    color: #0F172A;
}

/* ===== Header Bar ===== */
.cg-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    background: linear-gradient(135deg, #0F172A 0%, #1E293B 100%);
    color: #F8FAFC;
    padding: 16px 24px;
    border-radius: 16px;
    margin-bottom: 18px;
    box-shadow: 0 4px 14px rgba(15, 23, 42, 0.12);
}
.cg-brand {
    display: flex;
    align-items: center;
    gap: 12px;
}
.cg-brand-icon {
    width: 44px;
    height: 44px;
    border-radius: 12px;
    background: linear-gradient(135deg, #3B82F6 0%, #2563EB 100%);
    display: flex;
    align-items: center;
    justify-content: center;
    color: #FFFFFF;
}
.cg-brand-title {
    font-size: 1.45rem;
    font-weight: 800;
    letter-spacing: 0.02em;
    line-height: 1.2;
}
.cg-brand-sub {
    font-size: 0.82rem;
    color: #94A3B8;
    margin-top: 2px;
}
.cg-header-badges {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
}
.cg-pill-safe {
    background: rgba(16, 185, 129, 0.18);
    border: 1px solid rgba(52, 211, 153, 0.45);
    color: #6EE7B7;
    padding: 5px 12px;
    border-radius: 999px;
    font-size: 0.82rem;
    font-weight: 700;
}
.cg-pill-ver {
    background: rgba(148, 163, 184, 0.16);
    border: 1px solid rgba(148, 163, 184, 0.35);
    color: #CBD5E1;
    padding: 5px 11px;
    border-radius: 999px;
    font-size: 0.76rem;
    font-family: monospace;
}

/* ===== Visual 4-Step Stepper ===== */
.cg-stepper {
    display: flex;
    align-items: stretch;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 10px;
}
.cg-step-card {
    flex: 1;
    border-radius: 14px;
    padding: 14px 16px;
    border: 2px solid #E2E8F0;
    background: #FFFFFF;
    transition: all 0.2s ease;
    position: relative;
}
.cg-step-card.is-done {
    border-color: #6EE7B7;
    background: #ECFDF5;
}
.cg-step-card.is-recommended {
    border-color: #2563EB;
    background: #EFF6FF;
    box-shadow: 0 0 0 4px rgba(37, 99, 235, 0.14);
}
.cg-step-card.is-viewing {
    border-width: 3px;
}
.cg-step-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 8px;
}
.cg-step-num {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 0.82rem;
    font-weight: 800;
    padding: 3px 10px;
    border-radius: 999px;
    background: #E2E8F0;
    color: #334155;
}
.is-done .cg-step-num {
    background: #10B981;
    color: #FFFFFF;
}
.is-recommended .cg-step-num {
    background: #2563EB;
    color: #FFFFFF;
}
.cg-step-count {
    font-size: 0.9rem;
    font-weight: 800;
    color: #0F172A;
    background: #F1F5F9;
    padding: 2px 10px;
    border-radius: 999px;
}
.is-recommended .cg-step-count {
    background: #DBEAFE;
    color: #1D4ED8;
}
.is-done .cg-step-count {
    background: #D1FAE5;
    color: #047857;
}
.cg-step-body {
    display: flex;
    align-items: center;
    gap: 10px;
}
.cg-step-icon {
    width: 40px;
    height: 40px;
    border-radius: 10px;
    display: flex;
    align-items: center;
    justify-content: center;
    background: #F1F5F9;
    color: #475569;
    flex-shrink: 0;
}
.is-recommended .cg-step-icon {
    background: #2563EB;
    color: #FFFFFF;
}
.is-done .cg-step-icon {
    background: #10B981;
    color: #FFFFFF;
}
.cg-step-title {
    font-size: 1.08rem;
    font-weight: 800;
    color: #0F172A;
    line-height: 1.25;
}
.cg-step-hint {
    font-size: 0.82rem;
    color: #475569;
    margin-top: 2px;
}
.is-recommended .cg-step-hint {
    color: #1D4ED8;
    font-weight: 700;
}
.cg-step-arrow {
    display: flex;
    align-items: center;
    color: #94A3B8;
    padding: 0 2px;
}

/* ===== Next Action Banner ===== */
.cg-action-banner {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 14px 20px;
    border-radius: 12px;
    margin: 12px 0 18px 0;
    font-weight: 700;
    font-size: 1.06rem;
}
.cg-banner-next {
    background: #EFF6FF;
    border: 2px solid #93C5FD;
    color: #1E3A8A;
}
.cg-banner-ok {
    background: #ECFDF5;
    border: 2px solid #6EE7B7;
    color: #065F46;
}
.cg-banner-warn {
    background: #FFFBEB;
    border: 2px solid #FCD34D;
    color: #92400E;
}

/* ===== Visual Flow Strip inside Workspace ===== */
.cg-flow-strip {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 14px;
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
    padding: 14px 18px;
    margin: 10px 0 18px 0;
    flex-wrap: wrap;
}
.cg-flow-node {
    display: flex;
    align-items: center;
    gap: 8px;
    background: #FFFFFF;
    border: 1.5px solid #CBD5E1;
    border-radius: 10px;
    padding: 8px 14px;
    font-weight: 700;
    font-size: 0.96rem;
    color: #0F172A;
}
.cg-flow-node.accent {
    border-color: #3B82F6;
    background: #EFF6FF;
    color: #1D4ED8;
}
.cg-flow-node.success {
    border-color: #10B981;
    background: #ECFDF5;
    color: #047857;
}

/* ===== Status & Result Cards ===== */
.cg-usb-card {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 16px 20px;
    border-radius: 14px;
    margin: 12px 0;
}
.cg-usb-connected {
    background: #ECFDF5;
    border: 2px solid #6EE7B7;
    color: #065F46;
}
.cg-usb-waiting {
    background: #F1F5F9;
    border: 2px dashed #94A3B8;
    color: #334155;
}
.cg-chip-wrap {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin: 10px 0;
}
.cg-file-chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: #FFFFFF;
    border: 1.5px solid #CBD5E1;
    border-radius: 999px;
    padding: 5px 14px;
    font-size: 0.92rem;
    font-weight: 700;
    color: #1E293B;
}
.cg-warn-chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: #FEF2F2;
    border: 1.5px solid #FCA5A5;
    border-radius: 999px;
    padding: 5px 14px;
    font-size: 0.92rem;
    font-weight: 700;
    color: #991B1B;
}

/* ===== Highlighted Original Preview Box ===== */
.cg-preview-box {
    background: #FFFFFF;
    border: 1.5px solid #CBD5E1;
    border-radius: 10px;
    padding: 14px 16px;
    height: 400px;
    overflow-y: auto;
    white-space: pre-wrap;
    word-break: break-word;
    font-size: 1.02rem;
    line-height: 1.75;
    color: #0F172A;
}
.cg-hl {
    padding: 2px 6px;
    border-radius: 6px;
    font-weight: 700;
    margin: 0 1px;
}
.cg-hl-tag {
    font-size: 0.72rem;
    font-weight: 800;
    opacity: 0.85;
    margin-left: 4px;
}
.cg-hl-danger {
    background: #FEE2E2;
    color: #991B1B;
    border: 1.5px solid #EF4444;
    padding: 2px 6px;
    border-radius: 6px;
    font-weight: 800;
    margin: 0 1px;
}
.cg-hl-masked {
    background: #ECFDF5;
    color: #047857;
    border: 1px solid #A7F3D0;
    padding: 1px 6px;
    border-radius: 6px;
    font-weight: 700;
    font-family: monospace;
    font-size: 0.94em;
}

/* ===== Recheck Verdict Card ===== */
.cg-verdict-pass {
    display: flex;
    align-items: center;
    gap: 12px;
    background: #ECFDF5;
    border: 2px solid #10B981;
    border-radius: 12px;
    padding: 14px 18px;
    color: #065F46;
    font-weight: 800;
    font-size: 1.05rem;
    margin: 12px 0;
}
.cg-verdict-warn {
    display: flex;
    align-items: center;
    gap: 12px;
    background: #FFFBEB;
    border: 2px solid #F59E0B;
    border-radius: 12px;
    padding: 14px 18px;
    color: #92400E;
    font-weight: 800;
    font-size: 1.05rem;
    margin: 12px 0;
}

/* ===== Complete Hero Card ===== */
.cg-complete-hero {
    text-align: center;
    background: linear-gradient(180deg, #ECFDF5 0%, #FFFFFF 100%);
    border: 2px solid #10B981;
    border-radius: 16px;
    padding: 28px 20px;
    margin: 14px 0;
}
.cg-complete-title {
    font-size: 1.4rem;
    font-weight: 800;
    color: #065F46;
    margin-top: 8px;
}
.cg-complete-sub {
    font-size: 1.0rem;
    color: #047857;
    margin-top: 6px;
}

/* ===== Streamlit Widget Overrides ===== */
.stButton > button {
    border-radius: 10px !important;
    font-size: 1.04rem !important;
    font-weight: 700 !important;
    padding: 0.6rem 1.2rem !important;
    transition: transform 0.08s ease, box-shadow 0.15s ease !important;
}
.stButton > button:hover {
    transform: translateY(-1px);
    box-shadow: 0 4px 10px rgba(15, 23, 42, 0.08);
}
textarea {
    font-size: 1.02rem !important;
    line-height: 1.7 !important;
    border-radius: 10px !important;
    background-color: #FFFFFF !important;
    color: #0F172A !important;
}
div[data-testid="stVerticalBlockBorderWrapper"] {
    background: #FFFFFF !important;
    border-radius: 16px !important;
    border: 1.5px solid #E2E8F0 !important;
    box-shadow: 0 2px 12px rgba(15, 23, 42, 0.04) !important;
    padding: 8px !important;
}
</style>
"""


def render_header(version: str, build_ts: str, engine_mode: str) -> str:
    return f"""
    <div class="cg-header">
      <div class="cg-brand">
        <div class="cg-brand-icon">{SVG_ICONS["shield"]}</div>
        <div>
          <div class="cg-brand-title">AI CleanGate</div>
          <div class="cg-brand-sub">オフライン個人情報 匿名化ゲートウェイ</div>
        </div>
      </div>
      <div class="cg-header-badges">
        <span class="cg-pill-safe">● 外部通信 遮断中</span>
        <span class="cg-pill-ver">{html.escape(version)} ｜ {html.escape(build_ts)}</span>
      </div>
    </div>
    """


def render_stepper(
    *,
    active_step: int,
    recommended_step: int,
    raw_count: int,
    pending_count: int,
    clean_count: int,
    just_completed: bool = False,
) -> str:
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


def render_highlighted_original(text: str, matches: list[dict[str, Any]]) -> str:
    """原文の検出箇所をカテゴリ別の色付きハイライト HTML に変換する（XSS 安全）."""
    if not text:
        return '<div class="cg-preview-box">(空)</div>'

    ordered = sorted(matches, key=lambda m: int(m.get("start", 0)))
    chunks: list[str] = []
    cursor = 0
    text_len = len(text)

    for m in ordered:
        start = max(0, min(text_len, int(m.get("start", 0))))
        end = max(start, min(text_len, int(m.get("end", start))))
        if start < cursor or end <= start:
            continue

        if start > cursor:
            chunks.append(html.escape(text[cursor:start]))

        ent = str(m.get("entity_type", "PII"))
        bg, fg, label = ENTITY_STYLES.get(ent, ("#E2E8F0", "#1E293B", ent))
        snippet = html.escape(text[start:end])
        chunks.append(
            f'<mark class="cg-hl" style="background:{bg};color:{fg};">'
            f'{snippet}<span class="cg-hl-tag">{html.escape(label)}</span></mark>'
        )
        cursor = end

    if cursor < text_len:
        chunks.append(html.escape(text[cursor:]))

    return f'<div class="cg-preview-box">{"".join(chunks)}</div>'


_MASK_TAG_RE = re.compile(r"\[[A-Z0-9_]+_\d{3}\]")


def render_highlighted_anonymized(text: str, warnings: list[Any]) -> str:
    """匿名化後テキストのマスク済みタグを緑系、残存疑い箇所を赤色で強調表示する（XSS 安全）."""
    if not text:
        return '<div class="cg-preview-box">(空)</div>'

    # 警告スパンを重複排除して整列（赤強調を最優先）
    spans: list[tuple[int, int, str, str]] = []
    for w in sorted(warnings, key=lambda x: (int(getattr(x, "start", 0)), -int(getattr(x, "end", 0)))):
        s = max(0, min(len(text), int(getattr(w, "start", 0))))
        e = max(s, min(len(text), int(getattr(w, "end", s))))
        if e <= s:
            continue
        if spans and s < spans[-1][1]:
            continue
        spans.append((s, e, "danger", str(getattr(w, "rule_name", "WARN"))))

    # マスク済みタグ [XXX_001] は警告スパンと重ならない部分のみ緑バッジ化
    all_spans = list(spans)
    for m in _MASK_TAG_RE.finditer(text):
        s, e = m.start(), m.end()
        if any(not (e <= ws or s >= we) for ws, we, _, _ in spans):
            continue
        all_spans.append((s, e, "masked", ""))

    all_spans.sort(key=lambda x: x[0])

    chunks: list[str] = []
    cursor = 0
    for s, e, kind, label in all_spans:
        if s < cursor:
            continue
        if s > cursor:
            chunks.append(html.escape(text[cursor:s]))
        snippet = html.escape(text[s:e])
        if kind == "danger":
            chunks.append(
                f'<mark class="cg-hl-danger">⚠️ {snippet}'
                f'<span class="cg-hl-tag">要確認</span></mark>'
            )
        else:
            chunks.append(f'<span class="cg-hl-masked">{snippet}</span>')
        cursor = e

    if cursor < len(text):
        chunks.append(html.escape(text[cursor:]))

    return f'<div class="cg-preview-box">{"".join(chunks)}</div>'


def render_legend_chips(entity_counts: dict[str, int]) -> str:
    """検出されたエンティティ種別のカラー凡例チップを描画する."""
    if not entity_counts:
        return ""
    chips: list[str] = ['<div class="cg-chip-wrap">']
    for ent, cnt in entity_counts.items():
        bg, fg, label = ENTITY_STYLES.get(ent, ("#E2E8F0", "#1E293B", ent))
        chips.append(
            f'<span style="background:{bg};color:{fg};border-radius:999px;'
            f'padding:4px 12px;font-size:0.86rem;font-weight:800;">'
            f"{html.escape(label)} × {cnt}</span>"
        )
    chips.append("</div>")
    return "".join(chips)


# ==============================================================================
# 極限シンプル UI スタイル・コンポーネント (v0.5+)
# ==============================================================================
MINIMAL_CSS = """
<style>
/* ===== Base Layout & Chrome Hiding ===== */
.stApp {
    background-color: #F8FAFC;
    color: #0F172A;
}
[data-testid="stHeader"],
[data-testid="stToolbar"],
[data-testid="stDeployButton"],
[data-testid="collapsedControl"],
footer {
    display: none !important;
}
.block-container {
    padding-top: 1.4rem !important;
    padding-bottom: 2.5rem !important;
    max-width: 820px !important;
}
html, body, [class*="css"] {
    font-family: "Noto Sans CJK JP", "Yu Gothic UI", "Meiryo", "Ubuntu", sans-serif;
    font-size: 16px;
    color: #0F172A;
}

/* ===== Minimal Top Bar ===== */
.cg-min-topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
    padding: 4px 0;
}
.cg-min-brand {
    display: flex;
    align-items: center;
    gap: 10px;
}
.cg-min-brand-icon {
    width: 34px;
    height: 34px;
    border-radius: 9px;
    background: #2563EB;
    color: #FFFFFF;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
}
.cg-min-brand-icon svg {
    width: 20px;
    height: 20px;
}
.cg-min-brand-name {
    font-size: 1.25rem;
    font-weight: 800;
    color: #0F172A;
    letter-spacing: -0.01em;
}
.cg-net-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 5px 13px;
    border-radius: 999px;
    font-size: 0.86rem;
    font-weight: 800;
    white-space: nowrap;
}
.cg-net-pill-safe {
    background: #ECFDF5;
    border: 1.5px solid #6EE7B7;
    color: #047857;
}
.cg-net-pill-danger {
    background: #FEF2F2;
    border: 1.5px solid #EF4444;
    color: #DC2626;
}
.cg-net-alert {
    background: #FEF2F2;
    border: 2px solid #EF4444;
    color: #DC2626;
    border-radius: 12px;
    padding: 12px 16px;
    font-size: 0.94rem;
    font-weight: 800;
    line-height: 1.55;
    margin: -18px 0 22px 0;
}
.cg-net-alert-sub {
    font-size: 0.82rem;
    font-weight: 600;
    color: #991B1B;
    margin-top: 4px;
}
.cg-min-divider {
    border: none;
    border-top: 1px solid #E2E8F0;
    margin: 8px 0 30px 0;
}

/* ===== Dropzone Hero ===== */
.cg-drop-hero {
    text-align: center;
    padding: 22px 16px 8px 16px;
}
.cg-drop-icon {
    width: 68px;
    height: 68px;
    border-radius: 18px;
    background: #EFF6FF;
    color: #2563EB;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    margin-bottom: 14px;
}
.cg-drop-title {
    font-size: 1.45rem;
    font-weight: 800;
    color: #0F172A;
    margin-bottom: 4px;
}
.cg-ext-hint {
    text-align: center;
    font-size: 0.84rem;
    color: #94A3B8;
    letter-spacing: 0.05em;
    margin-top: 10px;
    padding-bottom: 12px;
}

/* File uploader polish */
[data-testid="stFileUploader"] {
    padding: 4px 12px;
}
[data-testid="stFileUploaderDropzone"] {
    background: #F8FAFC !important;
    border: 2px dashed #CBD5E1 !important;
    border-radius: 16px !important;
    padding: 28px 20px !important;
    transition: border-color 0.15s ease, background-color 0.15s ease !important;
}
[data-testid="stFileUploaderDropzone"]:hover {
    border-color: #2563EB !important;
    background: #EFF6FF !important;
}
[data-testid="stFileUploaderDropzoneInstructions"] small {
    display: none !important;
}

/* ===== File List Row ===== */
.cg-row-label {
    display: flex;
    align-items: center;
    gap: 12px;
    min-height: 40px;
    flex-wrap: wrap;
}
.cg-row-filename {
    font-size: 1.02rem;
    font-weight: 700;
    color: #0F172A;
    word-break: break-all;
}
.cg-badge {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 4px 12px;
    border-radius: 999px;
    font-size: 0.82rem;
    font-weight: 800;
    white-space: nowrap;
}
.cg-badge-warn {
    background: #FEF3C7;
    color: #92400E;
    border: 1px solid #FCD34D;
}
.cg-badge-auto {
    background: #ECFDF5;
    color: #065F46;
}
.cg-badge-done {
    background: #D1FAE5;
    color: #064E3B;
}
.cg-row-warn-bar {
    border-left: 4px solid #F59E0B;
    padding-left: 12px;
}
.cg-conv-note {
    font-size: 0.76rem;
    color: #64748B;
    margin-top: 3px;
    padding-left: 2px;
}
.cg-conv-note.is-converted {
    color: #1D4ED8;
    font-weight: 600;
}

/* ===== Guides & Notices ===== */
.cg-guide-warn {
    text-align: center;
    font-size: 0.94rem;
    font-weight: 700;
    color: #92400E;
    margin: 6px 0 10px 0;
}
.cg-dest-note {
    text-align: center;
    font-size: 0.86rem;
    color: #64748B;
    margin-top: 6px;
}
.cg-error-strip {
    background: #FEF2F2;
    border: 1px solid #FECACA;
    color: #991B1B;
    border-radius: 12px;
    padding: 10px 14px;
    font-size: 0.9rem;
    font-weight: 600;
    margin-bottom: 14px;
}

/* ===== Complete Card ===== */
.cg-done-wrap {
    text-align: center;
    padding: 28px 16px 18px 16px;
}
.cg-done-circle {
    width: 72px;
    height: 72px;
    border-radius: 50%;
    background: #D1FAE5;
    color: #059669;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    margin-bottom: 14px;
}
.cg-done-circle svg {
    width: 36px;
    height: 36px;
}
.cg-done-title {
    font-size: 1.55rem;
    font-weight: 800;
    color: #0F172A;
    margin-bottom: 10px;
}
.cg-done-dest {
    display: inline-block;
    background: #F1F5F9;
    color: #475569;
    padding: 6px 18px;
    border-radius: 999px;
    font-size: 0.92rem;
    font-weight: 700;
}
.cg-done-sub {
    font-size: 0.86rem;
    color: #64748B;
    margin-top: 10px;
}

/* ===== Auth / Operator / Guard Cards ===== */
.cg-user-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 5px 12px;
    border-radius: 999px;
    background: #F1F5F9;
    border: 1px solid #CBD5E1;
    color: #0F172A;
    font-size: 0.84rem;
    font-weight: 700;
    white-space: nowrap;
}
.cg-role-tag {
    display: inline-block;
    padding: 1px 7px;
    border-radius: 999px;
    font-size: 0.72rem;
    font-weight: 800;
    background: #DBEAFE;
    color: #1D4ED8;
}
.cg-auth-hero {
    text-align: center;
    padding: 14px 12px 6px 12px;
}
.cg-auth-icon {
    width: 58px;
    height: 58px;
    border-radius: 16px;
    background: #EFF6FF;
    color: #2563EB;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    margin-bottom: 10px;
}
.cg-auth-title {
    font-size: 1.35rem;
    font-weight: 800;
    color: #0F172A;
    margin-bottom: 4px;
}
.cg-auth-sub {
    font-size: 0.9rem;
    color: #475569;
    margin-bottom: 8px;
}
.cg-guard-box {
    background: #FFFBEB;
    border: 2px solid #F59E0B;
    border-radius: 14px;
    padding: 16px 18px;
    color: #92400E;
    margin-bottom: 14px;
}
.cg-guard-title {
    font-size: 1.08rem;
    font-weight: 800;
    margin-bottom: 6px;
}
.cg-guard-body {
    font-size: 0.92rem;
    line-height: 1.6;
}

/* ===== Shared Highlight / Modal Styles ===== */
.cg-chip-wrap {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin: 8px 0 12px 0;
}
.cg-file-chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 999px;
    padding: 4px 12px;
    font-size: 0.86rem;
    font-weight: 700;
    color: #1E293B;
}
.cg-warn-chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: #FEF2F2;
    border: 1px solid #FCA5A5;
    border-radius: 999px;
    padding: 4px 12px;
    font-size: 0.86rem;
    font-weight: 700;
    color: #991B1B;
}
.cg-preview-box {
    background: #F8FAFC;
    border: 1px solid #CBD5E1;
    border-radius: 12px;
    padding: 14px 16px;
    height: 360px;
    overflow-y: auto;
    white-space: pre-wrap;
    word-break: break-word;
    font-size: 0.96rem;
    line-height: 1.8;
    color: #0F172A;
}
.cg-hl {
    padding: 2px 6px;
    border-radius: 5px;
    font-weight: 700;
    margin: 0 1px;
}
.cg-hl-tag {
    font-size: 0.7rem;
    font-weight: 800;
    opacity: 0.85;
    margin-left: 4px;
}
.cg-hl-danger {
    background: #FEE2E2;
    color: #991B1B;
    border: 1.5px solid #EF4444;
    padding: 2px 6px;
    border-radius: 5px;
    font-weight: 800;
    margin: 0 1px;
}
.cg-hl-masked {
    background: #E2E8F0;
    color: #334155;
    padding: 1px 6px;
    border-radius: 5px;
    font-weight: 700;
    font-family: Consolas, monospace;
    font-size: 0.9em;
}
.cg-verdict-pass {
    display: flex;
    align-items: center;
    gap: 10px;
    background: #ECFDF5;
    border: 1px solid #6EE7B7;
    border-radius: 10px;
    padding: 10px 14px;
    color: #065F46;
    font-weight: 700;
    font-size: 0.92rem;
    margin: 12px 0;
}
.cg-verdict-warn {
    display: flex;
    align-items: center;
    gap: 10px;
    background: #FEF3C7;
    border: 1px solid #FCD34D;
    border-radius: 10px;
    padding: 10px 14px;
    color: #92400E;
    font-weight: 700;
    font-size: 0.92rem;
    margin: 12px 0;
}
.cg-verdict-danger {
    display: flex;
    align-items: flex-start;
    gap: 10px;
    background: #FEF2F2;
    border: 1.5px solid #EF4444;
    border-radius: 10px;
    padding: 11px 14px;
    color: #991B1B;
    font-weight: 700;
    font-size: 0.92rem;
    margin: 12px 0;
}
.cg-policy-box {
    background: #F8FAFC;
    border: 1px solid #CBD5E1;
    border-radius: 10px;
    padding: 10px 14px;
    color: #1E293B;
    font-size: 0.88rem;
    margin: 6px 0 12px 0;
}
.cg-policy-sub {
    color: #64748B;
    font-size: 0.8rem;
    margin-top: 3px;
}
.cg-clock-alert {
    background: #FEF2F2;
    border: 2px solid #EF4444;
    color: #991B1B;
    border-radius: 14px;
    padding: 14px 18px;
    font-size: 0.94rem;
    font-weight: 700;
    line-height: 1.6;
    margin: 0 0 18px 0;
}
.cg-clock-alert-title {
    font-size: 1.04rem;
    font-weight: 800;
    color: #DC2626;
    margin-bottom: 4px;
}
.cg-clock-alert-meta {
    font-size: 0.82rem;
    font-weight: 600;
    color: #7F1D1D;
    margin-top: 6px;
}
.cg-clock-remind {
    background: #FFFBEB;
    border: 1px solid #FCD34D;
    color: #92400E;
    border-radius: 12px;
    padding: 10px 14px;
    font-size: 0.88rem;
    font-weight: 700;
    line-height: 1.5;
    margin: 0 0 16px 0;
}
.cg-clock-card {
    background: #F8FAFC;
    border: 1px solid #CBD5E1;
    border-radius: 12px;
    padding: 12px 16px;
    font-size: 0.88rem;
    color: #0F172A;
    line-height: 1.7;
    margin: 6px 0 14px 0;
}
.cg-clock-card.is-anomaly {
    background: #FEF2F2;
    border-color: #FCA5A5;
}
.cg-secret-warn {
    background: #FFFBEB;
    border: 1.5px solid #F59E0B;
    color: #92400E;
    border-radius: 12px;
    padding: 11px 14px;
    font-size: 0.86rem;
    font-weight: 700;
    line-height: 1.6;
    margin: 6px 0 12px 0;
}
.cg-bcp-card {
    background: #ECFDF5;
    border: 1.5px solid #10B981;
    color: #065F46;
    border-radius: 12px;
    padding: 12px 16px;
    font-size: 0.86rem;
    line-height: 1.7;
    margin: 8px 0 12px 0;
}

/* ===== Widget Polish ===== */
div[data-testid="stVerticalBlockBorderWrapper"] {
    background: #FFFFFF !important;
    border-radius: 20px !important;
    border: 1px solid #E2E8F0 !important;
    box-shadow: 0 6px 24px rgba(15, 23, 42, 0.04) !important;
    padding: 14px 18px !important;
}
.stButton > button,
.stDownloadButton > button {
    border-radius: 11px !important;
    font-size: 0.98rem !important;
    font-weight: 700 !important;
    padding: 0.55rem 1.1rem !important;
    transition: transform 0.08s ease, box-shadow 0.15s ease !important;
}
.stButton > button[kind="primary"] {
    background-color: #2563EB !important;
    border-color: #2563EB !important;
    color: #FFFFFF !important;
}
.stButton > button[kind="primary"]:hover {
    background-color: #1D4ED8 !important;
    border-color: #1D4ED8 !important;
}
.stButton > button:disabled {
    background-color: #CBD5E1 !important;
    border-color: #CBD5E1 !important;
    color: #64748B !important;
    opacity: 1 !important;
}
textarea {
    font-size: 0.96rem !important;
    line-height: 1.75 !important;
    border-radius: 12px !important;
    background-color: #FFFFFF !important;
    color: #0F172A !important;
}
</style>
"""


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
        "個人情報を含むファイルを処理する前に、管理者へ通信遮断の確認を依頼してください。"
        f"{detail_html}"
        "</div>"
    )


def render_minimal_brand(
    *,
    is_isolated: bool = True,
    operator_name: str = "",
    operator_role: str = "",
) -> str:
    """ヘッダのブランド表示・担当者表示・外部通信ステータスバッジ."""
    user_html = ""
    if operator_name:
        role_badge = (
            '<span class="cg-role-tag">管理者</span>'
            if operator_role == "admin"
            else ""
        )
        user_html = (
            f'<span class="cg-user-pill">👤 {html.escape(operator_name)}{role_badge}</span>'
        )
    right_group = f'<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">{user_html}{render_network_badge(is_isolated)}</div>'
    return (
        '<div class="cg-min-topbar">'
        '<div class="cg-min-brand">'
        f'<div class="cg-min-brand-icon">{SVG_ICONS["shield"]}</div>'
        '<span class="cg-min-brand-name">AI CleanGate</span>'
        "</div>"
        f"{right_group}"
        "</div>"
    )


def render_auth_hero(title: str, subtitle: str) -> str:
    """入口認証・初期管理者セットアップ画面のヘッダ."""
    return (
        '<div class="cg-auth-hero">'
        f'<div class="cg-auth-icon">{SVG_ICONS["shield"]}</div>'
        f'<div class="cg-auth-title">{html.escape(title)}</div>'
        f'<div class="cg-auth-sub">{html.escape(subtitle)}</div>'
        "</div>"
    )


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
        f'<div style="font-size:0.82rem;margin-top:4px;">…ほか {len(filenames) - 10} 件</div>'
        if len(filenames) > 10
        else ""
    )
    return (
        '<div class="cg-guard-box">'
        f'<div class="cg-guard-title">⚠️ 前担当者（{html.escape(prev_owner_name)} / {html.escape(prev_owner_id)}）の未保存作業が残っています（{pending_count}件）</div>'
        '<div class="cg-guard-body">'
        "他の方の作業途中のデータは、そのまま開けません。<br>"
        "前担当者に引き継ぐ場合は「キャンセルしてロックへ戻る」を、破棄して新しく作業を始める場合は「破棄して新規開始」を選択してください。"
        "</div>"
        f'<div class="cg-chip-wrap" style="margin-top:10px;">{chips}</div>'
        f"{extra}"
        "</div>"
    )


def render_status_badge(status: str) -> str:
    """状態バッジ（warn / auto / done）を返す."""
    if status == "warn":
        return '<span class="cg-badge cg-badge-warn">⚠️ 要確認</span>'
    if status == "done":
        return '<span class="cg-badge cg-badge-done">✓ 確認済</span>'
    return '<span class="cg-badge cg-badge-auto">✓ 自動チェック済</span>'


def render_file_row_label(
    filename: str,
    status: str,
    conversion_summary: str = "",
    *,
    converted: bool = False,
) -> str:
    """一覧画面の1行（状態バッジ＋ファイル名＋控えめな文字コード・改行変換表示）を描画する."""
    wrap_cls = "cg-row-label cg-row-warn-bar" if status == "warn" else "cg-row-label"
    conv_text = conversion_summary.strip() or "入力: UTF-8 / LF（変換なし）"
    conv_cls = "cg-conv-note is-converted" if converted else "cg-conv-note"
    return (
        f'<div class="{wrap_cls}">'
        f"{render_status_badge(status)}"
        f'<span class="cg-row-filename">{html.escape(filename)}</span>'
        "</div>"
        f'<div class="{conv_cls}">{html.escape(conv_text)}</div>'
    )


def render_drop_hero() -> str:
    """初期画面のドロップ枠ヘッダ."""
    return (
        '<div class="cg-drop-hero">'
        f'<div class="cg-drop-icon">{SVG_ICONS["upload"]}</div>'
        '<div class="cg-drop-title">ファイルをここへドロップ</div>'
        "</div>"
    )


def render_complete_card(
    exported_count: int,
    dest_label: str,
    deleted_src: int = 0,
    *,
    title: str = "保存しました",
) -> str:
    """保存完了画面のメイン表示."""
    sub_html = (
        f'<div class="cg-done-sub">USB 内の元ファイル {deleted_src} 件を自動削除しました</div>'
        if deleted_src > 0
        else ""
    )
    return (
        '<div class="cg-done-wrap">'
        f'<div class="cg-done-circle">{SVG_ICONS["check"]}</div>'
        f'<div class="cg-done-title">{html.escape(title)}</div>'
        f'<div class="cg-done-dest">{html.escape(dest_label)}（{exported_count}件）</div>'
        f"{sub_html}"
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
        f'<div style="color:#B45309;font-size:0.8rem;margin-top:4px;font-weight:700;">'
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
            f'<div><div>PASS：改ざん検知 0 件（全レコードの整合性を確認しました）</div>'
            f'<div style="font-size:0.8rem;font-weight:600;margin-top:2px;">{meta}</div></div></div>'
        )

    ids_text = ", ".join(str(i) for i in tampered_ids[:20])
    if len(tampered_ids) > 20:
        ids_text += f" …ほか {len(tampered_ids) - 20} 件"
    return (
        f'<div class="cg-verdict-danger">{SVG_ICONS["warn"]} '
        f'<div><div>FAIL：改ざんまたはレコード欠損を検知しました（{len(tampered_ids)} 件 / 該当 ID: {html.escape(ids_text)}）</div>'
        f'<div style="font-size:0.8rem;font-weight:600;margin-top:2px;">{meta}</div></div></div>'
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
            action_hint = "管理者設定の「時刻点検・校正」から、現在時刻が正しければ「ズレなし確認」で解除、ズレていれば時刻校正を行ってください。"
        else:
            action_hint = "管理者設定の「時刻点検・校正」から正しい現在時刻へ校正してください（ボタン電池切れの場合は電池交換も検討してください）。"
    else:
        action_hint = "管理者へ連絡し、時刻の確認・校正が完了するまでお待ちください。"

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
    """設定モーダル「時刻点検・校正」タブ用の状態サマリーカード."""
    cls = "cg-clock-card" if status_ok else "cg-clock-card is-anomaly"
    verdict = (
        '<span style="color:#047857;font-weight:800;">● 正常（ブロックなし）</span>'
        if status_ok
        else '<span style="color:#DC2626;font-weight:800;">⚠️ 時刻異常検知中（業務処理一時停止）</span>'
    )
    ref_display = html.escape(trusted_latest_iso) if trusted_latest_iso else "記録なし"
    if last_check_iso:
        act_label = "時刻校正" if last_check_action == "TIME_ADJUST" else "定期点検"
        last_chk_display = f"{html.escape(last_check_iso)}（{act_label}）"
    else:
        last_chk_display = "未実施（初回点検をおすすめします）"
    floor_display = html.escape(release_floor_text) if release_floor_text else "参照対象なし"
    helper_color = "#047857" if helper_available else "#B45309"

    return (
        f'<div class="{cls}">'
        f"<div><strong>判定状態：</strong>{verdict}</div>"
        f"<div><strong>現在の端末時刻（JST）：</strong><code>{html.escape(now_iso)}</code></div>"
        f"<div><strong>直前の信頼基準時刻：</strong><code>{ref_display}</code></div>"
        f"<div><strong>最終点検・校正日時：</strong>{last_chk_display}</div>"
        f"<div><strong>リリース下限日時：</strong>{floor_display}</div>"
        f'<div style="color:{helper_color};font-size:0.82rem;margin-top:4px;">'
        f"<strong>OS 時刻校正ヘルパー：</strong>{html.escape(helper_message)}</div>"
        "</div>"
    )


def render_sensitive_export_warning(title: str, body: str) -> str:
    """育成辞書持ち出し・BCP パスフレーズ保管用の注意喚起ボックス（XSS 安全）."""
    return (
        '<div class="cg-secret-warn">'
        f"<div>⚠️ {html.escape(title)}</div>"
        f'<div style="font-weight:600;margin-top:4px;">{html.escape(body)}</div>'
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
        f'<div style="color:#92400E;font-weight:700;margin-top:6px;">⚠️ {html.escape(plan_policy_notice)}</div>'
        if plan_policy_notice
        else ""
    )
    return (
        '<div class="cg-bcp-card">'
        f'<div style="font-weight:800;font-size:0.94rem;">✓ 整合性検証 PASS（改ざん 0 件）：{html.escape(archive_name)}</div>'
        f"<div>作成日時：{html.escape(created_at)} ｜ 作成管理者：{html.escape(created_by)}</div>"
        f"<div>収録件数：監査ログ {int(audit_rows)} 件 ／ 育成辞書 {int(dict_terms)} 語 ／ 担当者 {int(users_count)} 名</div>"
        f'<div style="font-size:0.78rem;color:#047857;margin-top:2px;">SHA-256: <code>{html.escape(archive_sha256[:24])}…</code></div>'
        f"{policy_html}"
        "</div>"
    )
