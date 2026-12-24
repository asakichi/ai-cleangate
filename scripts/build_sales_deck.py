#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI CleanGate 営業用プレゼンテーション資料（16:9 PowerPoint）自動生成スクリプト

出力先:
  docs/AI_CleanGate_営業提案資料.pptx

設計方針:
  - 技術的な詳細機能名・内部サービス名・OS名・ハード詳細スペックを完全秘匿
  - 顧客にとって重要な「背景・目的・特徴・効果・プラン・価格透明性・長期コスト比較・保守・研修・FAQ」に集中
  - 肯定表現ベース（個別商談用に限り匿名 A社・B社・C社 との客観的コスト比較表を掲載）
  - 視認性最優先：全テキスト最小 14pt を機械保証し、ゆとりある余白を確保（通常23枚＋直販非表示3枚＝物理26枚）
  - 朝吉デザインシステム準拠（清潔感・高コントラスト・十分な呼吸空間）
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt


PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_PATH = PROJECT_ROOT / "docs" / "AI_CleanGate_営業提案資料.pptx"
ASSETS_DIR = PROJECT_ROOT / "docs" / "assets"
SCREENSHOT_DIR = PROJECT_ROOT / "screen-shot"

# ==============================================================================
# カラーパレット（朝吉デザインシステム・60-30-10）
# ==============================================================================
C_BG = RGBColor(0xFA, 0xFA, 0xFA)          # オフホワイト背景
C_WHITE = RGBColor(0xFF, 0xFF, 0xFF)       # 純白カード
C_SUBTLE = RGBColor(0xF4, 0xF4, 0xF5)      # サブ背景
C_BORDER = RGBColor(0xE4, 0xE4, 0xE7)      # 標準枠線
C_BORDER_STRONG = RGBColor(0xD4, 0xD4, 0xD8)

C_DARK_BG = RGBColor(0x0F, 0x17, 0x2A)     # 表紙・締め用ダークネイビー
C_DARK_CARD = RGBColor(0x1E, 0x29, 0x3B)   # ダーク面サブカード

C_TEXT = RGBColor(0x18, 0x18, 0x1B)        # プライマリ文字
C_TEXT_SUB = RGBColor(0x52, 0x52, 0x5B)    # セカンダリ文字
C_TEXT_MUTED = RGBColor(0x71, 0x71, 0x7A)  # 補足文字
C_TEXT_LIGHT = RGBColor(0xE2, 0xE8, 0xF0)  # ダーク背景上の薄文字

C_BRAND = RGBColor(0x1D, 0x4E, 0xD8)       # 信頼のロイヤルブルー（アクセント主）
C_BRAND_DARK = RGBColor(0x1E, 0x3A, 0x8A)  # 濃ブルー
C_BRAND_LIGHT = RGBColor(0xEF, 0xF6, 0xFF) # 薄ブルー背景
C_BRAND_BORDER = RGBColor(0xBF, 0xDB, 0xFE)

C_TEAL = RGBColor(0x0F, 0x76, 0x6E)        # 安全・確認のティール
C_TEAL_LIGHT = RGBColor(0xF0, 0xFD, 0xFA)
C_TEAL_BORDER = RGBColor(0x99, 0xF6, 0xE4)

C_AMBER = RGBColor(0xB4, 0x53, 0x09)       # 注意・課題のアンバー
C_AMBER_LIGHT = RGBColor(0xFF, 0xFB, 0xEB)
C_AMBER_BORDER = RGBColor(0xFD, 0xE6, 0x8A)

FONT_JP = "Meiryo"
MIN_FONT_PT = 14.0
TOTAL_SLIDES = 23

C_DUMMY_BG = RGBColor(0xF1, 0xF5, 0xF9)      # ダミーイラスト枠の淡い背景
C_DUMMY_BORDER = RGBColor(0x94, 0xA3, 0xB8)  # ダミーイラスト枠の破線色


def add_picture_fitted(
    slide,
    image_name: str,
    left: float,
    top: float,
    box_w: float,
    box_h: float,
    *,
    base_dir: Path | None = None,
):
    """アスペクト比を維持したまま指定枠内の中央に画像を配置する."""
    img_path = (base_dir or ASSETS_DIR) / image_name
    if not img_path.exists():
        raise FileNotFoundError(f"Asset not found: {img_path}")
    from PIL import Image as PILImage

    with PILImage.open(img_path) as im:
        iw, ih = im.size
    ratio = min(box_w / iw, box_h / ih)
    w = iw * ratio
    h = ih * ratio
    x = left + (box_w - w) / 2.0
    y = top + (box_h - h) / 2.0
    return slide.shapes.add_picture(str(img_path), Inches(x), Inches(y), width=Inches(w), height=Inches(h))


def add_screenshot_fitted(
    slide,
    image_name: str,
    left: float,
    top: float,
    box_w: float,
    box_h: float,
    *,
    frame_fill: RGBColor | None = None,
    frame_border: RGBColor | None = None,
):
    """screen-shot/ 配下の実画面スクリーンショットを枠内中央へ美しく配置する."""
    if frame_fill is not None or frame_border is not None:
        style_rect(
            slide,
            left,
            top,
            box_w,
            box_h,
            fill=frame_fill,
            border=frame_border,
            border_pt=0.9,
            corner_radius=0.04,
        )
        pad = 0.06
        return add_picture_fitted(
            slide,
            image_name,
            left + pad,
            top + pad,
            box_w - pad * 2,
            box_h - pad * 2,
            base_dir=SCREENSHOT_DIR,
        )
    return add_picture_fitted(slide, image_name, left, top, box_w, box_h, base_dir=SCREENSHOT_DIR)


def add_dummy_illustration_box(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    label: str,
    motif: str = "",
    *,
    accent: RGBColor = C_BRAND,
):
    """後からイラストを差し替えやすい破線ダミーボックス（最小14pt厳守）を配置する."""
    box = style_rect(
        slide,
        left,
        top,
        width,
        height,
        fill=C_DUMMY_BG,
        border=C_DUMMY_BORDER,
        border_pt=1.5,
        rounded=True,
        corner_radius=0.06,
    )
    box.line.dash_style = MSO_LINE_DASH_STYLE.DASH

    _, tf = add_textbox(
        slide,
        left + 0.14,
        top + 0.08,
        width - 0.28,
        height - 0.16,
        margin_h=0.0,
        margin_v=0.0,
        anchor=MSO_ANCHOR.MIDDLE,
    )
    add_para(
        tf,
        f"【イラスト枠】{label}",
        size_pt=14,
        bold=True,
        color=accent,
        align=PP_ALIGN.CENTER,
        line_spacing=1.18,
        space_after_pt=4 if motif else 0,
        first=True,
    )
    if motif:
        add_para(
            tf,
            motif,
            size_pt=14,
            bold=False,
            color=C_TEXT_SUB,
            align=PP_ALIGN.CENTER,
            line_spacing=1.22,
            space_after_pt=0,
        )
    return box


# ==============================================================================
# 低レベル XML・装飾ヘルパー
# ==============================================================================
def set_font(run, size_pt: float, bold: bool = False, color: RGBColor = C_TEXT, font_name: str = FONT_JP) -> None:
    """Latin / EastAsian / ComplexScript すべてに明示フォントを設定する（最小14ptを強制）."""
    if size_pt < MIN_FONT_PT:
        raise ValueError(f"Font size {size_pt}pt is below minimum {MIN_FONT_PT}pt")
    run.font.name = font_name
    run.font.size = Pt(size_pt)
    run.font.bold = bold
    run.font.color.rgb = color
    rPr = run._r.get_or_add_rPr()
    for tag in ("a:latin", "a:ea", "a:cs"):
        el = rPr.find(qn(tag))
        if el is None:
            el = OxmlElement(tag)
            rPr.append(el)
        el.set("typeface", font_name)


def set_slide_bg(slide, color: RGBColor) -> None:
    bg = slide.background
    fill = bg.fill
    fill.solid()
    fill.fore_color.rgb = color


def set_slide_hidden(slide, hidden: bool = True) -> None:
    """PowerPoint の非表示スライド（スライドショー時スキップ）を設定する."""
    if hidden:
        slide._element.set("show", "0")
    elif "show" in slide._element.attrib:
        del slide._element.attrib["show"]


def disable_shadow(shape) -> None:
    """PowerPoint のデフォルト影を XML レベルで完全に無効化する."""
    shape.shadow.inherit = False
    spPr = shape._element.spPr
    for existing in spPr.findall(qn("a:effectLst")):
        spPr.remove(existing)
    spPr.append(OxmlElement("a:effectLst"))


def style_rect(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    *,
    fill: RGBColor | None = C_WHITE,
    border: RGBColor | None = C_BORDER,
    border_pt: float = 1.0,
    rounded: bool = True,
    corner_radius: float | None = 0.04,
):
    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE
    shape = slide.shapes.add_shape(
        shape_type,
        Inches(left),
        Inches(top),
        Inches(width),
        Inches(height),
    )
    if rounded and corner_radius is not None and len(shape.adjustments) > 0:
        shape.adjustments[0] = corner_radius
    if fill is not None:
        shape.fill.solid()
        shape.fill.fore_color.rgb = fill
    else:
        shape.fill.background()
    if border is not None:
        shape.line.color.rgb = border
        shape.line.width = Pt(border_pt)
    else:
        shape.line.fill.background()
    disable_shadow(shape)
    return shape


def add_textbox(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    *,
    margin_h: float = 0.04,
    margin_v: float = 0.03,
    anchor: MSO_ANCHOR = MSO_ANCHOR.TOP,
):
    tb = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = Inches(margin_h)
    tf.margin_right = Inches(margin_h)
    tf.margin_top = Inches(margin_v)
    tf.margin_bottom = Inches(margin_v)
    return tb, tf


def add_para(
    tf,
    text: str,
    *,
    size_pt: float = 14,
    bold: bool = False,
    color: RGBColor = C_TEXT,
    align: PP_ALIGN = PP_ALIGN.LEFT,
    line_spacing: float = 1.32,
    space_after_pt: float = 4,
    space_before_pt: float = 0,
    first: bool = False,
):
    p = tf.paragraphs[0] if first else tf.add_paragraph()
    p.alignment = align
    p.line_spacing = line_spacing
    p.space_after = Pt(space_after_pt)
    p.space_before = Pt(space_before_pt)
    run = p.add_run()
    run.text = text
    set_font(run, size_pt=size_pt, bold=bold, color=color)
    return p


def add_mixed_para(
    tf,
    segments: Iterable[tuple[str, float, bool, RGBColor]],
    *,
    align: PP_ALIGN = PP_ALIGN.LEFT,
    line_spacing: float = 1.32,
    space_after_pt: float = 4,
    space_before_pt: float = 0,
    first: bool = False,
):
    p = tf.paragraphs[0] if first else tf.add_paragraph()
    p.alignment = align
    p.line_spacing = line_spacing
    p.space_after = Pt(space_after_pt)
    p.space_before = Pt(space_before_pt)
    for text, size_pt, bold, color in segments:
        run = p.add_run()
        run.text = text
        set_font(run, size_pt=size_pt, bold=bold, color=color)
    return p


def add_badge(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    text: str,
    *,
    fill: RGBColor = C_BRAND_LIGHT,
    text_color: RGBColor = C_BRAND,
    border: RGBColor | None = C_BRAND_BORDER,
    size_pt: float = 14.0,
):
    shape = style_rect(
        slide,
        left,
        top,
        width,
        height,
        fill=fill,
        border=border,
        border_pt=0.75,
        rounded=True,
        corner_radius=0.35,
    )
    tf = shape.text_frame
    tf.word_wrap = False
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = Inches(0.06)
    tf.margin_right = Inches(0.06)
    tf.margin_top = Inches(0.02)
    tf.margin_bottom = Inches(0.02)
    add_para(
        tf,
        text,
        size_pt=size_pt,
        bold=True,
        color=text_color,
        align=PP_ALIGN.CENTER,
        line_spacing=1.0,
        space_after_pt=0,
        first=True,
    )
    return shape


def add_arrow_right(slide, left: float, top: float, width: float, height: float, color: RGBColor = C_BRAND):
    arrow = slide.shapes.add_shape(
        MSO_SHAPE.RIGHT_ARROW,
        Inches(left),
        Inches(top),
        Inches(width),
        Inches(height),
    )
    arrow.fill.solid()
    arrow.fill.fore_color.rgb = color
    arrow.line.fill.background()
    disable_shadow(arrow)
    return arrow


def set_cell_borders(cell, color_hex: str = "E4E4E7", width_emu: str = "9525") -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    for border_name in ("lnL", "lnR", "lnT", "lnB"):
        for existing in tcPr.findall(qn(f"a:{border_name}")):
            tcPr.remove(existing)
        ln = OxmlElement(f"a:{border_name}")
        ln.set("w", width_emu)
        ln.set("cap", "flat")
        ln.set("cmpd", "sng")
        ln.set("algn", "ctr")
        solidFill = OxmlElement("a:solidFill")
        srgbClr = OxmlElement("a:srgbClr")
        srgbClr.set("val", color_hex)
        solidFill.append(srgbClr)
        ln.append(solidFill)
        tcPr.append(ln)


def format_cell(
    cell,
    text: str,
    *,
    size_pt: float = 14.0,
    bold: bool = False,
    color: RGBColor = C_TEXT,
    bg: RGBColor | None = C_WHITE,
    align: PP_ALIGN = PP_ALIGN.LEFT,
    border_hex: str = "E4E4E7",
    margin_h: float = 0.11,
) -> None:
    if bg is not None:
        cell.fill.solid()
        cell.fill.fore_color.rgb = bg
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    cell.margin_left = Inches(margin_h)
    cell.margin_right = Inches(margin_h)
    cell.margin_top = Inches(0.05)
    cell.margin_bottom = Inches(0.05)
    set_cell_borders(cell, color_hex=border_hex)
    tf = cell.text_frame
    tf.word_wrap = True
    lines = text.split("\n")
    for idx, line in enumerate(lines):
        add_para(
            tf,
            line,
            size_pt=size_pt,
            bold=bold,
            color=color,
            align=align,
            line_spacing=1.18,
            space_after_pt=0,
            first=(idx == 0),
        )


# ==============================================================================
# 共通ヘッダー・フッター（最小14pt厳守）
# ==============================================================================
def add_chrome(slide, tracker: str, title: str, page_num: int, note_text: str = "") -> None:
    set_slide_bg(slide, C_BG)

    # 上部アクセント細ライン
    style_rect(slide, 0.0, 0.0, 13.333, 0.07, fill=C_BRAND, border=None, rounded=False)

    # トラッカー（14pt）
    _, tf_tr = add_textbox(slide, 0.60, 0.20, 9.6, 0.34, margin_h=0.0, margin_v=0.0)
    add_para(tf_tr, tracker, size_pt=14, bold=True, color=C_BRAND, line_spacing=1.08, space_after_pt=0, first=True)

    # 右上ブランド表示（14pt）
    _, tf_br = add_textbox(slide, 10.4, 0.20, 2.33, 0.34, margin_h=0.0, margin_v=0.0)
    add_para(
        tf_br,
        "AI CleanGate",
        size_pt=14,
        bold=True,
        color=C_TEXT_MUTED,
        align=PP_ALIGN.RIGHT,
        line_spacing=1.08,
        space_after_pt=0,
        first=True,
    )

    # アクションタイトル（19〜20pt・1行で明快に表示）
    title_pt = 19.0 if len(title) > 36 else 20.0
    _, tf_ti = add_textbox(slide, 0.60, 0.58, 12.13, 0.56, margin_h=0.0, margin_v=0.02)
    add_para(tf_ti, title, size_pt=title_pt, bold=True, color=C_TEXT, line_spacing=1.15, space_after_pt=0, first=True)

    # 区切り線
    style_rect(slide, 0.60, 1.24, 12.13, 0.015, fill=C_BORDER, border=None, rounded=False)

    # フッター（14pt）
    _, tf_ft = add_textbox(slide, 0.60, 6.96, 10.65, 0.38, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    footer_left = note_text if note_text else "合同会社朝吉システムズ ｜ AI CleanGate ご提案資料"
    add_para(tf_ft, footer_left, size_pt=14, bold=False, color=C_TEXT_MUTED, line_spacing=1.08, space_after_pt=0, first=True)

    _, tf_pg = add_textbox(slide, 11.35, 6.96, 1.38, 0.38, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_pg,
        f"{page_num} / {TOTAL_SLIDES}",
        size_pt=14,
        bold=True,
        color=C_TEXT_MUTED,
        align=PP_ALIGN.RIGHT,
        line_spacing=1.08,
        space_after_pt=0,
        first=True,
    )


# ==============================================================================
# 各スライド構築（通常表示21枚＋直販スキップ3枚＝物理24枚・全テキスト最小14pt）
# ==============================================================================
def build_slide_01_cover(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_bg(slide, C_DARK_BG)

    # 左端アクセントバー
    style_rect(slide, 0.0, 0.0, 0.22, 7.5, fill=C_BRAND, border=None, rounded=False)

    # 右側：クリーンゲート・イラストビジュアル
    add_picture_fitted(slide, "01_cover_cleangate.png", 7.80, 0.56, 5.05, 4.70)

    # 右下：3つのコアステップミニカード（横並び・14pt）
    mini_steps = [
        ("STEP 01", "物理隔離", C_BRAND),
        ("STEP 02", "多段階処理", C_TEAL),
        ("STEP 03", "確認・記録", RGBColor(0x38, 0xBD, 0xF8)),
    ]
    mw = 1.62
    mgap = 0.12
    for i, (num, label, col) in enumerate(mini_steps):
        mx = 7.78 + i * (mw + mgap)
        style_rect(slide, mx, 5.48, mw, 1.12, fill=C_DARK_CARD, border=RGBColor(0x33, 0x41, 0x55), border_pt=0.9, corner_radius=0.08)
        style_rect(slide, mx, 5.48, mw, 0.06, fill=col, border=None, rounded=False)
        _, tf_m = add_textbox(slide, mx + 0.04, 5.62, mw - 0.08, 0.90, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_m, num, size_pt=14, bold=True, color=col, align=PP_ALIGN.CENTER, line_spacing=1.08, space_after_pt=4, first=True)
        add_para(tf_m, label, size_pt=14, bold=True, color=C_WHITE, align=PP_ALIGN.CENTER, line_spacing=1.10, space_after_pt=0)

    # 左側メインタイトル群
    add_badge(
        slide,
        0.90,
        1.15,
        3.55,
        0.48,
        "AI 安全活用基盤 ご提案資料",
        fill=RGBColor(0x1E, 0x3A, 0x8A),
        text_color=RGBColor(0xBF, 0xDB, 0xFE),
        border=RGBColor(0x3B, 0x82, 0xF6),
        size_pt=14.5,
    )

    _, tf_title = add_textbox(slide, 0.90, 1.88, 6.75, 1.25, margin_h=0.0, margin_v=0.0)
    add_para(tf_title, "AI CleanGate", size_pt=46, bold=True, color=C_WHITE, line_spacing=1.08, space_after_pt=0, first=True)

    _, tf_sub = add_textbox(slide, 0.90, 3.16, 6.70, 1.55, margin_h=0.0, margin_v=0.0)
    add_para(
        tf_sub,
        "機密・個人情報を守ったまま、\n最新の生成AIを安心して業務に活かす\n専用安全基盤",
        size_pt=20,
        bold=False,
        color=C_TEXT_LIGHT,
        line_spacing=1.42,
        space_after_pt=0,
        first=True,
    )

    # 下部区切り線と会社情報
    style_rect(slide, 0.90, 5.26, 6.50, 0.02, fill=RGBColor(0x33, 0x41, 0x55), border=None, rounded=False)
    _, tf_co = add_textbox(slide, 0.90, 5.48, 6.60, 1.15, margin_h=0.0, margin_v=0.0)
    add_para(tf_co, "合同会社朝吉システムズ", size_pt=18, bold=True, color=C_WHITE, line_spacing=1.22, space_after_pt=8, first=True)
    add_para(
        tf_co,
        "対応エリア：大阪近隣府県を中心に日本全国対応",
        size_pt=14,
        bold=False,
        color=RGBColor(0x94, 0xA3, 0xB8),
        line_spacing=1.22,
        space_after_pt=0,
    )


def build_slide_02_background(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "01 / 背景",
        "現場の貴重な記録ほど、保護の壁と手作業の限界でAI活用が止まっています。",
        2,
    )

    # 左カラム：ジレンマイラスト＋一次情報の例
    style_rect(slide, 0.60, 1.48, 5.40, 4.46, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
    add_picture_fitted(slide, "02_bg_dilemma.png", 0.76, 1.58, 5.08, 2.90)

    style_rect(slide, 0.78, 4.58, 5.04, 1.20, fill=C_BRAND_LIGHT, border=C_BRAND_BORDER, border_pt=0.8, corner_radius=0.06)
    _, tf_p = add_textbox(slide, 0.94, 4.64, 4.72, 1.08, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_p, "現場に眠る価値ある一次情報の例", size_pt=14.5, bold=True, color=C_BRAND_DARK, line_spacing=1.15, space_after_pt=6, first=True)
    add_para(tf_p, "・相談記録・面談カルテ ／ 営業報告・日報\n・苦情・問い合わせ ／ 顧客・住民アンケート", size_pt=14, bold=False, color=C_TEXT, line_spacing=1.28, space_after_pt=0)

    # 右カラム：活用を阻む2つの構造的な壁
    wall_cards = [
        (
            1.48,
            "壁 1 ： 機密・個人情報保護の制約",
            "氏名・住所・連絡先や相談背景が含まれるため、社内規程や契約・コンプライアンス上、外部の生成AIへそのまま入力できない。",
        ),
        (
            3.80,
            "壁 2 ： 手作業による加工・分析の限界",
            "限られた人員で数百〜数千件の記録を目視で黒塗り・書き換えする工数は確保できず、横断分析や報告書への活用が進まない。",
        ),
    ]
    for top_y, heading, body in wall_cards:
        style_rect(slide, 6.26, top_y, 6.47, 2.14, fill=C_WHITE, border=C_AMBER_BORDER, border_pt=1.2, corner_radius=0.04)
        style_rect(slide, 6.26, top_y, 0.12, 2.14, fill=C_AMBER, border=None, rounded=False)
        _, tf_w = add_textbox(slide, 6.56, top_y + 0.18, 5.96, 1.80, margin_h=0.0, margin_v=0.0)
        add_para(tf_w, heading, size_pt=16, bold=True, color=C_AMBER, line_spacing=1.2, space_after_pt=10, first=True)
        add_para(tf_w, body, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.40, space_after_pt=0)

    # 下部テイクアウェイバー
    style_rect(slide, 0.60, 6.12, 12.13, 0.68, fill=C_SUBTLE, border=C_BORDER_STRONG, border_pt=1.0, corner_radius=0.05)
    _, tf_tk = add_textbox(slide, 0.84, 6.16, 11.65, 0.60, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_mixed_para(
        tf_tk,
        [
            ("解決の要件： ", 14.5, True, C_TEXT),
            ("厳格な情報保護と、手作業に頼らない効率的なAI分析を同時に満たす仕組みが必要です。", 14, False, C_TEXT_SUB),
        ],
        line_spacing=1.2,
        space_after_pt=0,
        first=True,
    )


def build_slide_03_purpose(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "02 / 目的",
        "安全基盤・最新AI活用・現実的投資の3つを同時に実現します。",
        3,
    )

    # 上部コアメッセージバナー
    style_rect(slide, 0.60, 1.48, 12.13, 1.18, fill=C_BRAND_LIGHT, border=C_BRAND_BORDER, border_pt=1.2, corner_radius=0.04)
    _, tf_top = add_textbox(slide, 0.86, 1.54, 11.60, 1.06, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_top,
        "設計思想：「現場の生データを安全なデータへ変換し、AIで企業の核心的価値を引き出す」",
        size_pt=15.5,
        bold=True,
        color=C_BRAND_DARK,
        line_spacing=1.2,
        space_after_pt=6,
        first=True,
    )
    add_para(
        tf_top,
        "個人情報ゆえのブレーキを外し、ご契約中の最新クラウドAIを存分に活かせる状態をつくります。",
        size_pt=14,
        bold=False,
        color=C_TEXT,
        line_spacing=1.25,
        space_after_pt=0,
    )

    # 3つの目的カード（上部にダミーイラスト枠を配置）
    cards = [
        (
            "目的 01",
            "生データを外に出さない\n安全基盤の確立",
            "外部通信を遮断した独立環境で前処理し、社内規程や委託契約に沿う基盤を整えます。",
            "安全基盤",
            "独立端末で情報を保護",
            C_BRAND,
        ),
        (
            "目的 02",
            "最新の法人向けAIを\nそのまま業務活用",
            "安全化済みデータは、ChatGPT・Gemini・Copilot・Claude等へそのまま投入できます。",
            "最新AI活用",
            "契約中クラウドAIと連携",
            C_TEAL,
        ),
        (
            "目的 03",
            "高額な専用基盤不要の\n現実的投資で開始",
            "数千万円規模の閉域網を組まず、中小企業・専門機関でも無理なく継続できます。",
            "現実的コスト",
            "低負担で導入・継続",
            C_BRAND_DARK,
        ),
    ]
    card_w = 3.85
    gap = 0.29
    for i, (badge, title_c, desc_c, dummy_lbl, dummy_motif, color_c) in enumerate(cards):
        x = 0.60 + i * (card_w + gap)
        style_rect(slide, x, 2.82, card_w, 4.00, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
        style_rect(slide, x, 2.82, card_w, 0.08, fill=color_c, border=None, rounded=False)
        add_badge(slide, x + 0.20, 3.00, 1.32, 0.38, badge, fill=color_c, text_color=C_WHITE, border=None, size_pt=14)
        add_dummy_illustration_box(slide, x + 0.20, 3.48, card_w - 0.40, 1.12, dummy_lbl, dummy_motif, accent=color_c)
        _, tf_c = add_textbox(slide, x + 0.20, 4.70, card_w - 0.40, 2.02, margin_h=0.0, margin_v=0.0)
        add_para(tf_c, title_c, size_pt=15.5, bold=True, color=C_TEXT, line_spacing=1.22, space_after_pt=6, first=True)
        add_para(tf_c, desc_c, size_pt=14, bold=False, color=C_TEXT_SUB, line_spacing=1.30, space_after_pt=0)


def build_slide_04_feature_architecture(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "03 / 特徴 ① 仕組みの全体像",
        "通信を遮断した専用端末で無害化し、安全確認済みデータだけを外部AIへ渡します。",
        4,
    )

    # 上段：高精細パノラマ図解（3ゾーン物理エアギャップ）
    style_rect(slide, 0.60, 1.44, 12.13, 2.66, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
    add_picture_fitted(slide, "03_arch_airgap.png", 0.74, 1.50, 11.85, 2.54)

    # 下段：3エリア解説カード（横並び・14〜15pt）
    zones = [
        (
            0.60,
            "エリア 1 ｜ 通常業務エリア",
            "オンライン（社内環境）",
            "相談記録・日報・面談メモ等の原本を作成。対象ファイルのみを専用暗号化USBで移動します。",
            C_TEXT_SUB,
            C_WHITE,
            C_BORDER,
        ),
        (
            4.74,
            "エリア 2 ｜ AI CleanGate",
            "完全オフライン（通信遮断）",
            "外部通信を遮断した専用端末内で個人情報・機密を除去・抽象化。担当者が最終確認・承認します。",
            C_BRAND,
            C_BRAND_LIGHT,
            C_BRAND,
        ),
        (
            8.88,
            "エリア 3 ｜ AI活用エリア",
            "オンライン（法人契約AI）",
            "安全確認済みデータだけを外部の法人向け生成AIへ投入し、傾向分析や報告書作成に活かします。",
            C_TEAL,
            C_TEAL_LIGHT,
            C_TEAL_BORDER,
        ),
    ]
    w = 3.85
    for x, head, status, desc, accent, bg, border in zones:
        b_pt = 1.8 if accent == C_BRAND else 1.0
        style_rect(slide, x, 4.26, w, 2.52, fill=bg, border=border, border_pt=b_pt, corner_radius=0.04)
        _, tf = add_textbox(slide, x + 0.18, 4.38, w - 0.36, 2.30, margin_h=0.0, margin_v=0.0)
        add_para(tf, head, size_pt=15, bold=True, color=accent if accent != C_TEXT_SUB else C_TEXT, line_spacing=1.18, space_after_pt=4, first=True)
        add_para(tf, status, size_pt=14, bold=True, color=accent, line_spacing=1.15, space_after_pt=8)
        add_para(tf, desc, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.35, space_after_pt=0)


def build_slide_05_feature_process(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "04 / 特徴 ② 多層安全化プロセス",
        "「3段階チェック＋人間確認」の多層防御で、分析価値と安全性を両立します。",
        5,
    )

    # 左カラム：3段階チェックイラスト＋キャプション
    style_rect(slide, 0.60, 1.46, 5.10, 5.34, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
    add_picture_fitted(slide, "04_security_3step.png", 0.74, 1.56, 4.82, 3.68)
    style_rect(slide, 0.80, 5.36, 4.70, 1.28, fill=C_TEAL_LIGHT, border=C_TEAL_BORDER, border_pt=0.9, corner_radius=0.06)
    _, tf_cap = add_textbox(slide, 0.96, 5.42, 4.38, 1.16, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_cap,
        "機械チェックと人間の最終確認を組み合わせ、漏洩リスクを構造的に抑えます。",
        size_pt=14,
        bold=True,
        color=C_TEAL,
        line_spacing=1.32,
        space_after_pt=0,
        first=True,
    )

    # 右カラム：縦3段のゆとりあるステップカード
    steps = [
        (
            "第1段階",
            "定型情報・固有名称の一括除去",
            "氏名・住所・電話番号等に加え、職員名・取引先名・地域名称を専用辞書で一括除去します。",
            C_BRAND,
        ),
        (
            "第2段階",
            "文脈を保った抽象化・仮名化",
            "具体表現を「70代男性」「地元製造業」等へ変換し、分析価値を残したまま再識別を防ぎます。",
            C_BRAND_DARK,
        ),
        (
            "第3段階",
            "独立再チェック ＋ 人間確認・記録",
            "別観点の再チェックで要確認箇所を強調表示。担当者の承認時に日時・担当者情報を自動記録します。",
            C_TEAL,
        ),
    ]
    for i, (st, head, desc, col) in enumerate(steps):
        y = 1.46 + i * 1.83
        style_rect(slide, 5.96, y, 6.77, 1.68, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
        style_rect(slide, 5.96, y, 0.12, 1.68, fill=col, border=None, rounded=False)
        add_badge(slide, 6.24, y + 0.16, 1.32, 0.40, st, fill=col, text_color=C_WHITE, border=None, size_pt=14)
        _, tf_h = add_textbox(slide, 7.68, y + 0.14, 4.90, 0.44, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_h, head, size_pt=15.5, bold=True, color=col, line_spacing=1.15, space_after_pt=0, first=True)
        _, tf_b = add_textbox(slide, 6.24, y + 0.66, 6.30, 0.92, margin_h=0.0, margin_v=0.0)
        add_para(tf_b, desc, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.34, space_after_pt=0, first=True)


def build_slide_06_feature_appliance(prs: Presentation) -> None:
    """P6：専用端末完結・シンプル運用（実画面スクリーンショットを組み込み）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "05 / 特徴 ③ 専用端末設計と現場定着",
        "専用端末での一式納品と迷わない1画面運用で、IT専任者不在でも定着します。",
        6,
    )

    # 左カード：POINT 01 専用端末（デスクトップ実画面2枚付き）
    style_rect(slide, 0.60, 1.46, 5.90, 5.34, fill=C_BRAND_LIGHT, border=C_BRAND_BORDER, border_pt=1.3, corner_radius=0.04)
    add_badge(slide, 0.84, 1.66, 1.48, 0.40, "POINT 01", fill=C_BRAND, text_color=C_WHITE, border=None, size_pt=14)
    _, tf_l = add_textbox(slide, 0.84, 2.14, 5.42, 1.62, margin_h=0.0, margin_v=0.0)
    add_para(tf_l, "既存PCを流用しない「専用端末」での一式納品", size_pt=16, bold=True, color=C_BRAND_DARK, line_spacing=1.22, space_after_pt=6, first=True)
    add_para(
        tf_l,
        "外部通信経路を端末レベルで遮断し、不要アプリを排除した専用機として納品。起動と電源操作だけで迷わず扱えます。",
        size_pt=14,
        bold=False,
        color=C_TEXT,
        line_spacing=1.32,
        space_after_pt=0,
    )
    # 実画面：専用アイコン＋電源ボタン（2枚横並び）
    add_screenshot_fitted(
        slide,
        "012_デスクトップ画面_AI-CleanGate-icon.png",
        0.84,
        3.82,
        2.62,
        2.12,
        frame_fill=C_WHITE,
        frame_border=C_BRAND_BORDER,
    )
    add_screenshot_fitted(
        slide,
        "011_デスクトップ画面_電源オフ＆再起動.png",
        3.64,
        3.82,
        2.62,
        2.12,
        frame_fill=C_WHITE,
        frame_border=C_BRAND_BORDER,
    )
    _, tf_lc = add_textbox(slide, 0.84, 6.08, 5.42, 0.56, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_lc,
        "▲ 実機画面：専用アイコンと電源ボタンのみの構成",
        size_pt=14,
        bold=True,
        color=C_BRAND_DARK,
        align=PP_ALIGN.CENTER,
        line_spacing=1.18,
        space_after_pt=0,
        first=True,
    )

    # 右カード：POINT 02 迷わない1画面運用（初期画面実画面付き）
    style_rect(slide, 6.83, 1.46, 5.90, 5.34, fill=C_TEAL_LIGHT, border=C_TEAL_BORDER, border_pt=1.3, corner_radius=0.04)
    add_badge(slide, 7.07, 1.66, 1.48, 0.40, "POINT 02", fill=C_TEAL, text_color=C_WHITE, border=None, size_pt=14)
    _, tf_r = add_textbox(slide, 7.07, 2.12, 5.42, 1.24, margin_h=0.0, margin_v=0.0)
    add_para(tf_r, "IT専任者不在でも迷わない1画面運用", size_pt=16, bold=True, color=C_TEAL, line_spacing=1.22, space_after_pt=6, first=True)
    add_para(
        tf_r,
        "画面上部に「外部通信 遮断中」を常時表示。ファイルをドロップするだけで即座に安全化処理が始まります。",
        size_pt=14,
        bold=False,
        color=C_TEXT,
        line_spacing=1.30,
        space_after_pt=0,
    )
    add_screenshot_fitted(
        slide,
        "020_AI-CleanGate起動直後の初期画面.png",
        7.07,
        3.40,
        5.42,
        2.70,
        frame_fill=C_WHITE,
        frame_border=C_TEAL_BORDER,
    )
    _, tf_rc = add_textbox(slide, 7.07, 6.16, 5.42, 0.52, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_rc,
        "▲ 実機画面：起動直後の操作画面（通信遮断を常時明示）",
        size_pt=14,
        bold=True,
        color=C_TEAL,
        align=PP_ALIGN.CENTER,
        line_spacing=1.18,
        space_after_pt=0,
        first=True,
    )


def build_slide_07_demo_flow(prs: Presentation) -> None:
    """新P7：実画面デモ ① 基本操作フロー（一括投入→並列比較→USB保存）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "06 / 操作画面 ① 基本の3ステップ",
        "複数ファイルを一括投入し、確認・確定して安全化済みデータをUSBへ保存します。",
        7,
    )

    steps = [
        (
            "STEP 1",
            "一括投入・自動仕分け",
            "051_ファイル詳細（原文vs匿名化後・要確認）.png",
            "多形式をまとめて処理。確認が必要なファイルだけを先頭へ自動表示します。",
            C_BRAND,
        ),
        (
            "STEP 2",
            "原文・匿名化を並列比較",
            "042_ファイル詳細（原文vs匿名化後・PASS状態）.png",
            "色分け表示で変換箇所を直感確認。問題なければ「確認OK」で確定します。",
            C_BRAND_DARK,
        ),
        (
            "STEP 3",
            "安全化後にUSBへ保存",
            "056_ファイル詳細（原文vs匿名化後・USBに保存）.png",
            "確定データを専用USBへ一括出力。100件単位の連続処理にも対応します。",
            C_TEAL,
        ),
    ]
    cw = 3.85
    cgap = 0.29
    for i, (badge, head, img_name, desc, col) in enumerate(steps):
        x = 0.60 + i * (cw + cgap)
        style_rect(slide, x, 1.46, cw, 5.34, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
        style_rect(slide, x, 1.46, cw, 0.08, fill=col, border=None, rounded=False)
        add_badge(slide, x + 0.16, 1.66, 1.18, 0.38, badge, fill=col, text_color=C_WHITE, border=None, size_pt=14)
        _, tf_h = add_textbox(slide, x + 1.42, 1.64, cw - 1.56, 0.42, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_h, head, size_pt=14.5, bold=True, color=col, line_spacing=1.15, space_after_pt=0, first=True)

        add_screenshot_fitted(
            slide,
            img_name,
            x + 0.14,
            2.14,
            cw - 0.28,
            2.96,
            frame_fill=C_SUBTLE,
            frame_border=C_BORDER,
        )

        _, tf_d = add_textbox(slide, x + 0.18, 5.20, cw - 0.36, 1.48, margin_h=0.0, margin_v=0.0)
        add_para(tf_d, desc, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.34, space_after_pt=0, first=True)

        if i < 2:
            add_arrow_right(slide, x + cw + 0.05, 3.48, 0.19, 0.28, color=C_BORDER_STRONG)


def build_slide_08_demo_safety(prs: Presentation) -> None:
    """新P8：実画面デモ ② 二重安全装置（残存疑い赤警告 → 手動修正 → 自動チェックPASS）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "07 / 操作画面 ② 二重安全装置と手動修正",
        "見落とし疑いを赤色で自動警告し、その場で手動修正して安全を確定できます。",
        8,
    )

    panels = [
        (
            0.60,
            "警告 ①",
            "残存疑いを赤警告（地元辞書も同時保護）",
            "052_ファイル詳細（原文vs匿名化後・残存疑い）.png",
            "電話番号の断片を「要確認」と赤警告。駅名・地域名など固有辞書も一括保護します。",
            C_AMBER,
            C_AMBER_LIGHT,
            C_AMBER_BORDER,
        ),
        (
            6.81,
            "確定 ②",
            "手動修正でマスク → 即座に自動チェックPASS",
            "054_ファイル詳細（原文vs匿名化後・手動修正中）.png",
            "該当箇所を画面上で直接修正すると再チェックが即実行され、緑のPASSを確認して確定できます。",
            C_TEAL,
            C_TEAL_LIGHT,
            C_TEAL_BORDER,
        ),
    ]
    for x, badge, head, img_name, desc, col, bg, border in panels:
        style_rect(slide, x, 1.44, 5.92, 5.38, fill=C_WHITE, border=border, border_pt=1.3, corner_radius=0.04)
        style_rect(slide, x, 1.44, 5.92, 0.08, fill=col, border=None, rounded=False)
        add_badge(slide, x + 0.18, 1.62, 1.18, 0.38, badge, fill=col, text_color=C_WHITE, border=None, size_pt=14)
        _, tf_h = add_textbox(slide, x + 1.44, 1.60, 4.34, 0.42, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_h, head, size_pt=14, bold=True, color=col, line_spacing=1.15, space_after_pt=0, first=True)

        add_screenshot_fitted(
            slide,
            img_name,
            x + 0.16,
            2.08,
            5.60,
            3.72,
            frame_fill=C_SUBTLE,
            frame_border=C_BORDER,
        )

        style_rect(slide, x + 0.16, 5.88, 5.60, 0.82, fill=bg, border=border, border_pt=0.8, corner_radius=0.06)
        _, tf_d = add_textbox(slide, x + 0.28, 5.92, 5.36, 0.74, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_d, desc, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.24, space_after_pt=0, first=True)


def build_slide_09_benefits(prs: Presentation) -> None:
    """P9：得られる3つの効果."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "08 / 得られる効果",
        "業務負荷軽減・知見の組織資産化・説明責任の担保を同時に実現します。",
        9,
    )

    # 左カラム：効果イラスト
    style_rect(slide, 0.60, 1.48, 4.80, 5.30, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
    add_picture_fitted(slide, "05_benefits_value.png", 0.76, 1.62, 4.48, 5.02)

    # 右カラム：3つの効果カード（縦3段・ゆとり重視）
    effects = [
        (
            "効果 01",
            "現場負担の大幅軽減",
            "手作業では回らなかった大量記録の加工を自動化・標準化。担当者は要確認箇所のチェックに集中できます。",
            C_BRAND,
        ),
        (
            "効果 02",
            "知見の組織資産化と分析高度化",
            "個人に埋もれていた記録を横断分析。離脱・課題の予兆把握、新人教育資料や報告書の根拠づくりに活かせます。",
            C_TEAL,
        ),
        (
            "効果 03",
            "監査・取引先・行政への説明責任",
            "隔離端末での無害化と人間による最終承認記録を自動保存し、監査や委託元へ客観的に説明できます。",
            C_BRAND_DARK,
        ),
    ]
    for i, (tag, head, desc, col) in enumerate(effects):
        y = 1.48 + i * 1.82
        style_rect(slide, 5.66, y, 7.07, 1.66, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
        style_rect(slide, 5.66, y, 0.12, 1.66, fill=col, border=None, rounded=False)
        add_badge(slide, 5.94, y + 0.16, 1.32, 0.40, tag, fill=C_BRAND_LIGHT, text_color=col, border=C_BRAND_BORDER, size_pt=14)
        _, tf_h = add_textbox(slide, 7.40, y + 0.14, 5.16, 0.44, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_h, head, size_pt=16, bold=True, color=C_TEXT, line_spacing=1.15, space_after_pt=0, first=True)
        _, tf_d = add_textbox(slide, 5.94, y + 0.66, 6.60, 0.90, margin_h=0.0, margin_v=0.0)
        add_para(tf_d, desc, size_pt=14, bold=False, color=C_TEXT_SUB, line_spacing=1.34, space_after_pt=0, first=True)


def build_slide_10_use_cases_formats(prs: Presentation) -> None:
    """P10：主な対象業務と対応ファイル形式（右側にダミーイラスト枠を配置）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "09 / 主な対象業務と対応ファイル形式",
        "日々の蓄積文書を幅広くカバーし、横断分析や報告書作成へ活かせます。",
        10,
    )

    _, tf_sec = add_textbox(slide, 0.60, 1.42, 7.65, 0.40, margin_h=0.0, margin_v=0.0)
    add_para(tf_sec, "特に高い効果を発揮する対象業務（日次・月次文書の横断活用）", size_pt=15, bold=True, color=C_BRAND_DARK, line_spacing=1.15, space_after_pt=0, first=True)

    # 左カラム：5業務リスト（すっきり整理）
    use_cases = [
        ("相談記録・支援日報", "傾向分析・支援品質の標準化・離脱予兆の早期把握", C_BRAND),
        ("面談カルテ・審査メモ", "要点整理・属人知見のナレッジ共有・引き継ぎ効率化", C_BRAND),
        ("苦情・問い合わせ履歴", "発生要因の分類・再発防止策の立案・品質改善", C_BRAND),
        ("営業報告書・商談記録", "受注の勝ち筋抽出・提案書改善・営業ナレッジ展開", C_TEAL),
        ("顧客・住民アンケート", "潜在ニーズの横断分類・次期企画や提言の根拠づくり", C_TEAL),
    ]
    for i, (t, d, col) in enumerate(use_cases):
        y = 1.90 + i * 0.66
        style_rect(slide, 0.60, y, 7.65, 0.58, fill=C_WHITE, border=C_BORDER, border_pt=0.9, corner_radius=0.05)
        style_rect(slide, 0.60, y, 0.10, 0.58, fill=col, border=None, rounded=False)
        _, tf = add_textbox(slide, 0.82, y + 0.04, 7.30, 0.50, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_mixed_para(
            tf,
            [(t + "：", 14, True, C_TEXT), (d, 14, False, C_TEXT_SUB)],
            line_spacing=1.15,
            space_after_pt=0,
            first=True,
        )

    # 右カラム：多様な業務文書集約イメージ（ダミーイラスト枠）
    add_dummy_illustration_box(
        slide,
        8.52,
        1.46,
        4.21,
        3.68,
        "多様な業務文書の集約",
        "相談記録・カルテ・日報・\nアンケート等の各形式ファイルが\nAI CleanGate へ集約される図",
        accent=C_BRAND_DARK,
    )

    # 下段：対応ファイル形式バー
    style_rect(slide, 0.60, 5.34, 12.13, 1.44, fill=C_BRAND_LIGHT, border=C_BRAND_BORDER, border_pt=1.1, corner_radius=0.04)
    _, tf_f = add_textbox(slide, 0.88, 5.44, 11.57, 1.24, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_f, "対応ファイル形式（日常業務の主要テキスト系文書をカバー）", size_pt=15.5, bold=True, color=C_BRAND_DARK, line_spacing=1.2, space_after_pt=8, first=True)
    add_mixed_para(
        tf_f,
        [
            ("対応形式： ", 14.5, True, C_TEXT),
            ("テキスト（.txt）／ CSV ／ Word（.docx）／ Excel（.xlsx）／ テキスト抽出可能な PDF", 14.5, True, C_BRAND),
        ],
        line_spacing=1.25,
        space_after_pt=6,
    )
    add_para(tf_f, "※紙書類・スキャン画像データの文字読み取り（OCR）は非対象です。", size_pt=14, bold=False, color=C_TEXT_SUB, line_spacing=1.2, space_after_pt=0)


def build_slide_11_models(prs: Presentation) -> None:
    """P11：3モデルラインナップ共通構成（各モデルに端末外観ダミーイラスト枠を配置）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "10 / モデルラインナップ（全モデル同一機能）",
        "全モデル同一機能・構築費一律。処理規模に応じて最適な端末を選べます。",
        11,
    )

    models = [
        (
            "エントリー",
            "通常処理向け",
            "省スペース一体型モデル",
            "少量データの定期処理向け。上位機と同じ全機能を利用できます。",
            "推奨：小規模拠点・定期処理",
            "一体型PC（標準）",
            "省スペース一体型の端末イメージ",
            False,
        ),
        (
            "ミッドレンジ",
            "★ 推奨主力",
            "省スペース一体型（高速）",
            "日常処理から横断分析まで実用速度で快適に稼働する主力モデルです。",
            "推奨：営業店・士業・中堅部門",
            "一体型PC（主力）",
            "高速処理対応の一体型端末イメージ",
            True,
        ),
        (
            "ハイエンド",
            "大量一括処理向け",
            "大容量・据置モデル",
            "数千件規模の記録をまとめて高速一括処理するハイパワー据置モデルです。",
            "推奨：本部・審査部門・大型案件",
            "据置型PC（上位）",
            "大容量・据置モデルの端末イメージ",
            False,
        ),
    ]
    mw = 3.85
    mgap = 0.29
    for i, (m_name, badge_text, m_form, m_desc, m_target, d_lbl, d_motif, is_main) in enumerate(models):
        x = 0.60 + i * (mw + mgap)
        bg = C_BRAND_LIGHT if is_main else C_WHITE
        border = C_BRAND if is_main else C_BORDER
        b_pt = 2.0 if is_main else 1.0
        style_rect(slide, x, 1.48, mw, 5.32, fill=bg, border=border, border_pt=b_pt, corner_radius=0.04)

        add_badge(
            slide,
            x + 0.20,
            1.66,
            2.05 if not is_main else 1.75,
            0.38,
            badge_text,
            fill=C_BRAND if is_main else C_SUBTLE,
            text_color=C_WHITE if is_main else C_TEXT_SUB,
            border=None if is_main else C_BORDER,
            size_pt=14,
        )
        add_dummy_illustration_box(
            slide,
            x + 0.20,
            2.14,
            mw - 0.40,
            1.42,
            d_lbl,
            d_motif,
            accent=C_BRAND if is_main else C_TEXT_SUB,
        )
        _, tf = add_textbox(slide, x + 0.20, 3.66, mw - 0.40, 2.26, margin_h=0.0, margin_v=0.0)
        add_para(tf, m_name, size_pt=19, bold=True, color=C_BRAND_DARK if is_main else C_TEXT, line_spacing=1.15, space_after_pt=4, first=True)
        add_para(tf, m_form, size_pt=14, bold=True, color=C_BRAND if is_main else C_TEXT_SUB, line_spacing=1.18, space_after_pt=8)
        add_para(tf, m_desc, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.34, space_after_pt=0)

        # 下部推奨枠
        style_rect(
            slide,
            x + 0.20,
            6.04,
            mw - 0.40,
            0.58,
            fill=C_WHITE if is_main else C_SUBTLE,
            border=C_BRAND_BORDER if is_main else C_BORDER,
            border_pt=0.9,
            corner_radius=0.06,
        )
        _, tf_t = add_textbox(slide, x + 0.26, 6.08, mw - 0.52, 0.50, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_t, m_target, size_pt=14, bold=True, color=C_BRAND_DARK if is_main else C_TEXT_SUB, align=PP_ALIGN.CENTER, line_spacing=1.1, space_after_pt=0, first=True)


def _build_plan_features_slide(
    prs: Presentation,
    *,
    is_direct: bool,
    page_num: int,
) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    if is_direct:
        set_slide_hidden(slide, True)
        add_chrome(
            slide,
            "11 / 直販プランの特長（直接販売向け）",
            "注文時の最適PC選定で初期投資を抑えつつ、本格的な安全基盤を導入できます。",
            page_num,
        )
        cards = [
            (
                0.60,
                "ハードウェア選定",
                "注文時の最適PCを選定",
                "事前検証済みの認定候補から、ご注文時点でコストパフォーマンスと納期に優れた最適なPCを選定します。",
                [
                    "初期投資を抑えた柔軟な端末調達",
                    "動作確認済みの安心品質",
                    "上位プランと同一の安全化機能",
                ],
                C_BRAND,
                C_BRAND_LIGHT,
                C_BRAND_BORDER,
            ),
            (
                6.83,
                "監査機能（準備中）",
                "7日ローテーション保持",
                "安全化処理と最終承認の運用ログを軽量に保持する方式を実装予定です。",
                [
                    "確認日時・担当者IDを自動記録",
                    "過去7日分を自動ローテーション",
                    "本文データ自体はログに非保存",
                ],
                C_TEAL,
                C_TEAL_LIGHT,
                C_TEAL_BORDER,
            ),
        ]
        for x, badge, head, body, bullets, col, bg, border in cards:
            style_rect(slide, x, 1.52, 5.90, 5.24, fill=bg, border=border, border_pt=1.3, corner_radius=0.04)
            add_badge(slide, x + 0.28, 1.78, 2.35, 0.42, badge, fill=col, text_color=C_WHITE, border=None, size_pt=14)
            _, tf = add_textbox(slide, x + 0.28, 2.34, 5.34, 4.22, margin_h=0.0, margin_v=0.0)
            add_para(tf, head, size_pt=17.5, bold=True, color=col, line_spacing=1.28, space_after_pt=14, first=True)
            add_para(tf, body, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.42, space_after_pt=18)
            for b in bullets:
                add_mixed_para(
                    tf,
                    [("✓ ", 14.5, True, col), (b, 14, True, C_TEXT)],
                    line_spacing=1.38,
                    space_after_pt=8,
                )
    else:
        add_chrome(
            slide,
            "11 / 標準プランの特長",
            "厳格な調達・監査要件と5年後の最新化まで見据えた標準プランです。",
            page_num,
        )
        # 上部：対象セグメント明示バー
        style_rect(slide, 0.60, 1.44, 12.13, 0.66, fill=C_DARK_BG, border=None, corner_radius=0.06)
        _, tf_tgt = add_textbox(slide, 0.84, 1.48, 11.65, 0.58, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_mixed_para(
            tf_tgt,
            [
                ("対象： ", 14.5, True, RGBColor(0x93, 0xC5, 0xFD)),
                ("金融機関紹介 ／ 金融機関 ／ 医療法人 ／ 行政案件受託NPO ／ 士業法人", 15, True, C_WHITE),
            ],
            align=PP_ALIGN.CENTER,
            line_spacing=1.15,
            space_after_pt=0,
            first=True,
        )

        # 下部：標準プランの3本柱カード（横3列・各幅3.85in）
        std_cards = [
            (
                "ハードウェア基準",
                "DELL社製に統一",
                "調達ガバナンスを重視する法人様向けに大手法人メーカーへ統一します。",
                [
                    "社内審査・調達規程に適合",
                    "メーカー法人保守との連携",
                    "長期運用の安定した品質供給",
                ],
                C_BRAND,
                C_BRAND_LIGHT,
                C_BRAND_BORDER,
            ),
            (
                "監査機能（準備中）",
                "5年間分保持を搭載",
                "安全化処理と最終承認ログを長期保管できる監査機能を実装予定です。",
                [
                    "日時・担当者・結果を自動記録",
                    "金融・医療・行政監査へ対応",
                    "本文データ自体はログ非保存",
                ],
                C_TEAL,
                C_TEAL_LIGHT,
                C_TEAL_BORDER,
            ),
            (
                "5年経過後プラン",
                "最新版へアップグレード",
                "5年経過後、初回構築費と同額（40万円）でAI基盤を最新版へ刷新します。",
                [
                    "OS・ローカルAI・辞書を刷新",
                    "既存端末の継続利用も選択可",
                    "新端末入替時は端末実費のみ別",
                ],
                C_BRAND_DARK,
                C_WHITE,
                C_BRAND_BORDER,
            ),
        ]
        cw = 3.85
        cgap = 0.29
        for i, (badge, head, body, bullets, col, bg, border) in enumerate(std_cards):
            x = 0.60 + i * (cw + cgap)
            style_rect(slide, x, 2.28, cw, 4.48, fill=bg, border=border, border_pt=1.3, corner_radius=0.04)
            style_rect(slide, x, 2.28, cw, 0.08, fill=col, border=None, rounded=False)
            add_badge(slide, x + 0.22, 2.52, 2.25, 0.40, badge, fill=col, text_color=C_WHITE, border=None, size_pt=14)
            _, tf = add_textbox(slide, x + 0.22, 3.04, cw - 0.44, 3.56, margin_h=0.0, margin_v=0.0)
            add_para(tf, head, size_pt=16.5, bold=True, color=col, line_spacing=1.22, space_after_pt=10, first=True)
            add_para(tf, body, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.34, space_after_pt=12)
            for b in bullets:
                add_mixed_para(
                    tf,
                    [("✓ ", 14, True, col), (b, 14, True, C_TEXT)],
                    line_spacing=1.32,
                    space_after_pt=6,
                )


def _build_pricing_slide(prs: Presentation, *, is_direct: bool, page_num: int) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    if is_direct:
        set_slide_hidden(slide, True)
        add_chrome(
            slide,
            "12 / 価格設定の透明性（直販プラン）",
            "最適PC実費精算・ソフト月額0円・一律構築費で、導入しやすい価格を実現します。",
            page_num,
            note_text="※本資料の価格はすべて税抜価格です。端末は最適PC実費精算（監査機能は準備中）。",
        )
        accent_bg, accent_bd, accent_col, accent_dark = C_TEAL_LIGHT, C_TEAL_BORDER, C_TEAL, C_TEAL
        principles = [
            ("透明性 ①", "端末本体は「最適PCの実費」", "注文時点の認定候補から最適なPCを選定し、市場実費をご案内します。"),
            ("透明性 ②", "ソフト月額料は「0円」", "利用人数や件数に応じた毎月のソフト課金は一切発生しません。"),
            ("透明性 ③", "初期構築費は「一律 25万円」", "全モデル同額。専用設定・固有辞書・規程整備ガイド・初回研修を含みます。"),
        ]
        headers = ["直販プラン ラインナップ", "初期構築費（一律）", "端末実費目安", "初期合計目安"]
        table_data = [
            ("エントリー（通常処理・一体型）", "25万円", "注文時最適PC実費", "実費 ＋ 25万円", False),
            ("ミッドレンジ ★主力（一体型）", "25万円", "25万〜35万円", "50万〜60万円", True),
            ("ハイエンド（大量一括・据置型）", "25万円", "個別お見積り", "別途お見積り", False),
        ]
    else:
        add_chrome(
            slide,
            "12 / 価格設定の透明性（標準プラン）",
            "端末実費精算・ソフト月額0円・構築費一律固定で、明快な価格を実現します。",
            page_num,
            note_text="※本資料の価格はすべて税抜価格です。端末は調達時実費精算（監査機能は準備中）。",
        )
        accent_bg, accent_bd, accent_col, accent_dark = C_BRAND_LIGHT, C_BRAND_BORDER, C_BRAND, C_BRAND_DARK
        principles = [
            ("透明性 ①", "端末本体は「調達時の実費」", "市場相場の変動を上乗せせず、導入時点の実費をそのままご案内します。"),
            ("透明性 ②", "ソフト月額料は「0円」", "利用人数や件数に応じた毎月のソフト課金は一切発生しません。"),
            ("透明性 ③", "初期構築費は「一律 40万円」", "全モデル同額。専用設定・固有辞書・規程整備ガイド・初回研修を含みます。"),
        ]
        headers = ["標準プラン ラインナップ", "初期構築費（一律）", "端末実費目安（DELL）", "初期合計目安"]
        table_data = [
            ("エントリー（通常処理・一体型）", "40万円", "34万円", "74万円", False),
            ("ミッドレンジ ★主力（一体型）", "40万円", "52万円", "92万円", True),
            ("ハイエンド（大量一括・据置型）", "40万円", "個別お見積り", "別途お見積り", False),
        ]

    pw = 3.85
    pgap = 0.29
    for i, (p_tag, p_head, p_desc) in enumerate(principles):
        x = 0.60 + i * (pw + pgap)
        style_rect(slide, x, 1.48, pw, 1.84, fill=accent_bg, border=accent_bd, border_pt=1.0, corner_radius=0.04)
        _, tf = add_textbox(slide, x + 0.18, 1.58, pw - 0.36, 1.66, margin_h=0.0, margin_v=0.0)
        add_para(tf, p_tag, size_pt=14, bold=True, color=accent_col, line_spacing=1.1, space_after_pt=4, first=True)
        add_para(tf, p_head, size_pt=15, bold=True, color=accent_dark, line_spacing=1.18, space_after_pt=6)
        add_para(tf, p_desc, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.30, space_after_pt=0)

    rows, cols = 4, 4
    tbl_shape = slide.shapes.add_table(rows, cols, Inches(0.60), Inches(3.50), Inches(12.13), Inches(3.26))
    tbl = tbl_shape.table
    for ci, cw in enumerate([4.15, 2.45, 2.83, 2.70]):
        tbl.columns[ci].width = Inches(cw)

    for ci, h_text in enumerate(headers):
        format_cell(
            tbl.cell(0, ci),
            h_text,
            size_pt=14,
            bold=True,
            color=C_WHITE,
            bg=C_DARK_BG,
            align=PP_ALIGN.CENTER if ci >= 1 else PP_ALIGN.LEFT,
            border_hex="1E293B",
        )

    for ri, (c0, c1, c2, c3, highlight) in enumerate(table_data, start=1):
        row_bg = accent_bg if highlight else (C_WHITE if ri % 2 == 1 else C_SUBTLE)
        for ci, val in enumerate([c0, c1, c2, c3]):
            is_total = (ci == 3)
            format_cell(
                tbl.cell(ri, ci),
                val,
                size_pt=16 if is_total else 14,
                bold=(is_total or highlight or ci == 0),
                color=accent_dark if (is_total and highlight) else (accent_col if is_total else C_TEXT),
                bg=row_bg,
                align=PP_ALIGN.CENTER if ci >= 1 else PP_ALIGN.LEFT,
            )


def _build_tco_comparison_slide(prs: Presentation, *, is_direct: bool, page_num: int) -> None:
    """P12 / P12b：A社・B社・C社との1年・3年・6年 総コスト比較表（全列・端末代込み総額で統一・最小14pt）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    if is_direct:
        set_slide_hidden(slide, True)
        add_chrome(
            slide,
            "13 / 総コスト比較：1年・3年・6年（直販プラン・端末代込）",
            "端末代込みの支払総額で比較すると、長期運用ほど総コスト差が大きく広がります。",
            page_num,
            note_text="※当社・A社は同端末25〜35万込（A社は保守・辞書・構築別）。C社は専用端末不要・外部送信あり。",
        )
        accent_bg, accent_bd, accent_col, accent_dark = C_TEAL_LIGHT, C_TEAL_BORDER, C_TEAL, C_TEAL
        headers = [
            "比較項目\n（端末代込）",
            "AI CleanGate\n（直販主力）",
            "A社\nオフラインソフト",
            "B社\nオンプレ構築",
            "C社\nクラウドGW",
        ]
        comp_rows = [
            ("初期費用", "50〜60万円\n（端末＋構築25万）", "約30〜40万円\n（ソフト5万＋端末）", "約164〜201万〜\n（端末・構築一式）", "5〜10万円\n（専用端末不要）", False),
            ("月額・年間費", "ソフト0円\n年保守18万円", "ソフト年60万円\n（保守・辞書別）", "年間保守\n26.2〜60万〜", "月4.5〜15万円\n（年54〜180万）", False),
            ("1年目 総コスト", "68〜78万円", "約90〜100万円", "約190〜261万〜", "約59〜190万円", True),
            ("3年 総コスト", "104〜114万円", "約210〜220万円", "約344万円〜", "約167〜550万円", True),
            ("6年 総コスト", "158〜168万円", "約390〜400万円", "約423万円〜", "約329〜1,090万", True),
        ]
        bottom_head = "法定耐用年数（PC 4年／サーバー 5年）を踏まえた長期視点"
        bottom_body = "5年目に端末を1回買い替えても、ソフト月額0円の当社はA社・B社・C社に対し大幅な優位を維持します。"
    else:
        add_chrome(
            slide,
            "13 / 総コスト比較：1年・3年・6年（標準プラン・端末代込）",
            "端末代込みの支払総額で比較すると、長期運用ほど総コスト差が大きく広がります。",
            page_num,
            note_text="※当社・A社は同端末52万円込（A社は保守・辞書・構築別）。C社は専用端末不要・外部送信あり。",
        )
        accent_bg, accent_bd, accent_col, accent_dark = C_BRAND_LIGHT, C_BRAND_BORDER, C_BRAND, C_BRAND_DARK
        headers = [
            "比較項目\n（端末代込）",
            "AI CleanGate\n（標準主力）",
            "A社\nオフラインソフト",
            "B社\nオンプレ構築",
            "C社\nクラウドGW",
        ]
        comp_rows = [
            ("初期費用", "92万円\n（端末52＋構築40万）", "約57万円\n（初期5＋端末52万）", "約164〜201万〜\n（端末・構築一式）", "5〜10万円\n（専用端末不要）", False),
            ("月額・年間費", "ソフト0円\n年保守18万円", "ソフト年60万円\n（保守・辞書別）", "年間保守\n26.2〜60万〜", "月4.5〜15万円\n（年54〜180万）", False),
            ("1年目 総コスト", "110万円", "約117万円", "約190〜261万〜", "約59〜190万円", True),
            ("3年 総コスト", "146万円", "約237万円", "約344万円〜", "約167〜550万円", True),
            ("6年 総コスト", "200万円", "約417万円", "約423万円〜", "約329〜1,090万", True),
        ]
        bottom_head = "法定耐用年数（PC 4年／サーバー 5年）と 5年経過後アップグレード込み試算"
        bottom_body = "5年後に新端末入替＋最新版アップグレード（40万＋52万）を行っても当社292万円（既存継続240万円）。\nA社（約469万円）・B社（423万円〜＋更新費）・C社（329万円〜）を大きく下回ります。"

    rows, cols = 6, 5
    tbl_shape = slide.shapes.add_table(rows, cols, Inches(0.60), Inches(1.38), Inches(12.13), Inches(4.18))
    tbl = tbl_shape.table
    for ci, cw in enumerate([2.13, 2.45, 2.55, 2.50, 2.50]):
        tbl.columns[ci].width = Inches(cw)

    for ci, h_text in enumerate(headers):
        bg = accent_col if ci == 1 else C_DARK_BG
        format_cell(
            tbl.cell(0, ci),
            h_text,
            size_pt=14,
            bold=True,
            color=C_WHITE,
            bg=bg,
            align=PP_ALIGN.CENTER if ci >= 1 else PP_ALIGN.LEFT,
            border_hex="1E293B",
            margin_h=0.06,
        )

    for ri, (c0, c1, c2, c3, c4, is_tco) in enumerate(comp_rows, start=1):
        base_bg = C_WHITE if ri % 2 == 1 else C_SUBTLE
        for ci, val in enumerate([c0, c1, c2, c3, c4]):
            is_ours = (ci == 1)
            cell_bg = accent_bg if is_ours else base_bg
            format_cell(
                tbl.cell(ri, ci),
                val,
                size_pt=15 if (is_ours and is_tco) else 14,
                bold=(is_ours or is_tco or ci == 0),
                color=accent_dark if is_ours else C_TEXT,
                bg=cell_bg,
                align=PP_ALIGN.CENTER if ci >= 1 else PP_ALIGN.LEFT,
                margin_h=0.06,
            )

    # 下部：法定耐用年数・5年目買替補足バー
    style_rect(slide, 0.60, 5.70, 12.13, 1.12, fill=accent_bg, border=accent_bd, border_pt=1.2, corner_radius=0.04)
    style_rect(slide, 0.60, 5.70, 0.12, 1.12, fill=accent_col, border=None, rounded=False)
    _, tf_bt = add_textbox(slide, 0.90, 5.76, 11.62, 1.00, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_bt, bottom_head, size_pt=14.5, bold=True, color=accent_dark, line_spacing=1.15, space_after_pt=4, first=True)
    add_para(tf_bt, bottom_body, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.28, space_after_pt=0)


def build_slide_15_dict_overview(prs: Presentation) -> None:
    """P15（2枚分割①）：辞書カスタマイズオプション概要と1件単価（50円/件）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "14 / 辞書カスタマイズオプション ① 概要・料金目安",
        "地域・業界に特化した専用マスタ辞書を、買い切りオプションで事前搭載できます。",
        15,
    )

    # 左カラム：イラスト＋標準辞書との違い
    style_rect(slide, 0.60, 1.48, 4.95, 3.24, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
    add_picture_fitted(slide, "06_dict_custom.png", 0.76, 1.56, 4.63, 3.08)

    style_rect(slide, 0.60, 4.88, 4.95, 1.90, fill=C_BRAND_LIGHT, border=C_BRAND_BORDER, border_pt=1.0, corner_radius=0.04)
    _, tf_diff = add_textbox(slide, 0.82, 4.98, 4.52, 1.70, margin_h=0.0, margin_v=0.0)
    add_para(tf_diff, "初期導入費の標準辞書との違い", size_pt=15, bold=True, color=C_BRAND_DARK, line_spacing=1.18, space_after_pt=8, first=True)
    add_para(
        tf_diff,
        "・標準：自動検出＋お客様支給リストの初期登録\n"
        "・本オプション：地域・業界マスタ辞書を事前搭載",
        size_pt=14,
        bold=False,
        color=C_TEXT,
        line_spacing=1.34,
        space_after_pt=0,
    )

    # 右カラム：提供条件3カード（重複ゼロ）
    conds = [
        (
            "条件 01",
            "買い切り提供（月額課金なし）",
            "導入時または必要時に単発で追加できます。\n毎月のライセンス料は一切発生しません。",
            C_BRAND,
        ),
        (
            "条件 02",
            "あるがまま（AS-IS）でのご提供",
            "弊社整備済みのマスタ辞書を現状有姿にて\n端末へ事前搭載してお渡しします。",
            C_TEAL,
        ),
        (
            "料金目安",
            "1件あたり 50円（目安：400件 2万円）",
            "件数に応じた明快な単価設定（例：800件＝4万円）。必要な規模だけ柔軟に追加できます。",
            C_BRAND_DARK,
        ),
    ]
    for i, (tag, head, desc, col) in enumerate(conds):
        y = 1.48 + i * 1.82
        is_price = (i == 2)
        style_rect(
            slide,
            5.82,
            y,
            6.91,
            1.66,
            fill=C_BRAND_LIGHT if is_price else C_WHITE,
            border=col if is_price else C_BORDER,
            border_pt=1.5 if is_price else 1.0,
            corner_radius=0.04,
        )
        style_rect(slide, 5.82, y, 0.12, 1.66, fill=col, border=None, rounded=False)
        add_badge(slide, 6.10, y + 0.16, 1.38, 0.40, tag, fill=col, text_color=C_WHITE, border=None, size_pt=14)
        _, tf_h = add_textbox(slide, 7.62, y + 0.14, 4.96, 0.44, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_h, head, size_pt=15.5, bold=True, color=col, line_spacing=1.15, space_after_pt=0, first=True)
        _, tf_d = add_textbox(slide, 6.10, y + 0.66, 6.42, 0.90, margin_h=0.0, margin_v=0.0)
        add_para(tf_d, desc, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.34, space_after_pt=0, first=True)


def build_slide_16_dict_lineup(prs: Presentation) -> None:
    """P16（2枚分割②）：5種マスタ辞書ラインナップ一覧（重複表記を排除）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "15 / 辞書カスタマイズオプション ② 対応ラインナップ（5種）",
        "地名・駅名・企業・医療・学校の5分野から必要なマスタ辞書を選択できます。",
        16,
    )

    rows, cols = 6, 3
    tbl_shape = slide.shapes.add_table(rows, cols, Inches(0.60), Inches(1.48), Inches(12.13), Inches(4.24))
    tbl = tbl_shape.table
    for ci, w_in in enumerate([3.20, 3.00, 5.93]):
        tbl.columns[ci].width = Inches(w_in)

    for ci, h_text in enumerate(["辞書オプション名", "基本価格（1件50円目安）", "主な用途・対象イメージ"]):
        format_cell(
            tbl.cell(0, ci),
            h_text,
            size_pt=14.5,
            bold=True,
            color=C_WHITE,
            bg=C_DARK_BG,
            align=PP_ALIGN.CENTER if ci == 1 else PP_ALIGN.LEFT,
            border_hex="1E293B",
        )

    dict_rows = [
        ("地名辞書", "2万円〜", "対象エリアの町名・字名・地域通称の網羅検出"),
        ("駅名辞書", "2万円〜", "沿線・近隣エリアの鉄道駅名・最寄り表記の検出"),
        ("会社名辞書", "2万円〜", "地域企業・地場取引先・関連法人名称の一括検出"),
        ("医療機関名辞書", "2万円〜", "病院・クリニック・診療所・薬局名の網羅検出"),
        ("小中高大学校名辞書", "2万円〜", "近隣の小学校・中学校・高校・大学名の検出"),
    ]
    for ri, (d_name, d_price, d_desc) in enumerate(dict_rows, start=1):
        bg = C_WHITE if ri % 2 == 1 else C_SUBTLE
        format_cell(tbl.cell(ri, 0), d_name, size_pt=15, bold=True, color=C_TEXT, bg=bg)
        format_cell(tbl.cell(ri, 1), d_price, size_pt=15.5, bold=True, color=C_BRAND_DARK, bg=bg, align=PP_ALIGN.CENTER)
        format_cell(tbl.cell(ri, 2), d_desc, size_pt=14, bold=False, color=C_TEXT_SUB, bg=bg)

    # 下部補足バー（P13と重複させず継続更新の案内のみ記載）
    style_rect(slide, 0.60, 5.94, 12.13, 0.84, fill=C_SUBTLE, border=C_BORDER_STRONG, border_pt=1.0, corner_radius=0.05)
    _, tf_n = add_textbox(slide, 0.86, 6.00, 11.60, 0.72, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_n,
        "※導入後の継続的な辞書更新をご希望の場合は、次頁の「更新辞書データ送付（USB）」をご利用ください。",
        size_pt=14,
        bold=False,
        color=C_TEXT_SUB,
        line_spacing=1.25,
        space_after_pt=0,
        first=True,
    )


def build_slide_17_maintenance(prs: Presentation) -> None:
    """P17：分離型保守オプション（各保守メニューにダミーイラスト枠を配置）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "16 / 保守オプション（分離型・任意選択）",
        "必要な項目だけを選べる分離型保守で、故障対策と辞書更新を低負担で支えます。",
        17,
        note_text="※OS・AI基盤の刷新は5年経過後アップグレードプランで対応（標準プラン）。保守の個別調整も承ります。",
    )

    # 左カード：保守① 代替機提供保証
    style_rect(slide, 0.60, 1.46, 5.92, 4.10, fill=C_WHITE, border=C_BORDER, border_pt=1.1, corner_radius=0.04)
    style_rect(slide, 0.60, 1.46, 5.92, 0.08, fill=C_BRAND, border=None, rounded=False)
    add_badge(slide, 0.84, 1.66, 2.08, 0.38, "保守オプション ①", fill=C_BRAND_LIGHT, text_color=C_BRAND, border=C_BRAND_BORDER, size_pt=14)
    add_dummy_illustration_box(
        slide,
        0.84,
        2.12,
        5.44,
        1.04,
        "代替機手配・返却時初期化",
        "故障時の代替機納品と返却時の暗号鍵破棄・完全初期化",
        accent=C_BRAND,
    )
    _, tf_m1 = add_textbox(slide, 0.84, 3.24, 5.44, 2.22, margin_h=0.0, margin_v=0.0)
    add_para(tf_m1, "故障修理時の代替機提供保証", size_pt=16, bold=True, color=C_TEXT, line_spacing=1.18, space_after_pt=4, first=True)
    add_para(tf_m1, "月額 5,000円（ハイエンド 10,000円）", size_pt=14.5, bold=True, color=C_BRAND_DARK, line_spacing=1.18, space_after_pt=8)
    add_para(
        tf_m1,
        "・故障受付後に代替機を調達・設定し納品（10〜14営業日）。\n"
        "・故障時実費：代替機 月20,000円＋メーカー修理実費。\n"
        "・返却時は暗号化鍵の破棄と完全初期化を必ず実施します。",
        size_pt=14,
        bold=False,
        color=C_TEXT_SUB,
        line_spacing=1.28,
        space_after_pt=0,
    )

    # 右カード：保守② 更新辞書データ送付（USB）
    style_rect(slide, 6.81, 1.46, 5.92, 4.10, fill=C_WHITE, border=C_BORDER, border_pt=1.1, corner_radius=0.04)
    style_rect(slide, 6.81, 1.46, 5.92, 0.08, fill=C_TEAL, border=None, rounded=False)
    add_badge(slide, 7.05, 1.66, 2.08, 0.38, "保守オプション ②", fill=C_TEAL_LIGHT, text_color=C_TEAL, border=C_TEAL_BORDER, size_pt=14)
    add_dummy_illustration_box(
        slide,
        7.05,
        2.12,
        5.44,
        1.04,
        "更新辞書USB送付・画面取込",
        "最新辞書を専用USBで郵送し、お客様画面から取り込み",
        accent=C_TEAL,
    )
    _, tf_m2 = add_textbox(slide, 7.05, 3.24, 5.44, 2.22, margin_h=0.0, margin_v=0.0)
    add_para(tf_m2, "更新辞書データ送付（USB）", size_pt=16, bold=True, color=C_TEXT, line_spacing=1.18, space_after_pt=4, first=True)
    add_para(tf_m2, "月額 10,000円（全モデル一律）", size_pt=14.5, bold=True, color=C_TEAL, line_spacing=1.18, space_after_pt=8)
    add_para(
        tf_m2,
        "・新しい職員名・取引先名・地域名称を反映した更新辞書を作成し、専用USBにて送付します。\n"
        "・専用USBからお客様側で取り込む方式（訪問作業なし）。\n"
        "・辞書作成の負担を抑えて検出精度を最新に維持できます。",
        size_pt=14,
        bold=False,
        color=C_TEXT_SUB,
        line_spacing=1.28,
        space_after_pt=0,
    )

    # 下部：月額保守の目安サマリーバー
    style_rect(slide, 0.60, 5.72, 12.13, 1.08, fill=C_BRAND_LIGHT, border=C_BRAND_BORDER, border_pt=1.1, corner_radius=0.04)
    _, tf_sum = add_textbox(slide, 0.88, 5.78, 11.58, 0.96, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_sum, "月額保守の目安（必要なメニューだけを選択可能）", size_pt=15, bold=True, color=C_BRAND_DARK, line_spacing=1.18, space_after_pt=6, first=True)
    add_mixed_para(
        tf_sum,
        [
            ("保証のみ： ", 14, False, C_TEXT),
            ("月 5,000円〜　　", 15, True, C_BRAND_DARK),
            ("主力フル保守： ", 14, False, C_TEXT),
            ("月 15,000円　　", 15, True, C_BRAND_DARK),
            ("ハイエンドフル保守： ", 14, False, C_TEXT),
            ("月 20,000円", 15, True, C_BRAND_DARK),
        ],
        line_spacing=1.2,
        space_after_pt=0,
    )


def build_slide_18_spot_training(prs: Presentation) -> None:
    """P18：スポット導入支援研修（オンライン・ダミーイラスト枠付き）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "17 / スポット導入支援研修（任意）",
        "規程整備や現場定着を後押しする単発の個別研修もご用意しています。",
        18,
    )

    # 上部左：価格ヒーローカード
    style_rect(slide, 0.60, 1.48, 7.65, 1.66, fill=C_BRAND_LIGHT, border=C_BRAND, border_pt=1.6, corner_radius=0.04)
    add_badge(slide, 0.86, 1.68, 2.20, 0.40, "任意スポット支援", fill=C_BRAND, text_color=C_WHITE, border=None, size_pt=14)
    _, tf_hero = add_textbox(slide, 0.86, 2.16, 7.15, 0.88, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_mixed_para(
        tf_hero,
        [
            ("スポット導入支援研修　", 20, True, C_BRAND_DARK),
            ("2時間 60,000円", 21, True, C_BRAND),
        ],
        line_spacing=1.18,
        space_after_pt=4,
        first=True,
    )
    add_para(tf_hero, "オンライン個別指導・必要なタイミングでの単発利用可", size_pt=14, bold=True, color=C_TEXT_SUB, line_spacing=1.15, space_after_pt=0)

    # 上部右：オンライン研修ダミーイラスト枠
    add_dummy_illustration_box(
        slide,
        8.52,
        1.48,
        4.21,
        1.66,
        "オンライン個別研修",
        "画面共有で規程整備・現場定着を\n伴走指導するイメージ",
        accent=C_BRAND,
    )

    # 中段：支援内容3カード
    items = [
        (
            "支援 01",
            "運用規程の個別カスタマイズ",
            "JDLA推奨規程をベースに、貴社の業種・委託契約・監査要件に合わせた個別整備を支援します。",
            C_BRAND,
        ),
        (
            "支援 02",
            "現場ワークフローへの定着設計",
            "担当者間の役割分担、USB受け渡し手順、目視チェックの運用ルールなど、現場で無理なく回る手順を整理します。",
            C_TEAL,
        ),
        (
            "支援 03",
            "追加の操作・生成AI活用指導",
            "新任担当者向けの追加操作レクチャーや、安全化済みデータをクラウドAIで分析する実践的な活用法を指導します。",
            C_BRAND_DARK,
        ),
    ]
    cw = 3.85
    cgap = 0.29
    for i, (tag, head, desc, col) in enumerate(items):
        x = 0.60 + i * (cw + cgap)
        style_rect(slide, x, 3.30, cw, 2.40, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
        style_rect(slide, x, 3.30, cw, 0.08, fill=col, border=None, rounded=False)
        add_badge(slide, x + 0.22, 3.52, 1.32, 0.40, tag, fill=C_SUBTLE, text_color=col, border=C_BORDER, size_pt=14)
        _, tf_i = add_textbox(slide, x + 0.22, 4.02, cw - 0.44, 1.58, margin_h=0.0, margin_v=0.0)
        add_para(tf_i, head, size_pt=15.5, bold=True, color=C_TEXT, line_spacing=1.2, space_after_pt=6, first=True)
        add_para(tf_i, desc, size_pt=14, bold=False, color=C_TEXT_SUB, line_spacing=1.30, space_after_pt=0)

    # 下部補足バー
    style_rect(slide, 0.60, 5.84, 12.13, 0.98, fill=C_SUBTLE, border=C_BORDER_STRONG, border_pt=1.0, corner_radius=0.05)
    _, tf_n = add_textbox(slide, 0.84, 5.90, 11.65, 0.86, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_n,
        "※AI運用規程は一般社団法人日本ディープラーニング協会（JDLA）「AI利用規程（例）【解説付き】」を推奨。\n"
        "※標準の運用規程整備ガイドと初回操作研修は初期導入費に含まれており、原則は自走運用を推奨しています。",
        size_pt=14,
        bold=False,
        color=C_TEXT_SUB,
        line_spacing=1.28,
        space_after_pt=0,
        first=True,
    )


def build_slide_19_trial_flow(prs: Presentation) -> None:
    """P19（2枚分割①）：無料事前確認の進め方."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "18 / 導入前の無料事前確認 ① 進め方",
        "ご契約前に「架空サンプル10ファイル」で安全化の仕上がりを無料確認できます。",
        19,
    )

    # 左カラム：3ステップ
    trial_steps = [
        ("STEP 1", "架空の業務サンプル（10ファイル）をご送付", "普段扱う日報・相談記録・面談メモ等の形式に近い架空データをお送りいただきます。"),
        ("STEP 2", "弊社環境で安全化処理を実施・結果をご返却", "実際に AI CleanGate の標準プロセスで無害化・抽象化したテキストをお戻しします。"),
        ("STEP 3", "オンライン無料相談（1時間）でご説明", "変換結果の読みやすさや外部AIでの活用イメージ、最適なプランを一緒に確認します。"),
    ]
    for i, (st, head, desc) in enumerate(trial_steps):
        y = 1.48 + i * 1.82
        style_rect(slide, 0.60, y, 6.85, 1.66, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
        style_rect(slide, 0.60, y, 0.12, 1.66, fill=C_BRAND, border=None, rounded=False)
        add_badge(slide, 0.88, y + 0.16, 1.32, 0.40, st, fill=C_BRAND, text_color=C_WHITE, border=None, size_pt=14)
        _, tf_h = add_textbox(slide, 2.34, y + 0.14, 4.96, 0.44, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_h, head, size_pt=15, bold=True, color=C_TEXT, line_spacing=1.15, space_after_pt=0, first=True)
        _, tf_d = add_textbox(slide, 0.88, y + 0.66, 6.40, 0.90, margin_h=0.0, margin_v=0.0)
        add_para(tf_d, desc, size_pt=14, bold=False, color=C_TEXT_SUB, line_spacing=1.34, space_after_pt=0, first=True)

    # 右カラム：イラスト
    style_rect(slide, 7.72, 1.48, 5.01, 5.30, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
    add_picture_fitted(slide, "07_trial_support.png", 7.88, 1.62, 4.69, 5.02)


def build_slide_20_trial_points(prs: Presentation) -> None:
    """P20（2枚分割②）：確認できる3ポイントと実データ送付不可のお約束（ダミーイラスト枠付き）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "19 / 導入前の無料事前確認 ② 確認ポイントと安全上のお約束",
        "導入前に確認できる3つのポイントと、サンプル送付時のお約束です。",
        20,
    )

    # 上段：確認できる3ポイント
    points = [
        ("確認 01", "文章の自然さと分析価値", "抽象化後の文章が、外部の生成AIで傾向分析や要約に十分機能するかを実物で確認できます。", C_BRAND),
        ("確認 02", "自社特有の語句への対応力", "業界用語や地域・業務特有の言い回しがどのように処理・保護されるかを把握できます。", C_TEAL),
        ("確認 03", "現場での確認負荷イメージ", "担当者が最終目視確認を行う際の分かりやすさや所要感をご自身の目で確認できます。", C_BRAND_DARK),
    ]
    cw = 3.85
    cgap = 0.29
    for i, (tag, head, desc, col) in enumerate(points):
        x = 0.60 + i * (cw + cgap)
        style_rect(slide, x, 1.50, cw, 2.86, fill=C_BRAND_LIGHT if i == 0 else C_WHITE, border=C_BRAND_BORDER if i == 0 else C_BORDER, border_pt=1.1, corner_radius=0.04)
        style_rect(slide, x, 1.50, cw, 0.08, fill=col, border=None, rounded=False)
        add_badge(slide, x + 0.22, 1.74, 1.32, 0.40, tag, fill=col, text_color=C_WHITE, border=None, size_pt=14)
        _, tf = add_textbox(slide, x + 0.22, 2.28, cw - 0.44, 1.94, margin_h=0.0, margin_v=0.0)
        add_para(tf, head, size_pt=16, bold=True, color=col, line_spacing=1.22, space_after_pt=10, first=True)
        add_para(tf, desc, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.38, space_after_pt=0)

    # 下段左：実データ送付不可の大切なお約束
    style_rect(slide, 0.60, 4.60, 8.15, 2.18, fill=C_AMBER_LIGHT, border=C_AMBER_BORDER, border_pt=1.6, corner_radius=0.04)
    style_rect(slide, 0.60, 4.60, 0.14, 2.18, fill=C_AMBER, border=None, rounded=False)
    _, tf_am = add_textbox(slide, 0.94, 4.74, 7.62, 1.90, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_am, "安全上の大切なお約束（実データ送付不可）", size_pt=17, bold=True, color=C_AMBER, line_spacing=1.2, space_after_pt=8, first=True)
    add_para(
        tf_am,
        "実在の個人情報・機密情報を含む実データの送付はお受けしておりません。\n"
        "無料事前確認では、必ず架空の氏名・社名・住所・数値に置き換えたサンプルデータ（10ファイル）をご送付ください。",
        size_pt=14,
        bold=False,
        color=C_TEXT,
        line_spacing=1.38,
        space_after_pt=0,
    )

    # 下段右：実データNG→架空サンプル変換イメージ（ダミーイラスト枠）
    add_dummy_illustration_box(
        slide,
        9.00,
        4.60,
        3.73,
        2.18,
        "架空データ変換",
        "実データ送付NG ×\n→ 架空の氏名・住所へ\n置き換えた10ファイル ○",
        accent=C_AMBER,
    )


def _build_faq_page(prs: Presentation, *, tracker: str, title: str, page_num: int, faqs: list[tuple[str, str]], accent: RGBColor) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(slide, tracker, title, page_num)

    for i, (q_text, a_text) in enumerate(faqs):
        y = 1.48 + i * 1.82
        style_rect(slide, 0.60, y, 12.13, 1.66, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
        style_rect(slide, 0.60, y, 0.12, 1.66, fill=accent, border=None, rounded=False)
        _, tf = add_textbox(slide, 0.92, y + 0.14, 11.60, 1.40, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf, q_text, size_pt=15.5, bold=True, color=accent, line_spacing=1.2, space_after_pt=8, first=True)
        add_para(tf, "A. " + a_text, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.34, space_after_pt=0)


def build_slide_21_faq_1(prs: Presentation) -> None:
    _build_faq_page(
        prs,
        tracker="20 / よくある質問と答え（1 / 2）",
        title="導入検討・社内決裁・監査確認の際によくいただくご質問（セキュリティ・導入形態）",
        page_num=21,
        faqs=[
            (
                "Q1. クラウドAIに個人情報が送信されることはありませんか？",
                "生データは外部通信を遮断した専用端末内でのみ処理します。外部の生成AIへ投入するのは、無害化と担当者の最終確認を終えたデータのみです。",
            ),
            (
                "Q2. 自動処理で100%確実に個人情報が消えますか？",
                "いかなる自動処理も100%保証はできません。多段階の自動チェックに加え、人間の最終目視確認と承認記録を組み合わせて漏洩リスクを極小化します。",
            ),
            (
                "Q3. 今ある社内PCにソフトだけ入れることはできますか？",
                "セキュリティ品質と安定稼働を担保するため既存PCへの導入は行っておらず、設定済みの専用端末一式でのご提供となります。",
            ),
        ],
        accent=C_BRAND_DARK,
    )


def build_slide_22_faq_2(prs: Presentation) -> None:
    _build_faq_page(
        prs,
        tracker="21 / よくある質問と答え（2 / 2）",
        title="導入検討・社内決裁・監査確認の際によくいただくご質問（運用・対応範囲）",
        page_num=22,
        faqs=[
            (
                "Q4. IT専任の担当者がいなくても運用できますか？",
                "日常操作は専用1画面で完結する設計です。更新辞書データをUSBでお届けするサービスもあり、画面から取り込むだけで辞書を最新に保てます。",
            ),
            (
                "Q5. どのようなファイル形式に対応していますか？",
                "テキスト文書（.txt）、CSV、Word（.docx）、Excel（.xlsx）、テキスト抽出可能なPDFに対応しています（※紙書類・画像のOCRは非対象）。",
            ),
            (
                "Q6. 遠方でも導入やサポートをお願いできますか？",
                "大阪近隣府県を中心に日本全国へ対応しています。無料事前確認・個別相談・スポット導入支援研修はいずれもオンラインで実施可能です。",
            ),
        ],
        accent=C_TEAL,
    )


def build_slide_23_closing(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "22 / 導入の流れ・ご相談窓口",
        "無料事前確認またはオンライン個別相談から、貴社に合う導入の形を整理します。",
        23,
    )

    # 上段：4ステップ導入フロー
    flow = [
        ("STEP 1", "無料事前確認", "架空10ファイルで安全化の仕上がりを無料体験"),
        ("STEP 2", "オンライン相談", "1時間の無料相談で対象業務と最適プランを整理"),
        ("STEP 3", "端末手配・構築", "専用端末の調達、環境設定、固有辞書の初期設計"),
        ("STEP 4", "納品・運用開始", "規程整備ガイドと初回操作研修を経て現場定着"),
    ]
    fw = 2.84
    fgap = 0.256
    for i, (st, head, desc) in enumerate(flow):
        x = 0.60 + i * (fw + fgap)
        style_rect(slide, x, 1.48, fw, 2.36, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
        add_badge(
            slide,
            x + 0.18,
            1.68,
            1.28,
            0.40,
            st,
            fill=C_BRAND if i < 2 else C_TEAL,
            text_color=C_WHITE,
            border=None,
            size_pt=14,
        )
        _, tf = add_textbox(slide, x + 0.18, 2.20, fw - 0.36, 1.54, margin_h=0.0, margin_v=0.0)
        add_para(tf, head, size_pt=15.5, bold=True, color=C_TEXT, line_spacing=1.18, space_after_pt=8, first=True)
        add_para(tf, desc, size_pt=14, bold=False, color=C_TEXT_SUB, line_spacing=1.32, space_after_pt=0)
        if i < 3:
            add_arrow_right(slide, x + fw + 0.04, 2.52, 0.17, 0.24, color=C_BORDER_STRONG)

    # 下段：ダークネイビーお問い合わせパネル
    style_rect(slide, 0.60, 4.06, 12.13, 2.72, fill=C_DARK_BG, border=None, corner_radius=0.04)
    style_rect(slide, 0.60, 4.06, 0.14, 2.72, fill=C_BRAND, border=None, rounded=False)

    _, tf_left = add_textbox(slide, 1.00, 4.26, 6.75, 2.32, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_left, "まずは「現状の整理」からお気軽にご相談ください", size_pt=18.5, bold=True, color=C_WHITE, line_spacing=1.24, space_after_pt=12, first=True)
    add_para(
        tf_left,
        "「どの業務データから試すべきか」「自社規程とどう整合させるか」といった検討段階のご相談も歓迎しています。導入後の定着支援や体験型研修・伴走支援まで一貫してサポートします。",
        size_pt=14,
        bold=False,
        color=C_TEXT_LIGHT,
        line_spacing=1.40,
        space_after_pt=0,
    )

    # 右側窓口ボックス
    style_rect(slide, 7.98, 4.26, 4.48, 2.32, fill=C_DARK_CARD, border=RGBColor(0x33, 0x41, 0x55), border_pt=1.0, corner_radius=0.05)
    _, tf_right = add_textbox(slide, 8.20, 4.38, 4.04, 2.08, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_right, "ご相談・無料事前確認 窓口", size_pt=14, bold=True, color=RGBColor(0x93, 0xC5, 0xFD), line_spacing=1.18, space_after_pt=6, first=True)
    add_para(tf_right, "合同会社朝吉システムズ", size_pt=17, bold=True, color=C_WHITE, line_spacing=1.18, space_after_pt=10)
    add_para(
        tf_right,
        "・対応エリア：大阪近隣〜日本全国\n・相談形式：オンライン（1時間無料）\n・事前確認：架空10ファイル無料",
        size_pt=14,
        bold=False,
        color=C_TEXT_LIGHT,
        line_spacing=1.35,
        space_after_pt=0,
    )


def build_presentation(output_path: Path = OUTPUT_PATH) -> Path:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)

    build_slide_01_cover(prs)
    build_slide_02_background(prs)
    build_slide_03_purpose(prs)
    build_slide_04_feature_architecture(prs)
    build_slide_05_feature_process(prs)
    build_slide_06_feature_appliance(prs)
    build_slide_07_demo_flow(prs)
    build_slide_08_demo_safety(prs)
    build_slide_09_benefits(prs)
    build_slide_10_use_cases_formats(prs)
    build_slide_11_models(prs)
    _build_plan_features_slide(prs, is_direct=False, page_num=12)
    _build_pricing_slide(prs, is_direct=False, page_num=13)
    _build_tco_comparison_slide(prs, is_direct=False, page_num=14)
    # 非表示スライド（直販プラン切替用 3枚）
    _build_plan_features_slide(prs, is_direct=True, page_num=12)
    _build_pricing_slide(prs, is_direct=True, page_num=13)
    _build_tco_comparison_slide(prs, is_direct=True, page_num=14)
    build_slide_15_dict_overview(prs)
    build_slide_16_dict_lineup(prs)
    build_slide_17_maintenance(prs)
    build_slide_18_spot_training(prs)
    build_slide_19_trial_flow(prs)
    build_slide_20_trial_points(prs)
    build_slide_21_faq_1(prs)
    build_slide_22_faq_2(prs)
    build_slide_23_closing(prs)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_path))
    return output_path


if __name__ == "__main__":
    out = build_presentation()
    print(f"Generated: {out}")
