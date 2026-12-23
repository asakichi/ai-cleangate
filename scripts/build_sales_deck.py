#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI CleanGate 営業用プレゼンテーション資料（16:9 PowerPoint）自動生成スクリプト

出力先:
  docs/AI_CleanGate_営業提案資料.pptx

設計方針:
  - 技術的な詳細機能名・内部サービス名・OS名・ハード詳細スペックを完全秘匿
  - 顧客にとって重要な「背景・目的・特徴・効果・プラン・価格透明性・保守・FAQ」に集中
  - 肯定表現ベース（他社比較・不安煽り・誇張表現を排除）
  - 朝吉デザインシステム準拠（清潔感・高コントラスト・十分な呼吸空間）
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt


PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_PATH = PROJECT_ROOT / "docs" / "AI_CleanGate_営業提案資料.pptx"
ASSETS_DIR = PROJECT_ROOT / "docs" / "assets"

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
TOTAL_SLIDES = 14


def add_picture_fitted(slide, image_name: str, left: float, top: float, box_w: float, box_h: float):
    """アスペクト比を維持したまま指定枠内の中央に画像を配置する."""
    img_path = ASSETS_DIR / image_name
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


# ==============================================================================
# 低レベル XML・装飾ヘルパー
# ==============================================================================
def set_font(run, size_pt: float, bold: bool = False, color: RGBColor = C_TEXT, font_name: str = FONT_JP) -> None:
    """Latin / EastAsian / ComplexScript すべてに明示フォントを設定する."""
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
    size_pt: float = 13,
    bold: bool = False,
    color: RGBColor = C_TEXT,
    align: PP_ALIGN = PP_ALIGN.LEFT,
    line_spacing: float = 1.35,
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
    line_spacing: float = 1.35,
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
    size_pt: float = 10.5,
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
    size_pt: float = 11.5,
    bold: bool = False,
    color: RGBColor = C_TEXT,
    bg: RGBColor | None = C_WHITE,
    align: PP_ALIGN = PP_ALIGN.LEFT,
    border_hex: str = "E4E4E7",
) -> None:
    if bg is not None:
        cell.fill.solid()
        cell.fill.fore_color.rgb = bg
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    cell.margin_left = Inches(0.12)
    cell.margin_right = Inches(0.10)
    cell.margin_top = Inches(0.06)
    cell.margin_bottom = Inches(0.06)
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
            line_spacing=1.22,
            space_after_pt=0,
            first=(idx == 0),
        )


# ==============================================================================
# 共通ヘッダー・フッター
# ==============================================================================
def add_chrome(slide, tracker: str, title: str, page_num: int, note_text: str = "") -> None:
    set_slide_bg(slide, C_BG)

    # 上部アクセント細ライン
    style_rect(slide, 0.0, 0.0, 13.333, 0.07, fill=C_BRAND, border=None, rounded=False)

    # トラッカー
    _, tf_tr = add_textbox(slide, 0.72, 0.28, 9.0, 0.30, margin_h=0.0, margin_v=0.0)
    add_para(tf_tr, tracker, size_pt=11.5, bold=True, color=C_BRAND, line_spacing=1.1, space_after_pt=0, first=True)

    # 右上ブランド表示
    _, tf_br = add_textbox(slide, 10.3, 0.28, 2.31, 0.30, margin_h=0.0, margin_v=0.0)
    add_para(
        tf_br,
        "AI CleanGate",
        size_pt=11,
        bold=True,
        color=C_TEXT_MUTED,
        align=PP_ALIGN.RIGHT,
        line_spacing=1.1,
        space_after_pt=0,
        first=True,
    )

    # アクションタイトル（1行で明快に表示）
    _, tf_ti = add_textbox(slide, 0.72, 0.62, 11.89, 0.62, margin_h=0.0, margin_v=0.02)
    add_para(tf_ti, title, size_pt=19.5, bold=True, color=C_TEXT, line_spacing=1.2, space_after_pt=0, first=True)

    # 区切り線
    style_rect(slide, 0.72, 1.38, 11.89, 0.015, fill=C_BORDER, border=None, rounded=False)

    # フッター
    _, tf_ft = add_textbox(slide, 0.72, 7.04, 10.2, 0.28, margin_h=0.0, margin_v=0.0)
    footer_left = note_text if note_text else "合同会社朝吉システムズ ｜ AI CleanGate ご提案資料"
    add_para(tf_ft, footer_left, size_pt=9.5, bold=False, color=C_TEXT_MUTED, line_spacing=1.1, space_after_pt=0, first=True)

    _, tf_pg = add_textbox(slide, 11.3, 7.04, 1.31, 0.28, margin_h=0.0, margin_v=0.0)
    add_para(
        tf_pg,
        f"{page_num} / {TOTAL_SLIDES}",
        size_pt=9.5,
        bold=True,
        color=C_TEXT_MUTED,
        align=PP_ALIGN.RIGHT,
        line_spacing=1.1,
        space_after_pt=0,
        first=True,
    )


# ==============================================================================
# 各スライド構築（通常表示14枚＋直販スキップ2枚＝物理16枚）
# ==============================================================================
def build_slide_01_cover(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_bg(slide, C_DARK_BG)

    # 左端アクセントバー
    style_rect(slide, 0.0, 0.0, 0.22, 7.5, fill=C_BRAND, border=None, rounded=False)

    # 右側：クリーンゲート・イラストビジュアル（ダーク背景溶け込み）
    add_picture_fitted(slide, "01_cover_cleangate.png", 8.05, 0.68, 4.75, 4.75)

    # 右下：3つのコアステップミニカード（横並び）
    mini_steps = [
        ("01", "物理隔離端末", C_BRAND),
        ("02", "多段階安全化", C_TEAL),
        ("03", "人間確認・記録", RGBColor(0x38, 0xBD, 0xF8)),
    ]
    mw = 1.50
    mgap = 0.12
    for i, (num, label, col) in enumerate(mini_steps):
        mx = 8.06 + i * (mw + mgap)
        style_rect(slide, mx, 5.56, mw, 0.96, fill=C_DARK_CARD, border=RGBColor(0x33, 0x41, 0x55), border_pt=0.9, corner_radius=0.08)
        style_rect(slide, mx, 5.56, mw, 0.06, fill=col, border=None, rounded=False)
        _, tf_m = add_textbox(slide, mx + 0.08, 5.70, mw - 0.16, 0.76, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_m, f"STEP {num}", size_pt=9, bold=True, color=col, align=PP_ALIGN.CENTER, line_spacing=1.1, space_after_pt=3, first=True)
        add_para(tf_m, label, size_pt=10.5, bold=True, color=C_WHITE, align=PP_ALIGN.CENTER, line_spacing=1.15, space_after_pt=0)

    # 左側メインタイトル群
    add_badge(
        slide,
        0.95,
        1.35,
        2.95,
        0.40,
        "AI 安全活用基盤 ご提案資料",
        fill=RGBColor(0x1E, 0x3A, 0x8A),
        text_color=RGBColor(0xBF, 0xDB, 0xFE),
        border=RGBColor(0x3B, 0x82, 0xF6),
        size_pt=11.5,
    )

    _, tf_title = add_textbox(slide, 0.95, 2.00, 7.0, 1.30, margin_h=0.0, margin_v=0.0)
    add_para(tf_title, "AI CleanGate", size_pt=44, bold=True, color=C_WHITE, line_spacing=1.08, space_after_pt=0, first=True)

    _, tf_sub = add_textbox(slide, 0.95, 3.22, 6.9, 1.45, margin_h=0.0, margin_v=0.0)
    add_para(
        tf_sub,
        "機密・個人情報を守ったまま、\n最新の生成AIを安心して業務に活かす専用安全基盤",
        size_pt=19.5,
        bold=False,
        color=C_TEXT_LIGHT,
        line_spacing=1.45,
        space_after_pt=0,
        first=True,
    )

    # 下部区切り線と会社情報
    style_rect(slide, 0.95, 5.42, 6.7, 0.02, fill=RGBColor(0x33, 0x41, 0x55), border=None, rounded=False)
    _, tf_co = add_textbox(slide, 0.95, 5.68, 6.8, 0.95, margin_h=0.0, margin_v=0.0)
    add_para(tf_co, "合同会社朝吉システムズ", size_pt=16, bold=True, color=C_WHITE, line_spacing=1.25, space_after_pt=4, first=True)
    add_para(
        tf_co,
        "対応エリア：大阪近隣府県を中心に日本全国対応",
        size_pt=11.5,
        bold=False,
        color=RGBColor(0x94, 0xA3, 0xB8),
        line_spacing=1.25,
        space_after_pt=0,
    )


def build_slide_02_background(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "01 / 背景",
        "現場に蓄積された貴重な記録ほど、機密保護の壁と手作業の限界でAI活用が止まっています。",
        2,
    )

    # 左カラム：ジレンマイラスト＋一次情報の例
    style_rect(slide, 0.72, 1.72, 5.45, 4.22, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
    add_picture_fitted(slide, "02_bg_dilemma.png", 0.90, 1.82, 5.09, 3.05)

    # イラスト下部に一次情報の3ピル
    pills = ["相談記録・面談カルテ", "営業報告・審査メモ・日報", "苦情・問い合わせ・アンケート"]
    style_rect(slide, 0.92, 4.96, 5.05, 0.84, fill=C_BRAND_LIGHT, border=C_BRAND_BORDER, border_pt=0.8, corner_radius=0.06)
    _, tf_p = add_textbox(slide, 1.06, 5.02, 4.78, 0.72, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_p, "現場に眠る価値ある一次情報の例", size_pt=10.5, bold=True, color=C_BRAND_DARK, line_spacing=1.15, space_after_pt=3, first=True)
    add_para(tf_p, "・" + "  ／  ".join(pills), size_pt=10, bold=False, color=C_TEXT, line_spacing=1.25, space_after_pt=0)

    # 右カラム：活用を阻む2つの構造的な壁
    wall_cards = [
        (
            1.72,
            "壁 1 ： 機密・個人情報保護の制約",
            "氏名・住所・連絡先・具体的な取引状況や相談背景が含まれるため、社内規程や契約・コンプライアンス上、外部の生成AIへそのまま入力できない。",
        ),
        (
            3.94,
            "壁 2 ： 手作業による加工・分析の限界",
            "限られた人員で数百〜数千件の記録を目視で黒塗り・書き換えする工数は確保できず、結果として横断分析や報告書への活用が進まない。",
        ),
    ]
    for top_y, heading, body in wall_cards:
        style_rect(slide, 6.45, top_y, 6.16, 2.00, fill=C_WHITE, border=C_AMBER_BORDER, border_pt=1.2, corner_radius=0.04)
        style_rect(slide, 6.45, top_y, 0.10, 2.00, fill=C_AMBER, border=None, rounded=False)
        _, tf_w = add_textbox(slide, 6.75, top_y + 0.20, 5.66, 1.62, margin_h=0.0, margin_v=0.0)
        add_para(tf_w, heading, size_pt=14.5, bold=True, color=C_AMBER, line_spacing=1.2, space_after_pt=10, first=True)
        add_para(tf_w, body, size_pt=12.5, bold=False, color=C_TEXT, line_spacing=1.48, space_after_pt=0)

    # 下部テイクアウェイバー
    style_rect(slide, 0.72, 6.14, 11.89, 0.68, fill=C_SUBTLE, border=C_BORDER_STRONG, border_pt=1.0, corner_radius=0.05)
    _, tf_tk = add_textbox(slide, 0.96, 6.20, 11.4, 0.56, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_mixed_para(
        tf_tk,
        [
            ("本質的なジレンマ： ", 12.5, True, C_TEXT),
            ("自社の強み（価値の源泉）は現場の生データにあるにもかかわらず、個人情報ゆえにAI活用へブレーキが掛かっています。", 12.5, False, C_TEXT_SUB),
        ],
        line_spacing=1.25,
        space_after_pt=0,
        first=True,
    )


def build_slide_03_purpose(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "02 / 目的",
        "現場の生データを安全なデータへ変換し、最新の生成AIで企業の核心的な価値を引き出します。",
        3,
    )

    # 上部コアメッセージバナー
    style_rect(slide, 0.72, 1.76, 11.89, 1.18, fill=C_BRAND_LIGHT, border=C_BRAND_BORDER, border_pt=1.2, corner_radius=0.04)
    _, tf_top = add_textbox(slide, 1.00, 1.84, 11.33, 1.02, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_top,
        "設計思想：「現場の生データを安全に活用できるデータへ変換し、AIによって企業の核心的な価値を引き出す」",
        size_pt=14.5,
        bold=True,
        color=C_BRAND_DARK,
        line_spacing=1.22,
        space_after_pt=5,
        first=True,
    )
    add_para(
        tf_top,
        "AIで価値を生み出す鍵は、現場の生データから自社の強みを抽出することにあります。個人情報ゆえのブレーキを外し、最新のクラウドAIを存分に活用できる状態をつくります。",
        size_pt=11.8,
        bold=False,
        color=C_TEXT,
        line_spacing=1.32,
        space_after_pt=0,
    )

    # 3つの目的カード
    cards = [
        (
            "01",
            "生データを外部に出さない\n安全基盤の確立",
            "機密情報や個人情報を外部ネットワークへ送らない独立環境で前処理を行い、社内規程や委託契約の要件に沿った安心の運用基盤を整えます。",
            C_BRAND,
        ),
        (
            "02",
            "最新の法人向け生成AIを\nそのまま業務に活用",
            "安全化済みのデータは、ChatGPT・Gemini・Microsoft Copilot・Claude など、お客様がご契約中の最新クラウドAIへそのまま投入して活用できます。",
            C_TEAL,
        ),
        (
            "03",
            "高額な専用基盤に頼らない\n現実的な投資でスタート",
            "数千万円規模の専用閉域網を構築することなく、中小企業・専門機関・地域団体でも無理なく導入・継続できるコストと運用負荷を実現します。",
            C_BRAND_DARK,
        ),
    ]
    card_w = 3.75
    gap = 0.32
    for i, (num, title_c, desc_c, color_c) in enumerate(cards):
        x = 0.72 + i * (card_w + gap)
        style_rect(slide, x, 3.16, card_w, 3.58, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
        style_rect(slide, x, 3.16, card_w, 0.08, fill=color_c, border=None, rounded=False)
        add_badge(slide, x + 0.24, 3.44, 1.10, 0.34, f"目的 {num}", fill=color_c, text_color=C_WHITE, border=None, size_pt=10.5)
        _, tf_c = add_textbox(slide, x + 0.24, 3.92, card_w - 0.48, 2.65, margin_h=0.0, margin_v=0.0)
        add_para(tf_c, title_c, size_pt=15, bold=True, color=C_TEXT, line_spacing=1.32, space_after_pt=12, first=True)
        add_para(tf_c, desc_c, size_pt=12.5, bold=False, color=C_TEXT_SUB, line_spacing=1.48, space_after_pt=0)


def build_slide_04_feature_architecture(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "03 / 特徴 ① 仕組みの全体像",
        "通信を遮断した専用端末で無害化し、安全確認済みのデータだけを外部AIへ渡します。",
        4,
    )

    # 上段：高精細パノラマ図解（3ゾーン物理エアギャップ）
    style_rect(slide, 0.72, 1.66, 11.89, 2.86, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
    add_picture_fitted(slide, "03_arch_airgap.png", 0.86, 1.74, 11.61, 2.70)

    # 中段：3エリア簡潔解説カード（横並び）
    zones = [
        (
            0.72,
            "エリア 1 ｜ 通常業務エリア",
            "オンライン（社内環境）",
            "日々の相談記録・日報・面談メモなどの原本を作成。対象ファイルのみを専用暗号化USB等へコピーして移動します。",
            C_TEXT_SUB,
            C_WHITE,
            C_BORDER,
        ),
        (
            4.82,
            "エリア 2 ｜ AI CleanGate",
            "完全オフライン（外部通信遮断）",
            "外部通信経路を遮断した独立専用端末内で個人情報・機密情報を除去・抽象化。担当者が最終確認・承認して記録を残します。",
            C_BRAND,
            C_BRAND_LIGHT,
            C_BRAND,
        ),
        (
            8.92,
            "エリア 3 ｜ AI活用・分析エリア",
            "オンライン（法人契約AI）",
            "安全確認済みのデータだけを ChatGPT・Gemini・Copilot・Claude 等へ投入し、傾向分析・報告書・企画立案へ活用します。",
            C_TEAL,
            C_TEAL_LIGHT,
            C_TEAL_BORDER,
        ),
    ]
    w = 3.69
    for x, head, status, desc, accent, bg, border in zones:
        b_pt = 1.8 if accent == C_BRAND else 1.0
        style_rect(slide, x, 4.68, w, 1.54, fill=bg, border=border, border_pt=b_pt, corner_radius=0.04)
        _, tf = add_textbox(slide, x + 0.18, 4.78, w - 0.36, 1.36, margin_h=0.0, margin_v=0.0)
        add_para(tf, head, size_pt=12.2, bold=True, color=accent if accent != C_TEXT_SUB else C_TEXT, line_spacing=1.18, space_after_pt=2, first=True)
        add_para(tf, status, size_pt=9.5, bold=True, color=accent, line_spacing=1.15, space_after_pt=6)
        add_para(tf, desc, size_pt=10.4, bold=False, color=C_TEXT, line_spacing=1.34, space_after_pt=0)

    # 下部補足バー
    style_rect(slide, 0.72, 6.34, 11.89, 0.52, fill=C_WHITE, border=C_BORDER_STRONG, border_pt=1.0, corner_radius=0.05)
    _, tf_bt = add_textbox(slide, 0.95, 6.38, 11.43, 0.44, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_mixed_para(
        tf_bt,
        [
            ("導入のしやすさ： ", 11.5, True, C_BRAND_DARK),
            ("既存の社内ネットワークやクラウド契約へ手を加えず、専用端末を1台設置するだけで安全な運用フローを確立できます。", 11.5, False, C_TEXT),
        ],
        line_spacing=1.2,
        space_after_pt=0,
        first=True,
    )


def build_slide_05_feature_process(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "04 / 特徴 ② 多層安全化プロセス",
        "「3段階チェック＋人間確認」の多層防御で、分析価値と安全性を両立します。",
        5,
    )

    # 左カラム：3段階チェック＋人間確認イラスト
    style_rect(slide, 0.72, 1.76, 5.45, 5.00, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
    add_picture_fitted(slide, "04_security_3step.png", 0.88, 1.92, 5.13, 3.85)
    style_rect(slide, 0.96, 5.92, 4.97, 0.66, fill=C_TEAL_LIGHT, border=C_TEAL_BORDER, border_pt=0.9, corner_radius=0.06)
    _, tf_cap = add_textbox(slide, 1.12, 5.98, 4.65, 0.54, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_cap,
        "自動チェックだけに委ねず、最後に人間が1画面で確認・承認することで漏洩リスクを構造的に極小化します。",
        size_pt=10.3,
        bold=True,
        color=C_TEAL,
        line_spacing=1.3,
        space_after_pt=0,
        first=True,
    )

    # 右カラム：縦3段のゆとりあるステップカード
    steps = [
        (
            "第1段階",
            "定型情報・固有名称の一括除去",
            "氏名・住所・電話番号・メールアドレス等の定型情報に加え、貴社固有の職員名・取引先名・地域名称を専用辞書で一括除去します。",
            C_BRAND,
        ),
        (
            "第2段階",
            "文脈を保った抽象化・仮名化",
            "単なる黒塗りではなく、個人の特定につながる具体表現を「70代男性」「地元中小製造業」「市内商業店舗」等へ変換し、分析価値を残します。",
            C_BRAND_DARK,
        ),
        (
            "第3段階",
            "独立再チェック ＋ 人間確認・承認記録",
            "別観点の自動再チェックで要確認箇所を強調表示。担当者が1画面で最終確認・修正して承認すると、確認日時・担当者情報が自動記録されます。",
            C_TEAL,
        ),
    ]
    for i, (st, head, desc, col) in enumerate(steps):
        y = 1.76 + i * 1.73
        style_rect(slide, 6.45, y, 6.16, 1.54, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
        style_rect(slide, 6.45, y, 0.12, 1.54, fill=col, border=None, rounded=False)
        add_badge(slide, 6.75, y + 0.16, 1.05, 0.30, st, fill=col, text_color=C_WHITE, border=None, size_pt=10)
        _, tf_h = add_textbox(slide, 7.90, y + 0.14, 4.55, 0.34, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_h, head, size_pt=13, bold=True, color=col, line_spacing=1.15, space_after_pt=0, first=True)
        _, tf_b = add_textbox(slide, 6.75, y + 0.56, 5.66, 0.88, margin_h=0.0, margin_v=0.0)
        add_para(tf_b, desc, size_pt=11.3, bold=False, color=C_TEXT, line_spacing=1.38, space_after_pt=0, first=True)


def build_slide_06_feature_appliance(prs: Presentation) -> None:
    """P6：専用端末完結・シンプル運用・対応形式（ゆとりを持たせるためP5から独立）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "05 / 特徴 ③ 専用端末設計と現場定着",
        "専用端末での一式納品と迷わない1画面運用で、IT専任者がいない現場でも安全に定着します。",
        6,
    )

    # 上段：2つの大型設計カード
    top_cards = [
        (
            0.72,
            "POINT 01",
            "既存PCを流用しない「専用端末」での一式納品",
            "汎用PCの流用では、意図しない通信復帰・設定変更・不要ソフト混入といった人的リスクが残ります。AI CleanGate は専用設計された新規端末に一式を構築して納品し、外部通信を遮断した上で業務利用者の権限も適切に分離します。",
            ["外部通信経路を端末レベルで遮断", "業務利用アカウントと管理権限を分離", "電源投入から専用運用まで一貫した安定品質"],
            C_BRAND_LIGHT,
            C_BRAND_BORDER,
            C_BRAND,
        ),
        (
            6.82,
            "POINT 02",
            "IT専任者がいない現場でも迷わないシンプル運用",
            "日常の業務利用者は、専用アイコンから開くシンプルな1画面でファイル投入・要確認箇所の目視チェック・安全化データ出力までを完結できます。複雑な操作や専門知識を必要とせず、現場へのスムーズな定着を後押しします。",
            ["専用アイコンをクリックするだけの1画面操作", "要確認箇所を強調表示し目視負担を軽減", "初回操作研修・運用規程ひな形も初期導入に標準付属"],
            C_TEAL_LIGHT,
            C_TEAL_BORDER,
            C_TEAL,
        ),
    ]
    for x, badge, head, body, bullets, bg, border, col in top_cards:
        style_rect(slide, x, 1.80, 5.79, 3.62, fill=bg, border=border, border_pt=1.2, corner_radius=0.04)
        add_badge(slide, x + 0.26, 2.02, 1.15, 0.30, badge, fill=col, text_color=C_WHITE, border=None, size_pt=10)
        _, tf = add_textbox(slide, x + 0.26, 2.44, 5.27, 2.82, margin_h=0.0, margin_v=0.0)
        add_para(tf, head, size_pt=14.5, bold=True, color=col, line_spacing=1.25, space_after_pt=10, first=True)
        add_para(tf, body, size_pt=11.8, bold=False, color=C_TEXT, line_spacing=1.42, space_after_pt=12)
        for b in bullets:
            add_mixed_para(
                tf,
                [("✓ ", 11.5, True, col), (b, 11.5, True, C_TEXT)],
                line_spacing=1.35,
                space_after_pt=5,
            )

    # 下段：対応ファイル形式バー
    style_rect(slide, 0.72, 5.66, 11.89, 1.14, fill=C_WHITE, border=C_BORDER_STRONG, border_pt=1.0, corner_radius=0.04)
    _, tf_f = add_textbox(slide, 0.98, 5.78, 11.38, 0.90, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_f, "対応ファイル形式（日常業務で蓄積される主要なテキスト系文書を幅広くカバー）", size_pt=12.5, bold=True, color=C_BRAND_DARK, line_spacing=1.2, space_after_pt=6, first=True)
    add_mixed_para(
        tf_f,
        [
            ("対応形式： ", 11.5, True, C_TEXT),
            ("テキスト文書（.txt）／ CSV ／ Word（.docx）／ Excel（.xlsx）／ テキスト抽出可能な PDF", 11.5, True, C_BRAND),
            ("　※紙書類・画像データの文字読み取り（OCR）は非対象です。", 10.8, False, C_TEXT_SUB),
        ],
        line_spacing=1.3,
        space_after_pt=0,
    )


def build_slide_07_benefits(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "06 / 得られる効果",
        "業務負荷の軽減・知見の組織資産化・対外的な説明責任の担保を同時に実現します。",
        7,
    )

    # 左カラム：効果イラスト
    style_rect(slide, 0.72, 1.74, 4.95, 3.68, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
    add_picture_fitted(slide, "05_benefits_value.png", 0.86, 1.84, 4.67, 3.48)

    # 右カラム：3つの効果カード（縦3段）
    effects = [
        (
            "効果 01",
            "現場負担の大幅軽減",
            "手作業では手が回らなかった大量の記録加工を自動化・標準化。担当者は要確認箇所のチェックに集中でき、本来の支援・営業・企画業務へ時間を振り向けられます。",
            C_BRAND,
        ),
        (
            "効果 02",
            "知見の組織資産化と分析高度化",
            "個人の頭の中や個別ファイルに埋もれていた記録を横断分析。離脱・課題の予兆把握、新人向けハンドブック作成、報告書や新規施策の根拠づくりへ活かせます。",
            C_TEAL,
        ),
        (
            "効果 03",
            "監査・取引先・行政への説明責任",
            "「外部通信を遮断した専用端末で無害化し、人間が最終確認した上で承認記録を残している」という客観的な運用証跡を、監査や委託元へ明確に説明できます。",
            C_BRAND_DARK,
        ),
    ]
    for i, (tag, head, desc, col) in enumerate(effects):
        y = 1.74 + i * 1.26
        style_rect(slide, 5.95, y, 6.66, 1.16, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
        style_rect(slide, 5.95, y, 0.10, 1.16, fill=col, border=None, rounded=False)
        add_badge(slide, 6.18, y + 0.12, 0.96, 0.28, tag, fill=C_BRAND_LIGHT, text_color=col, border=C_BRAND_BORDER, size_pt=9.5)
        _, tf_h = add_textbox(slide, 7.24, y + 0.10, 5.20, 0.30, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_h, head, size_pt=12.8, bold=True, color=C_TEXT, line_spacing=1.15, space_after_pt=0, first=True)
        _, tf_d = add_textbox(slide, 6.18, y + 0.44, 6.26, 0.66, margin_h=0.0, margin_v=0.0)
        add_para(tf_d, desc, size_pt=10.3, bold=False, color=C_TEXT_SUB, line_spacing=1.32, space_after_pt=0, first=True)

    # 下段：適合業務マップ
    style_rect(slide, 0.72, 5.58, 11.89, 1.26, fill=C_WHITE, border=C_BORDER_STRONG, border_pt=1.0, corner_radius=0.04)
    _, tf_use_h = add_textbox(slide, 0.96, 5.66, 11.4, 0.30, margin_h=0.0, margin_v=0.0)
    add_para(
        tf_use_h,
        "特に高い効果を発揮する主な対象業務（日次・週次・月次で蓄積される文書の一括活用）",
        size_pt=11.8,
        bold=True,
        color=C_BRAND_DARK,
        line_spacing=1.15,
        space_after_pt=0,
        first=True,
    )

    use_cases = [
        ("相談記録・支援日報", "傾向分析・支援品質標準化"),
        ("面談カルテ・審査メモ", "要点整理・ナレッジ共有"),
        ("苦情・問い合わせ履歴", "要因分類・再発防止策立案"),
        ("営業報告書・商談記録", "勝ち筋抽出・提案書改善"),
        ("顧客・住民アンケート", "自由記述の横断分類・提言"),
    ]
    uw = 2.16
    ugap = 0.15
    for i, (u_title, u_sub) in enumerate(use_cases):
        ux = 0.96 + i * (uw + ugap)
        style_rect(slide, ux, 6.02, uw, 0.70, fill=C_SUBTLE, border=C_BORDER, border_pt=0.8, corner_radius=0.06)
        _, tf_u = add_textbox(slide, ux + 0.08, 6.06, uw - 0.16, 0.62, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_u, u_title, size_pt=10.5, bold=True, color=C_TEXT, align=PP_ALIGN.CENTER, line_spacing=1.12, space_after_pt=2, first=True)
        add_para(tf_u, u_sub, size_pt=9.2, bold=False, color=C_TEXT_SUB, align=PP_ALIGN.CENTER, line_spacing=1.12, space_after_pt=0)


def _build_plan_models_top(slide, *, is_direct: bool = False) -> None:
    """P8（標準プラン／直販プラン）共通の上段3ラインナップカードを描画する."""
    high_end_desc = (
        "数千件規模の記録をまとめて一括処理したい大規模部門・大型受託案件向けのハイパワー据置モデルです。"
        if is_direct
        else "数千件規模の記録をまとめて一括処理したい金融機関本部・審査部門・大型受託案件向けのハイパワー据置モデルです。"
    )
    models = [
        (
            "エントリー",
            "通常処理向け",
            "省スペース一体型モデル",
            "少量データの定期処理や、待ち時間を許容できる拠点向けの基本モデル。機能制限はなく、すべての安全化ステップを利用できます。",
            False,
        ),
        (
            "ミッドレンジ",
            "標準・高速処理向け",
            "推奨主力モデル（省スペース一体型）",
            "日常的な文書処理からまとまった分析まで快適に稼働する主力モデル。営業店・事務所・事業所・中堅企業の部門導入に最適です。",
            True,
        ),
        (
            "ハイエンド",
            "大量一括処理向け",
            "大容量・据置モデル",
            high_end_desc,
            False,
        ),
    ]
    mw = 3.75
    mgap = 0.32
    for i, (m_name, m_use, m_form, m_desc, is_main) in enumerate(models):
        x = 0.72 + i * (mw + mgap)
        bg = C_BRAND_LIGHT if is_main else C_WHITE
        border = C_BRAND if is_main else C_BORDER
        b_pt = 2.0 if is_main else 1.0
        style_rect(slide, x, 1.82, mw, 2.74, fill=bg, border=border, border_pt=b_pt, corner_radius=0.04)

        badge_text = "★ 推奨主力" if is_main else m_use
        add_badge(
            slide,
            x + 0.22,
            2.00,
            1.55 if not is_main else 1.35,
            0.30,
            badge_text,
            fill=C_BRAND if is_main else C_SUBTLE,
            text_color=C_WHITE if is_main else C_TEXT_SUB,
            border=None if is_main else C_BORDER,
            size_pt=10,
        )
        _, tf = add_textbox(slide, x + 0.22, 2.40, mw - 0.44, 2.04, margin_h=0.0, margin_v=0.0)
        add_mixed_para(
            tf,
            [
                (m_name + "  ", 16.5, True, C_BRAND_DARK if is_main else C_TEXT),
                (m_use if is_main else "", 11, True, C_BRAND),
            ],
            line_spacing=1.2,
            space_after_pt=4,
            first=True,
        )
        add_para(tf, m_form, size_pt=11, bold=True, color=C_TEXT_SUB, line_spacing=1.2, space_after_pt=10)
        add_para(tf, m_desc, size_pt=11.5, bold=False, color=C_TEXT, line_spacing=1.42, space_after_pt=0)


def build_slide_08_plans_standard(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "07 / プラン構成（標準プラン）",
        "全モデル同一機能・構築費一律。処理規模に応じて最適な端末をお選びいただけます。",
        8,
    )
    _build_plan_models_top(slide)

    # 下段：標準プランの2つの特長（DELL一択・監査機能5年間分保持［準備中］）
    specs = [
        (
            0.72,
            "ハードウェア基準（金融機関紹介・士業法人はDELL一択）",
            "調達ガバナンスや監査要件を重視する金融機関からのご紹介案件・士業法人様向けに、ハードウェアはすべて大手法人向けメーカー（DELL社製）に統一してご提供します。長期運用やメーカー保守連携もスムーズです。",
            C_BRAND,
        ),
        (
            6.82,
            "監査機能（準備中）：5年間分保持を標準搭載",
            "安全化処理および人間の最終確認・承認の運用ログを5年間分保持できる監査機能（準備中）を標準実装予定です。金融機関・士業法人・委託元からの監査や説明責任に長期的に対応します。",
            C_TEAL,
        ),
    ]
    for x, s_title, s_desc, accent in specs:
        style_rect(slide, x, 4.82, 5.79, 1.98, fill=C_WHITE, border=accent, border_pt=1.3, corner_radius=0.04)
        style_rect(slide, x, 4.82, 0.10, 1.98, fill=accent, border=None, rounded=False)
        _, tf_sp = add_textbox(slide, x + 0.28, 4.98, 5.30, 1.68, margin_h=0.0, margin_v=0.0)
        add_para(tf_sp, s_title, size_pt=13.5, bold=True, color=accent, line_spacing=1.22, space_after_pt=8, first=True)
        add_para(tf_sp, s_desc, size_pt=11.5, bold=False, color=C_TEXT, line_spacing=1.42, space_after_pt=0)


def build_slide_09_pricing_standard(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "08 / 価格設定の透明性（標準プラン）",
        "端末実費精算・ソフト月額0円・構築費一律固定で、明快な価格体系を実現します。",
        9,
        note_text="※表示価格はすべて税抜価格です。端末本体は調達時点の相場に基づく実費精算となります。監査機能（5年間分保持）は準備中です。",
    )

    principles = [
        ("透明性 ①", "端末本体は「調達時の実費精算」", "市場相場の変動を不透明に上乗せせず、導入時点の実費をそのままご案内します。"),
        ("透明性 ②", "ソフト月額ライセンス料は「0円」", "利用人数や処理件数に応じた毎月のソフトウェア課金は一切発生しません。"),
        ("透明性 ③", "初期導入・構築費は「一律 35万円」", "全モデル同額固定（税抜）。専用設定・固有辞書初期設計・規程＆監査Q&Aひな形・初回操作研修を含みます。"),
    ]
    pw = 3.75
    pgap = 0.32
    for i, (p_tag, p_head, p_desc) in enumerate(principles):
        x = 0.72 + i * (pw + pgap)
        style_rect(slide, x, 1.78, pw, 1.54, fill=C_BRAND_LIGHT, border=C_BRAND_BORDER, border_pt=1.0, corner_radius=0.04)
        _, tf = add_textbox(slide, x + 0.20, 1.88, pw - 0.40, 1.34, margin_h=0.0, margin_v=0.0)
        add_para(tf, p_tag, size_pt=10, bold=True, color=C_BRAND, line_spacing=1.1, space_after_pt=2, first=True)
        add_para(tf, p_head, size_pt=12.5, bold=True, color=C_BRAND_DARK, line_spacing=1.2, space_after_pt=5)
        add_para(tf, p_desc, size_pt=10.5, bold=False, color=C_TEXT, line_spacing=1.32, space_after_pt=0)

    rows, cols = 4, 4
    tbl_shape = slide.shapes.add_table(rows, cols, Inches(0.72), Inches(3.56), Inches(11.89), Inches(3.16))
    tbl = tbl_shape.table
    col_widths = [3.69, 2.50, 2.90, 2.80]
    for ci, cw in enumerate(col_widths):
        tbl.columns[ci].width = Inches(cw)

    headers = ["標準プラン ラインナップ", "初期導入・構築費（税抜）", "端末本体実費 目安（税抜）", "初期合計 目安（税抜）"]
    for ci, h_text in enumerate(headers):
        format_cell(
            tbl.cell(0, ci),
            h_text,
            size_pt=11.5,
            bold=True,
            color=C_WHITE,
            bg=C_DARK_BG,
            align=PP_ALIGN.CENTER if ci >= 1 else PP_ALIGN.LEFT,
            border_hex="1E293B",
        )

    table_data = [
        ("エントリー（通常処理向け）\n省スペース一体型・監査機能5年保持［準備中］", "35万円（一律）", "34万円\n（DELL社製 推奨機目安）", "69万円", False),
        ("ミッドレンジ ★主力（標準・高速処理）\n省スペース一体型・監査機能5年保持［準備中］", "35万円（一律）", "52万円\n（DELL社製 推奨機目安）", "87万円", True),
        ("ハイエンド（大量一括処理）\n大容量据置型・監査機能5年保持［準備中］", "35万円（一律）", "個別お見積り\n（DELL社製 据置機）", "別途お見積り", False),
    ]
    for ri, (c0, c1, c2, c3, highlight) in enumerate(table_data, start=1):
        row_bg = C_BRAND_LIGHT if highlight else (C_WHITE if ri % 2 == 1 else C_SUBTLE)
        vals = [c0, c1, c2, c3]
        for ci, val in enumerate(vals):
            is_total = (ci == 3)
            format_cell(
                tbl.cell(ri, ci),
                val,
                size_pt=13.5 if is_total else 11.2,
                bold=(is_total or highlight or ci == 0),
                color=C_BRAND_DARK if (is_total and highlight) else (C_BRAND if is_total else C_TEXT),
                bg=row_bg,
                align=PP_ALIGN.CENTER if ci >= 1 else PP_ALIGN.LEFT,
            )


def build_slide_08b_plans_direct_hidden(prs: Presentation) -> None:
    """直販プラン：プラン構成スライド（既定はPowerPointスキップ／非表示設定）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_hidden(slide, True)
    add_chrome(
        slide,
        "07 / プラン構成（直販プラン）",
        "全モデル同一機能・構築費一律。注文時の最適PC選定で初期投資を抑えます。",
        8,
    )
    _build_plan_models_top(slide, is_direct=True)

    specs = [
        (
            0.72,
            "ハードウェア選定（注文時の最適PCを選定）",
            "事前検証済みの信頼性認定端末から、ご注文時点でコストパフォーマンスと納期に優れた最適なPCを選定してご提供します。初期投資を抑えながら本格的な安全環境を導入できます。",
            C_BRAND,
        ),
        (
            6.82,
            "監査機能（準備中）：7日ローテーション（過去7日分保持）",
            "安全化処理および人間の最終確認・承認の運用ログを記録する監査機能（準備中）を実装予定です。直販プランでは過去7日分のみ保持する軽量な7日ローテーション方式となります。",
            C_TEAL,
        ),
    ]
    for x, s_title, s_desc, accent in specs:
        style_rect(slide, x, 4.82, 5.79, 1.98, fill=C_WHITE, border=accent, border_pt=1.3, corner_radius=0.04)
        style_rect(slide, x, 4.82, 0.10, 1.98, fill=accent, border=None, rounded=False)
        _, tf_sp = add_textbox(slide, x + 0.28, 4.98, 5.30, 1.68, margin_h=0.0, margin_v=0.0)
        add_para(tf_sp, s_title, size_pt=13.5, bold=True, color=accent, line_spacing=1.22, space_after_pt=8, first=True)
        add_para(tf_sp, s_desc, size_pt=11.5, bold=False, color=C_TEXT, line_spacing=1.42, space_after_pt=0)


def build_slide_09b_pricing_direct_hidden(prs: Presentation) -> None:
    """直販プラン：価格設定スライド（既定はPowerPointスキップ／非表示設定）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_hidden(slide, True)
    add_chrome(
        slide,
        "08 / 価格設定の透明性（直販プラン）",
        "最適PC実費精算・ソフト月額0円・直販一律構築費で、導入しやすい価格を実現します。",
        9,
        note_text="※表示価格はすべて税抜価格です。端末本体は注文時点の最適PCに基づく実費精算となります。監査機能（7日ローテーション）は準備中です。",
    )

    principles = [
        ("透明性 ①", "端末本体は「注文時最適PCの実費」", "ご注文時点の認定候補から最適なPCを選定し、市場実費をそのままご案内します。"),
        ("透明性 ②", "ソフト月額ライセンス料は「0円」", "利用人数や処理件数に応じた毎月のソフトウェア課金は一切発生しません。"),
        ("透明性 ③", "初期導入・構築費は「一律 20万円」", "全モデル同額固定（税抜）。専用設定・固有辞書初期設計・規程＆監査Q&Aひな形・初回操作研修を含みます。"),
    ]
    pw = 3.75
    pgap = 0.32
    for i, (p_tag, p_head, p_desc) in enumerate(principles):
        x = 0.72 + i * (pw + pgap)
        style_rect(slide, x, 1.78, pw, 1.54, fill=C_TEAL_LIGHT, border=C_TEAL_BORDER, border_pt=1.0, corner_radius=0.04)
        _, tf = add_textbox(slide, x + 0.20, 1.88, pw - 0.40, 1.34, margin_h=0.0, margin_v=0.0)
        add_para(tf, p_tag, size_pt=10, bold=True, color=C_TEAL, line_spacing=1.1, space_after_pt=2, first=True)
        add_para(tf, p_head, size_pt=12.5, bold=True, color=C_TEAL, line_spacing=1.2, space_after_pt=5)
        add_para(tf, p_desc, size_pt=10.5, bold=False, color=C_TEXT, line_spacing=1.32, space_after_pt=0)

    rows, cols = 4, 4
    tbl_shape = slide.shapes.add_table(rows, cols, Inches(0.72), Inches(3.56), Inches(11.89), Inches(3.16))
    tbl = tbl_shape.table
    col_widths = [3.69, 2.50, 2.90, 2.80]
    for ci, cw in enumerate(col_widths):
        tbl.columns[ci].width = Inches(cw)

    headers = ["直販プラン ラインナップ", "初期導入・構築費（税抜）", "端末本体実費 目安（税抜）", "初期合計 目安（税抜）"]
    for ci, h_text in enumerate(headers):
        format_cell(
            tbl.cell(0, ci),
            h_text,
            size_pt=11.5,
            bold=True,
            color=C_WHITE,
            bg=C_DARK_BG,
            align=PP_ALIGN.CENTER if ci >= 1 else PP_ALIGN.LEFT,
            border_hex="1E293B",
        )

    table_data = [
        ("エントリー（通常処理向け）\n省スペース一体型・監査7日保持［準備中］", "20万円（一律）", "注文時最適PC実費\n（調達時にお見積り）", "実費 ＋ 20万円", False),
        ("ミッドレンジ ★主力（標準・高速処理）\n省スペース一体型・監査7日保持［準備中］", "20万円（一律）", "25万〜35万円\n（注文時最適PC目安）", "45万〜55万円", True),
        ("ハイエンド（大量一括処理）\n大容量据置型・監査7日保持［準備中］", "20万円（一律）", "個別お見積り\n（注文時最適据置機）", "別途お見積り", False),
    ]
    for ri, (c0, c1, c2, c3, highlight) in enumerate(table_data, start=1):
        row_bg = C_TEAL_LIGHT if highlight else (C_WHITE if ri % 2 == 1 else C_SUBTLE)
        vals = [c0, c1, c2, c3]
        for ci, val in enumerate(vals):
            is_total = (ci == 3)
            format_cell(
                tbl.cell(ri, ci),
                val,
                size_pt=13.5 if is_total else 11.2,
                bold=(is_total or highlight or ci == 0),
                color=C_TEAL if (is_total and highlight) else (C_TEAL if is_total else C_TEXT),
                bg=row_bg,
                align=PP_ALIGN.CENTER if ci >= 1 else PP_ALIGN.LEFT,
            )


def build_slide_10_dict_option(prs: Presentation) -> None:
    """新規別スライド：辞書カスタマイズオプション（買い切り・AS-IS・400件目安2万円〜）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "09 / 辞書カスタマイズオプション（任意・買い切り）",
        "地域・業界に特化した専用マスタ辞書を、買い切りオプションで事前搭載できます。",
        10,
        note_text="※表示価格はすべて税抜価格です。辞書カスタマイズオプションは買い切り・あるがまま（AS-IS）でのご提供となります。",
    )

    # 左カラム：5種辞書イラスト＋標準範囲との違いカード
    style_rect(slide, 0.72, 1.74, 4.45, 3.36, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
    add_picture_fitted(slide, "06_dict_custom.png", 0.90, 1.84, 4.09, 3.16)

    style_rect(slide, 0.72, 5.26, 4.45, 1.56, fill=C_BRAND_LIGHT, border=C_BRAND_BORDER, border_pt=1.0, corner_radius=0.04)
    _, tf_diff = add_textbox(slide, 0.94, 5.38, 4.02, 1.32, margin_h=0.0, margin_v=0.0)
    add_para(tf_diff, "初期導入費の標準辞書との違い", size_pt=11.5, bold=True, color=C_BRAND_DARK, line_spacing=1.18, space_after_pt=5, first=True)
    add_para(
        tf_diff,
        "・標準：一般自動検出＋お客様支給リスト（職員名・主要取引先等）の初期登録\n"
        "・本オプション：対象エリア・業界の網羅マスタ辞書を弊社側で整備し事前搭載",
        size_pt=10.0,
        bold=False,
        color=C_TEXT,
        line_spacing=1.35,
        space_after_pt=0,
    )

    # 右上：提供条件3バッジ（買い切り／AS-IS／400件目安2万円）
    conds = [
        ("買い切り提供", "月額課金なし（導入・追加時）", C_BRAND),
        ("あるがまま（AS-IS）", "現状有姿でのマスタご提供", C_TEAL),
        ("目安：400件 2万円", "例：800件＝4万円（税抜）", C_BRAND_DARK),
    ]
    cw = 2.28
    cgap = 0.16
    for i, (c_head, c_sub, col) in enumerate(conds):
        cx = 5.45 + i * (cw + cgap)
        style_rect(slide, cx, 1.74, cw, 0.96, fill=C_WHITE, border=col, border_pt=1.2, corner_radius=0.06)
        style_rect(slide, cx, 1.74, cw, 0.07, fill=col, border=None, rounded=False)
        _, tf_c = add_textbox(slide, cx + 0.10, 1.86, cw - 0.20, 0.76, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_c, c_head, size_pt=11.5, bold=True, color=col, align=PP_ALIGN.CENTER, line_spacing=1.15, space_after_pt=3, first=True)
        add_para(tf_c, c_sub, size_pt=9.0, bold=False, color=C_TEXT_SUB, align=PP_ALIGN.CENTER, line_spacing=1.18, space_after_pt=0)

    # 右中央：5種辞書価格一覧テーブル
    rows, cols = 6, 3
    tbl_shape = slide.shapes.add_table(rows, cols, Inches(5.45), Inches(2.88), Inches(7.16), Inches(3.22))
    tbl = tbl_shape.table
    for ci, w_in in enumerate([2.28, 1.56, 3.32]):
        tbl.columns[ci].width = Inches(w_in)

    for ci, h_text in enumerate(["辞書オプション名", "価格（税抜）", "主な用途・対象イメージ"]):
        format_cell(
            tbl.cell(0, ci),
            h_text,
            size_pt=11,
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
        format_cell(tbl.cell(ri, 0), d_name, size_pt=11, bold=True, color=C_TEXT, bg=bg)
        format_cell(tbl.cell(ri, 1), d_price, size_pt=11.5, bold=True, color=C_BRAND_DARK, bg=bg, align=PP_ALIGN.CENTER)
        format_cell(tbl.cell(ri, 2), d_desc, size_pt=10.3, bold=False, color=C_TEXT_SUB, bg=bg)

    # 右下：補足バー
    style_rect(slide, 5.45, 6.24, 7.16, 0.58, fill=C_SUBTLE, border=C_BORDER_STRONG, border_pt=0.9, corner_radius=0.06)
    _, tf_n = add_textbox(slide, 5.64, 6.28, 6.78, 0.50, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_n,
        "※400件ごとに2万円（税抜）が目安（例：800件＝4万円）。継続的な辞書更新をご希望の場合は次頁の「更新辞書データ送付（USB）」をご利用ください。",
        size_pt=9.6,
        bold=False,
        color=C_TEXT_SUB,
        line_spacing=1.25,
        space_after_pt=0,
        first=True,
    )


def build_slide_11_maintenance(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "10 / 保守と導入支援（内容と費用）",
        "必要な項目だけを選べる分離型保守で、故障時の業務継続と辞書更新を低負担で支えます。",
        11,
        note_text="※表示価格はすべて税抜価格です。プラン構成に応じた保守内容の個別調整も承ります。",
    )

    # 左上：保守① 代替機提供保証
    style_rect(slide, 0.72, 1.82, 7.35, 2.38, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
    style_rect(slide, 0.72, 1.82, 0.10, 2.38, fill=C_BRAND, border=None, rounded=False)
    add_badge(slide, 0.98, 1.98, 1.75, 0.30, "保守オプション ①", fill=C_BRAND_LIGHT, text_color=C_BRAND, border=C_BRAND_BORDER, size_pt=10)
    _, tf_m1p = add_textbox(slide, 3.10, 1.94, 4.76, 0.38, margin_h=0.0, margin_v=0.0)
    add_para(tf_m1p, "月額 5,000円（ハイエンド 10,000円）", size_pt=12, bold=True, color=C_BRAND_DARK, align=PP_ALIGN.RIGHT, line_spacing=1.1, space_after_pt=0, first=True)

    _, tf_m1 = add_textbox(slide, 0.98, 2.38, 6.86, 1.72, margin_h=0.0, margin_v=0.0)
    add_para(tf_m1, "ハードウェア故障修理時の代替機提供保証", size_pt=14.5, bold=True, color=C_TEXT, line_spacing=1.2, space_after_pt=6, first=True)
    add_para(
        tf_m1,
        "・故障受付後に代替機を調達・セットアップして納品（目安：10〜14営業日）。\n"
        "・故障発生時の実費：代替機利用料 月額20,000円 ＋ メーカー修理実費（メーカー保守加入時は原則0円）。\n"
        "・【返却時の安全保証】貸出代替機の返却時は、暗号化鍵の破棄およびディスクの完全初期化を必ず実施します。",
        size_pt=11.3,
        bold=False,
        color=C_TEXT_SUB,
        line_spacing=1.38,
        space_after_pt=0,
    )

    # 左下：保守② 更新辞書データ送付（USB）サービス
    style_rect(slide, 0.72, 4.42, 7.35, 2.38, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
    style_rect(slide, 0.72, 4.42, 0.10, 2.38, fill=C_TEAL, border=None, rounded=False)
    add_badge(slide, 0.98, 4.58, 1.75, 0.30, "保守オプション ②", fill=C_TEAL_LIGHT, text_color=C_TEAL, border=C_TEAL_BORDER, size_pt=10)
    _, tf_m2p = add_textbox(slide, 4.65, 4.54, 3.22, 0.42, margin_h=0.0, margin_v=0.0)
    add_para(tf_m2p, "月額 10,000円（全モデル一律）", size_pt=12, bold=True, color=C_TEAL, align=PP_ALIGN.RIGHT, line_spacing=1.1, space_after_pt=0, first=True)

    _, tf_m2 = add_textbox(slide, 0.98, 4.98, 6.86, 1.72, margin_h=0.0, margin_v=0.0)
    add_para(tf_m2, "更新辞書データ送付（USB）サービス", size_pt=14.5, bold=True, color=C_TEXT, line_spacing=1.2, space_after_pt=6, first=True)
    add_para(
        tf_m2,
        "・新しい職員名・取引先名・地域固有名詞・業界用語等を反映した更新辞書データを作成し、専用USBメモリにて送付します。\n"
        "・お届けしたUSBメモリからお客様側で取り込む方式です（現地訪問によるインストール作業は含みません）。\n"
        "・IT専任者がいない現場でも、辞書データ作成の負担を抑えて安全化精度を維持できます。",
        size_pt=11.2,
        bold=False,
        color=C_TEXT_SUB,
        line_spacing=1.38,
        space_after_pt=0,
    )

    # 右カラム：フル保守目安＋スポット導入支援研修
    style_rect(slide, 8.34, 1.82, 4.27, 2.02, fill=C_BRAND_LIGHT, border=C_BRAND_BORDER, border_pt=1.0, corner_radius=0.04)
    _, tf_sum = add_textbox(slide, 8.58, 1.98, 3.80, 1.72, margin_h=0.0, margin_v=0.0)
    add_para(tf_sum, "月額保守の目安（任意選択）", size_pt=13, bold=True, color=C_BRAND_DARK, line_spacing=1.2, space_after_pt=8, first=True)
    add_mixed_para(tf_sum, [("・保証のみ選択：", 11.5, False, C_TEXT), ("月 5,000円〜", 12, True, C_BRAND_DARK)], line_spacing=1.35, space_after_pt=6)
    add_mixed_para(tf_sum, [("・主力フル保守：", 11.5, False, C_TEXT), ("月 15,000円", 12, True, C_BRAND_DARK)], line_spacing=1.35, space_after_pt=6)
    add_mixed_para(tf_sum, [("・大量一括フル保守：", 11.5, False, C_TEXT), ("月 20,000円", 12, True, C_BRAND_DARK)], line_spacing=1.35, space_after_pt=6)
    add_para(tf_sum, "※必要なメニューだけを組み合わせて選択可能", size_pt=10, bold=False, color=C_TEXT_SUB, line_spacing=1.2, space_after_pt=0)

    # 右下：スポット導入支援研修
    style_rect(slide, 8.34, 4.06, 4.27, 2.74, fill=C_WHITE, border=C_BORDER_STRONG, border_pt=1.2, corner_radius=0.04)
    add_badge(slide, 8.58, 4.24, 1.85, 0.30, "任意スポット支援", fill=C_SUBTLE, text_color=C_TEXT, border=C_BORDER, size_pt=10)
    _, tf_tr = add_textbox(slide, 8.58, 4.64, 3.80, 2.00, margin_h=0.0, margin_v=0.0)
    add_para(tf_tr, "スポット導入支援研修", size_pt=14.5, bold=True, color=C_TEXT, line_spacing=1.2, space_after_pt=4, first=True)
    add_para(tf_tr, "2時間 50,000円（税抜・オンライン）", size_pt=13, bold=True, color=C_BRAND, line_spacing=1.2, space_after_pt=8)
    add_para(
        tf_tr,
        "運用規程の自社向け個別整備、現場ワークフローへの落とし込み、追加の操作・活用指導をご希望の方向けの単発オンライン指導です。\n（※標準ひな形は初期導入費に含まれており、原則は自走運用を推奨しています）",
        size_pt=11,
        bold=False,
        color=C_TEXT_SUB,
        line_spacing=1.36,
        space_after_pt=0,
    )


def build_slide_12_trial(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "11 / 導入前の無料事前確認",
        "ご契約前に「架空サンプル10ファイル」で安全化の仕上がりを無料でご確認いただけます。",
        12,
    )

    # 左カラム：3ステップの流れ＋実データ送付不可の注意枠
    style_rect(slide, 0.72, 1.74, 6.45, 3.68, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
    _, tf_lh = add_textbox(slide, 0.96, 1.88, 5.98, 0.34, margin_h=0.0, margin_v=0.0)
    add_para(tf_lh, "無料事前確認の進め方（費用は一切かかりません）", size_pt=13.5, bold=True, color=C_BRAND_DARK, line_spacing=1.18, space_after_pt=0, first=True)

    trial_steps = [
        ("STEP 1", "架空の業務サンプル（10ファイル）をご送付", "普段扱っている日報・相談記録・面談メモ等の形式に近い架空データをお送りいただきます。"),
        ("STEP 2", "弊社環境で安全化処理を実施・結果をご返却", "実際に AI CleanGate の標準プロセスで無害化・抽象化したテキストデータをお戻しします。"),
        ("STEP 3", "オンライン無料相談（1時間）でご説明", "変換結果の読みやすさや外部生成AIでの活用イメージ、最適なプランを一緒に確認します。"),
    ]
    for i, (st, head, desc) in enumerate(trial_steps):
        y = 2.34 + i * 1.00
        style_rect(slide, 0.96, y, 5.98, 0.88, fill=C_SUBTLE, border=C_BORDER, border_pt=0.8, corner_radius=0.06)
        add_badge(slide, 1.10, y + 0.14, 0.88, 0.28, st, fill=C_BRAND, text_color=C_WHITE, border=None, size_pt=9.5)
        _, tf_s = add_textbox(slide, 2.10, y + 0.10, 4.72, 0.70, margin_h=0.0, margin_v=0.0)
        add_para(tf_s, head, size_pt=11.3, bold=True, color=C_TEXT, line_spacing=1.18, space_after_pt=2, first=True)
        add_para(tf_s, desc, size_pt=9.8, bold=False, color=C_TEXT_SUB, line_spacing=1.28, space_after_pt=0)

    # 左下：実データ送付禁止の大切なお約束
    style_rect(slide, 0.72, 5.56, 6.45, 1.26, fill=C_AMBER_LIGHT, border=C_AMBER_BORDER, border_pt=1.4, corner_radius=0.04)
    style_rect(slide, 0.72, 5.56, 0.10, 1.26, fill=C_AMBER, border=None, rounded=False)
    _, tf_r2 = add_textbox(slide, 0.98, 5.66, 6.02, 1.06, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_r2, "安全上の大切なお約束（実データ送付不可）", size_pt=12.5, bold=True, color=C_AMBER, line_spacing=1.18, space_after_pt=4, first=True)
    add_para(
        tf_r2,
        "実在の個人情報・機密情報を含む実データの送付はお受けしておりません。必ず架空の氏名・社名・住所・数値に置き換えたサンプルデータ（10ファイル）をご送付ください。",
        size_pt=10.4,
        bold=False,
        color=C_TEXT,
        line_spacing=1.34,
        space_after_pt=0,
    )

    # 右上：オンライン相談・事前確認イラスト
    style_rect(slide, 7.42, 1.74, 5.19, 2.86, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
    add_picture_fitted(slide, "07_trial_support.png", 7.56, 1.82, 4.91, 2.70)

    # 右下：確認できる3つのポイント
    style_rect(slide, 7.42, 4.74, 5.19, 2.08, fill=C_BRAND_LIGHT, border=C_BRAND_BORDER, border_pt=1.0, corner_radius=0.04)
    _, tf_r1 = add_textbox(slide, 7.64, 4.86, 4.76, 1.84, margin_h=0.0, margin_v=0.0)
    add_para(tf_r1, "導入前にご自身の目で確かめられること", size_pt=12.5, bold=True, color=C_BRAND_DARK, line_spacing=1.18, space_after_pt=7, first=True)
    points = [
        ("文章の自然さと分析価値", "外部の生成AIで傾向分析や要約が十分に機能するか"),
        ("自社特有の語句への対応力", "業界用語や地域・業務特有の言い回しの扱い方"),
        ("現場での確認負荷のイメージ", "担当者が最終目視確認を行う際の運用感と所要感"),
    ]
    for pt_h, pt_d in points:
        add_mixed_para(
            tf_r1,
            [
                ("✓ ", 10.8, True, C_BRAND),
                (pt_h + "：", 10.5, True, C_TEXT),
                (pt_d, 10.0, False, C_TEXT_SUB),
            ],
            line_spacing=1.3,
            space_after_pt=5,
        )


def build_slide_13_faq(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "12 / よくある質問と答え",
        "導入検討・社内決裁・監査確認の際によくいただくご質問にお答えします。",
        13,
    )

    faqs = [
        (
            "Q1. クラウドAIに個人情報が送信されることはありませんか？",
            "生データは外部通信を遮断した専用端末内でのみ処理します。ChatGPT等の外部生成AIへ投入するのは、無害化と担当者の最終確認を終えたデータのみです。",
        ),
        (
            "Q2. 自動処理で100%確実に個人情報が消えますか？",
            "いかなる自動処理も100%の完全保証はできません。そのため多段階の自動チェックに加え、人間の最終目視確認と承認記録を組み合わせ、漏洩リスクを極小化する運用設計としています。",
        ),
        (
            "Q3. 今ある社内PCにソフトだけ入れることはできますか？",
            "セキュリティ品質と安定稼働を担保するため既存PCへの導入は行っておらず、設定済みの専用端末一式でのご提供となります。",
        ),
        (
            "Q4. IT専任の担当者がいなくても運用できますか？",
            "日常操作は専用画面からシンプルに行える設計です。更新辞書データをUSBでお届けするサービスもあり、画面から取り込むだけで辞書を最新に保てます。",
        ),
        (
            "Q5. どのようなファイル形式に対応していますか？",
            "テキスト文書、CSV、Word、Excel、テキスト抽出可能なPDFに対応しています（※紙書類や画像データの文字読み取りには対応していません）。",
        ),
        (
            "Q6. 遠方でも導入やサポートをお願いできますか？",
            "大阪近隣府県を中心に日本全国へ対応しています。無料事前確認・個別相談・導入支援研修はいずれもオンラインで実施可能です。",
        ),
    ]

    card_w = 5.79
    card_h = 1.54
    gap_x = 0.31
    gap_y = 0.20
    for idx, (q_text, a_text) in enumerate(faqs):
        col = idx % 2
        row = idx // 2
        x = 0.72 + col * (card_w + gap_x)
        y = 1.80 + row * (card_h + gap_y)

        style_rect(slide, x, y, card_w, card_h, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
        style_rect(slide, x, y, 0.08, card_h, fill=C_BRAND if col == 0 else C_TEAL, border=None, rounded=False)
        _, tf = add_textbox(slide, x + 0.24, y + 0.12, card_w - 0.38, card_h - 0.22, margin_h=0.0, margin_v=0.0)
        add_para(tf, q_text, size_pt=11.8, bold=True, color=C_BRAND_DARK if col == 0 else C_TEAL, line_spacing=1.22, space_after_pt=5, first=True)
        add_para(tf, "A. " + a_text, size_pt=10.8, bold=False, color=C_TEXT, line_spacing=1.35, space_after_pt=0)


def build_slide_14_closing(prs: Presentation) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "13 / 導入の流れ・ご相談窓口",
        "無料事前確認またはオンライン個別相談から、貴社に合う導入の形をご一緒に整理します。",
        14,
    )

    # 上段：4ステップ導入フロー
    flow = [
        ("STEP 1", "無料事前確認", "架空データ10ファイルで安全化の仕上がりを事前体験（無料）"),
        ("STEP 2", "オンライン無料相談", "1時間の個別相談で対象業務・運用体制・最適プランを整理"),
        ("STEP 3", "端末手配・初期構築", "専用端末の調達、環境設定、貴社向け固有辞書の初期設計"),
        ("STEP 4", "納品・運用スタート", "規程ひな形のご提供と初回操作研修を経て、日常業務へ定着"),
    ]
    fw = 2.74
    fgap = 0.31
    for i, (st, head, desc) in enumerate(flow):
        x = 0.72 + i * (fw + fgap)
        style_rect(slide, x, 1.88, fw, 2.15, fill=C_WHITE, border=C_BORDER, border_pt=1.0, corner_radius=0.04)
        add_badge(
            slide,
            x + 0.20,
            2.06,
            0.95,
            0.30,
            st,
            fill=C_BRAND if i < 2 else C_TEAL,
            text_color=C_WHITE,
            border=None,
            size_pt=10,
        )
        _, tf = add_textbox(slide, x + 0.20, 2.48, fw - 0.40, 1.42, margin_h=0.0, margin_v=0.0)
        add_para(tf, head, size_pt=13.5, bold=True, color=C_TEXT, line_spacing=1.2, space_after_pt=6, first=True)
        add_para(tf, desc, size_pt=11, bold=False, color=C_TEXT_SUB, line_spacing=1.38, space_after_pt=0)
        if i < 3:
            add_arrow_right(slide, x + fw + 0.06, 2.82, 0.19, 0.24, color=C_BORDER_STRONG)

    # 下段：ダークネイビーお問い合わせパネル
    style_rect(slide, 0.72, 4.34, 11.89, 2.44, fill=C_DARK_BG, border=None, corner_radius=0.04)
    style_rect(slide, 0.72, 4.34, 0.14, 2.44, fill=C_BRAND, border=None, rounded=False)

    _, tf_left = add_textbox(slide, 1.14, 4.58, 6.95, 1.96, margin_h=0.0, margin_v=0.0)
    add_para(tf_left, "まずは「現状の整理」からお気軽にご相談ください", size_pt=18, bold=True, color=C_WHITE, line_spacing=1.25, space_after_pt=10, first=True)
    add_para(
        tf_left,
        "「どの業務データから試すべきか」「自社規程とどう整合させるか」といった検討段階のご相談も歓迎しています。導入後の定着支援や全社的なAI活用に向けた体験型研修・伴走支援まで一貫してサポートいたします。",
        size_pt=12,
        bold=False,
        color=C_TEXT_LIGHT,
        line_spacing=1.45,
        space_after_pt=0,
    )

    # 右側窓口ボックス
    style_rect(slide, 8.42, 4.58, 3.88, 1.96, fill=C_DARK_CARD, border=RGBColor(0x33, 0x41, 0x55), border_pt=1.0, corner_radius=0.05)
    _, tf_right = add_textbox(slide, 8.66, 4.74, 3.40, 1.66, margin_h=0.0, margin_v=0.0)
    add_para(tf_right, "ご相談・無料事前確認 窓口", size_pt=11.5, bold=True, color=RGBColor(0x93, 0xC5, 0xFD), line_spacing=1.2, space_after_pt=8, first=True)
    add_para(tf_right, "合同会社朝吉システムズ", size_pt=15, bold=True, color=C_WHITE, line_spacing=1.2, space_after_pt=8)
    add_para(
        tf_right,
        "・オンライン無料相談（1時間）\n・架空10ファイル無料事前確認\n・対応エリア：大阪近隣〜日本全国",
        size_pt=11,
        bold=False,
        color=C_TEXT_LIGHT,
        line_spacing=1.42,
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
    build_slide_07_benefits(prs)
    build_slide_08_plans_standard(prs)
    build_slide_09_pricing_standard(prs)
    build_slide_08b_plans_direct_hidden(prs)
    build_slide_09b_pricing_direct_hidden(prs)
    build_slide_10_dict_option(prs)
    build_slide_11_maintenance(prs)
    build_slide_12_trial(prs)
    build_slide_13_faq(prs)
    build_slide_14_closing(prs)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_path))
    return output_path


if __name__ == "__main__":
    out = build_presentation()
    print(f"Generated: {out}")
