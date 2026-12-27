#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI CleanGate 営業用プレゼンテーション資料（16:9 PowerPoint）自動生成スクリプト（新ブランドVI準拠）

出力先:
  docs/AI_CleanGate_営業提案資料.pptx

設計方針:
  - assets/brand/BRAND_GUIDELINES.md（VI規定）に完全準拠
    * ベース #FFFFFF（約80%）／サーフェス #F2F6F4／ボーダー #D5E0DC
    * キーカラー（正統派深緑）#125440（約15%）／本文 #16231F（純黒不使用）／補足 #4E5F59
    * アクセント（クリムゾン赤）#D93848（5%以下・1スライド1〜2箇所上限・濃緑面への直接配置禁止）
    * 標準書体：IBM Plex Sans JP（最小 14pt を機械保証）
    * ロゴ：assets/brand/cleangate-logo-horizontal.png / -reverse.png（縦横比固定・アイソレーション25%以上）
    * CUD（色覚多様性）：緑と赤の色分けに必ず記号（○ / × / ✓ / ▲）やテキストラベルを併用
  - 技術的な詳細機能名・内部サービス名・OS名・ハード詳細スペックを完全秘匿
  - 構成：通常23枚＋直販非表示3枚＝物理26枚（全ページ完成イラスト・実画面スクショ配置）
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
BRAND_DIR = PROJECT_ROOT / "assets" / "brand"
SCREENSHOT_DIR = PROJECT_ROOT / "screen-shot"

# ==============================================================================
# 新ブランドVI カラーシステム（assets/brand/BRAND_GUIDELINES.md 正本準拠）
# ==============================================================================
C_BASE = RGBColor(0xFF, 0xFF, 0xFF)          # --cg-base: 白背景（約80%）
C_SURFACE = RGBColor(0xF2, 0xF6, 0xF4)       # --cg-surface: 補助面・カード・縞行
C_SURFACE_2 = RGBColor(0xE7, 0xF0, 0xEC)     # 主力行・強調カード用の淡い深緑面
C_BORDER = RGBColor(0xD5, 0xE0, 0xDC)        # --cg-border: 細い区切り線・カード枠線
C_BORDER_STRONG = RGBColor(0xB5, 0xC9, 0xC1)

C_KEY = RGBColor(0x12, 0x54, 0x40)           # --cg-key: 正統派深緑（約15%）
C_KEY_DEEP = RGBColor(0x0B, 0x38, 0x2B)      # 濃緑ダーク補助（表紙サブカード・見出し深み）
C_KEY_MID = RGBColor(0x1F, 0x6E, 0x56)       # 深緑ミドル（ステップ階調・補助見出し）
C_KEY_PALE = RGBColor(0xD5, 0xE8, 0xE0)      # 濃緑上の淡緑テキスト（反転ロゴ AI 色と統一）
C_KEY_LINE = RGBColor(0x2B, 0x70, 0x5A)      # 濃緑上の細枠線

C_ACCENT = RGBColor(0xD9, 0x38, 0x48)        # --cg-accent: クリムゾン赤（5%以下・1〜2箇所上限）
C_ACCENT_SOFT = RGBColor(0xFB, 0xEA, 0xEC)   # 赤系淡背景（白地上の課題・警告枠）
C_ACCENT_BORDER = RGBColor(0xF0, 0xB5, 0xBC)

C_TEXT = RGBColor(0x16, 0x23, 0x1F)          # --cg-text: 本文テキスト（純黒不使用）
C_MUTED = RGBColor(0x4E, 0x5F, 0x59)         # --cg-muted: 注釈・キャプション・フッター

FONT_JP = "IBM Plex Sans JP"
FONT_WEIGHTS: dict[str, tuple[str, bool]] = {
    "regular": ("IBM Plex Sans JP", False),           # 400: 本文・注釈
    "medium": ("IBM Plex Sans JP Medium", False),     # 500: 小見出し・ラベル・トラッカー・バッジ
    "semibold": ("IBM Plex Sans JP SemiBold", False), # 600: カード見出し・強調ラベル・表ヘッダー
    "bold": ("IBM Plex Sans JP", True),               # 700: スライドタイトル・KPI数値・金額・社名
}
MIN_FONT_PT = 14.0
TOTAL_SLIDES = 23


def add_picture_fitted(
    slide,
    image_name: str,
    left: float,
    top: float,
    box_w: float,
    box_h: float,
    *,
    base_dir: Path | None = None,
    align_h: str = "center",
    align_v: str = "middle",
):
    """アスペクト比を維持したまま指定枠内に画像を配置する（引き伸ばし・圧縮禁止）."""
    img_path = (base_dir or ASSETS_DIR) / image_name
    if not img_path.exists():
        raise FileNotFoundError(f"Asset not found: {img_path}")
    from PIL import Image as PILImage

    with PILImage.open(img_path) as im:
        iw, ih = im.size
    ratio = min(box_w / iw, box_h / ih)
    w = iw * ratio
    h = ih * ratio
    if align_h == "left":
        x = left
    elif align_h == "right":
        x = left + (box_w - w)
    else:
        x = left + (box_w - w) / 2.0

    if align_v == "top":
        y = top
    elif align_v == "bottom":
        y = top + (box_h - h)
    else:
        y = top + (box_h - h) / 2.0

    return slide.shapes.add_picture(str(img_path), Inches(x), Inches(y), width=Inches(w), height=Inches(h))


def add_brand_logo(
    slide,
    left: float,
    top: float,
    box_w: float,
    box_h: float,
    *,
    reverse: bool = False,
    align_h: str = "left",
    align_v: str = "middle",
):
    """ブランド横組みロゴPNGを縦横比厳守で配置する."""
    filename = "cleangate-logo-horizontal-reverse.png" if reverse else "cleangate-logo-horizontal.png"
    return add_picture_fitted(
        slide,
        filename,
        left,
        top,
        box_w,
        box_h,
        base_dir=BRAND_DIR,
        align_h=align_h,
        align_v=align_v,
    )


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
            corner_radius=0.025,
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


# ==============================================================================
# 低レベル XML・装飾ヘルパー（建築的フラット＆最小14pt機械保証）
# ==============================================================================
def set_font(
    run,
    size_pt: float,
    bold: bool = False,
    color: RGBColor = C_TEXT,
    font_name: str = FONT_JP,
    weight: str | None = None,
) -> None:
    """IBM Plex Sans JP の4ウェイト（Regular/Medium/SemiBold/Bold）を Latin/EA/CS すべてに設定する."""
    if size_pt < MIN_FONT_PT:
        raise ValueError(f"Font size {size_pt}pt is below minimum {MIN_FONT_PT}pt")
    if weight is not None:
        resolved_name, resolved_bold = FONT_WEIGHTS[weight]
    elif bold:
        # 明示ウェイト省略時はサイズ帯で SemiBold(カード見出し) / Bold(大見出し・KPI) を自動振り分け
        resolved_name, resolved_bold = FONT_WEIGHTS["bold" if size_pt >= 17.5 else "semibold"]
    else:
        resolved_name, resolved_bold = (font_name, False)
    run.font.name = resolved_name
    run.font.size = Pt(size_pt)
    run.font.bold = resolved_bold
    run.font.color.rgb = color
    rPr = run._r.get_or_add_rPr()
    for tag in ("a:latin", "a:ea", "a:cs"):
        el = rPr.find(qn(tag))
        if el is None:
            el = OxmlElement(tag)
            rPr.append(el)
        el.set("typeface", resolved_name)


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
    """テーマ既定の影（effectRef）および spPr 内の effectLst を完全に無効化する."""
    shape.shadow.inherit = False
    spPr = shape._element.spPr
    for existing in spPr.findall(qn("a:effectLst")):
        spPr.remove(existing)
    spPr.append(OxmlElement("a:effectLst"))
    style = shape._element.find(qn("p:style"))
    if style is not None:
        effectRef = style.find(qn("a:effectRef"))
        if effectRef is not None:
            effectRef.set("idx", "0")


def style_rect(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    *,
    fill: RGBColor | None = C_BASE,
    border: RGBColor | None = C_BORDER,
    border_pt: float = 0.9,
    rounded: bool = True,
    corner_radius: float | None = 0.025,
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
    weight: str | None = None,
    color: RGBColor = C_TEXT,
    align: PP_ALIGN = PP_ALIGN.LEFT,
    line_spacing: float = 1.30,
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
    set_font(run, size_pt=size_pt, bold=bold, color=color, weight=weight)
    return p


def add_mixed_para(
    tf,
    segments: Iterable[tuple],
    *,
    align: PP_ALIGN = PP_ALIGN.LEFT,
    line_spacing: float = 1.30,
    space_after_pt: float = 4,
    space_before_pt: float = 0,
    first: bool = False,
):
    p = tf.paragraphs[0] if first else tf.add_paragraph()
    p.alignment = align
    p.line_spacing = line_spacing
    p.space_after = Pt(space_after_pt)
    p.space_before = Pt(space_before_pt)
    for seg in segments:
        if len(seg) == 5:
            text, size_pt, bold, color, weight = seg
        else:
            text, size_pt, bold, color = seg
            weight = None
        run = p.add_run()
        run.text = text
        set_font(run, size_pt=size_pt, bold=bold, color=color, weight=weight)
    return p


def add_badge(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    text: str,
    *,
    fill: RGBColor = C_SURFACE,
    text_color: RGBColor = C_KEY,
    border: RGBColor | None = C_BORDER,
    size_pt: float = 14.0,
    weight: str = "medium",
):
    shape = style_rect(
        slide,
        left,
        top,
        width,
        height,
        fill=fill,
        border=border,
        border_pt=0.9,
        rounded=True,
        corner_radius=0.14,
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
        weight=weight,
        color=text_color,
        align=PP_ALIGN.CENTER,
        line_spacing=1.0,
        space_after_pt=0,
        first=True,
    )
    return shape


def add_arrow_right(slide, left: float, top: float, width: float, height: float, color: RGBColor = C_KEY):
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


def set_cell_borders(cell, color_hex: str = "D5E0DC", width_emu: str = "9525") -> None:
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
    weight: str | None = None,
    color: RGBColor = C_TEXT,
    bg: RGBColor | None = C_BASE,
    align: PP_ALIGN = PP_ALIGN.LEFT,
    border_hex: str = "D5E0DC",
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
            weight=weight,
            color=color,
            align=align,
            line_spacing=1.18,
            space_after_pt=0,
            first=(idx == 0),
        )


# ==============================================================================
# 共通ヘッダー・フッター（白ベース約80%・右上ロゴPNG・最小14pt厳守）
# ==============================================================================
def add_chrome(slide, tracker: str, title: str, page_num: int, note_text: str = "") -> None:
    set_slide_bg(slide, C_BASE)

    # 最上部アクセントライン（正統派深緑）
    style_rect(slide, 0.0, 0.0, 13.333, 0.06, fill=C_KEY, border=None, rounded=False)

    # 左上トラッカー（14pt・Medium 500）
    _, tf_tr = add_textbox(slide, 0.60, 0.20, 9.6, 0.34, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_tr, tracker, size_pt=14, weight="medium", color=C_KEY, line_spacing=1.08, space_after_pt=0, first=True)

    # 右上ブランドロゴ（白地用 PNG・縦横比固定・アイソレーション25%以上確保）
    add_brand_logo(slide, 10.95, 0.17, 1.78, 0.38, reverse=False, align_h="right", align_v="middle")

    # アクションタイトル（19〜20pt・Bold 700）
    title_pt = 19.0 if len(title) > 36 else 20.0
    _, tf_ti = add_textbox(slide, 0.60, 0.60, 12.13, 0.54, margin_h=0.0, margin_v=0.02, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_ti, title, size_pt=title_pt, weight="bold", color=C_TEXT, line_spacing=1.14, space_after_pt=0, first=True)

    # 区切り線（細いボーダー）
    style_rect(slide, 0.60, 1.24, 12.13, 0.015, fill=C_BORDER, border=None, rounded=False)

    # フッター（14pt・Regular 400 / ページ番号 Medium 500）
    _, tf_ft = add_textbox(slide, 0.60, 6.96, 10.65, 0.38, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    footer_left = note_text if note_text else "合同会社朝吉システムズ ｜ AI CleanGate ご提案資料"
    add_para(tf_ft, footer_left, size_pt=14, weight="regular", color=C_MUTED, line_spacing=1.08, space_after_pt=0, first=True)

    _, tf_pg = add_textbox(slide, 11.35, 6.96, 1.38, 0.38, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_pg,
        f"{page_num} / {TOTAL_SLIDES}",
        size_pt=14,
        weight="medium",
        color=C_MUTED,
        align=PP_ALIGN.RIGHT,
        line_spacing=1.08,
        space_after_pt=0,
        first=True,
    )


# ==============================================================================
# 各スライド構築（通常表示23枚＋直販スキップ3枚＝物理26枚・全テキスト最小14pt）
# ==============================================================================
def build_slide_01_cover(prs: Presentation) -> None:
    """P1：表紙（正統派深緑 #125440 主体 ＋ 反転ロゴ ＋ 濃緑溶け込み新ビジュアル）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_bg(slide, C_KEY)

    # 左端建築的アクセント帯（濃緑ダーク）
    style_rect(slide, 0.0, 0.0, 0.24, 7.5, fill=C_KEY_DEEP, border=None, rounded=False)

    # 右側：濃緑溶け込み新カバーイラスト
    add_picture_fitted(slide, "01_cover_cleangate.png", 7.65, 0.48, 5.15, 4.78)

    # 右下：3つのコアステップミニカード（濃緑上に赤を直接置かないルール厳守）
    mini_steps = [
        ("STEP 01", "物理隔離"),
        ("STEP 02", "多段階処理"),
        ("STEP 03", "確認・記録"),
    ]
    mw = 1.62
    mgap = 0.14
    for i, (num, label) in enumerate(mini_steps):
        mx = 7.72 + i * (mw + mgap)
        style_rect(slide, mx, 5.46, mw, 1.12, fill=C_KEY_DEEP, border=C_KEY_LINE, border_pt=1.0, corner_radius=0.04)
        style_rect(slide, mx, 5.46, mw, 0.06, fill=C_KEY_PALE, border=None, rounded=False)
        _, tf_m = add_textbox(slide, mx + 0.04, 5.60, mw - 0.08, 0.90, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_m, num, size_pt=14, bold=True, color=C_KEY_PALE, align=PP_ALIGN.CENTER, line_spacing=1.08, space_after_pt=4, first=True)
        add_para(tf_m, label, size_pt=14, bold=True, color=C_BASE, align=PP_ALIGN.CENTER, line_spacing=1.10, space_after_pt=0)

    # 左上ラベルバッジ
    add_badge(
        slide,
        0.92,
        1.08,
        3.60,
        0.46,
        "AI 安全活用基盤 ご提案資料",
        fill=C_KEY_DEEP,
        text_color=C_KEY_PALE,
        border=C_KEY_LINE,
        size_pt=14,
    )

    # 左側メインロゴ（濃緑反転ロゴPNG・白フチ付き赤1点スクエア）
    add_brand_logo(slide, 0.90, 1.84, 5.95, 1.32, reverse=True, align_h="left", align_v="middle")

    # キャッチコピー
    _, tf_sub = add_textbox(slide, 0.92, 3.40, 6.45, 1.56, margin_h=0.0, margin_v=0.0)
    add_para(
        tf_sub,
        "機密・個人情報を守ったまま、\n最新の生成AIを安心して業務に活かす\n専用安全基盤",
        size_pt=20,
        bold=False,
        color=C_BASE,
        line_spacing=1.42,
        space_after_pt=0,
        first=True,
    )

    # 下部区切り線と会社情報
    style_rect(slide, 0.92, 5.26, 6.35, 0.02, fill=C_KEY_LINE, border=None, rounded=False)
    _, tf_co = add_textbox(slide, 0.92, 5.48, 6.45, 1.12, margin_h=0.0, margin_v=0.0)
    add_para(tf_co, "合同会社朝吉システムズ", size_pt=18, bold=True, color=C_BASE, line_spacing=1.22, space_after_pt=8, first=True)
    add_para(
        tf_co,
        "対応エリア：大阪近隣府県を中心に日本全国対応",
        size_pt=14,
        bold=False,
        color=C_KEY_PALE,
        line_spacing=1.22,
        space_after_pt=0,
    )


def build_slide_02_background(prs: Presentation) -> None:
    """P2：背景（課題＝クリムゾン赤2箇所＋記号×で明示）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "01 / 背景",
        "現場の貴重な記録ほど、保護の壁と手作業の限界でAI活用が止まっています。",
        2,
    )

    # 左カラム：ジレンマ新イラスト＋一次情報の例
    style_rect(slide, 0.60, 1.46, 5.40, 4.48, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
    add_picture_fitted(slide, "02_bg_dilemma.png", 0.74, 1.54, 5.12, 2.92)

    style_rect(slide, 0.78, 4.58, 5.04, 1.20, fill=C_SURFACE, border=C_BORDER, border_pt=0.9, corner_radius=0.03)
    _, tf_p = add_textbox(slide, 0.94, 4.64, 4.72, 1.08, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_p, "現場に眠る価値ある一次情報の例", size_pt=14.5, bold=True, color=C_KEY, line_spacing=1.15, space_after_pt=6, first=True)
    add_para(tf_p, "・相談記録・面談カルテ ／ 営業報告・日報\n・苦情・問い合わせ ／ 顧客・住民アンケート", size_pt=14, bold=False, color=C_TEXT, line_spacing=1.28, space_after_pt=0)

    # 右カラム：活用を阻む2つの構造的な壁（赤アクセント2箇所・CUD記号 × 併用）
    wall_cards = [
        (
            1.46,
            "× 壁 1 ： 機密・個人情報保護の制約",
            "氏名・住所・連絡先や相談背景が含まれるため、社内規程や契約・コンプライアンス上、外部の生成AIへそのまま入力できない。",
        ),
        (
            3.78,
            "× 壁 2 ： 手作業による加工・分析の限界",
            "限られた人員で数百〜数千件の記録を目視で黒塗り・書き換えする工数は確保できず、横断分析や報告書への活用が進まない。",
        ),
    ]
    for top_y, heading, body in wall_cards:
        style_rect(slide, 6.26, top_y, 6.47, 2.16, fill=C_BASE, border=C_ACCENT_BORDER, border_pt=1.1, corner_radius=0.025)
        style_rect(slide, 6.26, top_y, 0.10, 2.16, fill=C_ACCENT, border=None, rounded=False)
        _, tf_w = add_textbox(slide, 6.54, top_y + 0.18, 5.98, 1.80, margin_h=0.0, margin_v=0.0)
        add_para(tf_w, heading, size_pt=16, bold=True, color=C_ACCENT, line_spacing=1.2, space_after_pt=10, first=True)
        add_para(tf_w, body, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.38, space_after_pt=0)

    # 下部テイクアウェイバー
    style_rect(slide, 0.60, 6.10, 12.13, 0.68, fill=C_SURFACE, border=C_KEY, border_pt=1.0, corner_radius=0.025)
    _, tf_tk = add_textbox(slide, 0.84, 6.14, 11.65, 0.60, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_mixed_para(
        tf_tk,
        [
            ("○ 解決の要件： ", 14.5, True, C_KEY),
            ("厳格な情報保護と、手作業に頼らない効率的なAI分析を同時に満たす仕組みが必要です。", 14, False, C_TEXT),
        ],
        line_spacing=1.2,
        space_after_pt=0,
        first=True,
    )


def build_slide_03_purpose(prs: Presentation) -> None:
    """P3：目的（ダミー枠3箇所を新VIイラスト 08〜10 へ本実装）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "02 / 目的",
        "安全基盤・最新AI活用・現実的投資の3つを同時に実現します。",
        3,
    )

    # 上部コアメッセージバナー
    style_rect(slide, 0.60, 1.46, 12.13, 1.18, fill=C_SURFACE, border=C_KEY, border_pt=1.1, corner_radius=0.025)
    style_rect(slide, 0.60, 1.46, 0.10, 1.18, fill=C_KEY, border=None, rounded=False)
    _, tf_top = add_textbox(slide, 0.88, 1.52, 11.60, 1.06, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_top,
        "設計思想：「現場の生データを安全なデータへ変換し、AIで企業の核心的価値を引き出す」",
        size_pt=15.5,
        bold=True,
        color=C_KEY,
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

    # 3つの目的カード（各カード上部に新VI完成イラストを配置）
    cards = [
        (
            "目的 01",
            "生データを外に出さない\n安全基盤の確立",
            "外部通信を遮断した独立環境で前処理し、社内規程や委託契約に沿う基盤を整えます。",
            "08_purpose_security.png",
            C_KEY,
        ),
        (
            "目的 02",
            "最新の法人向けAIを\nそのまま業務活用",
            "安全化済みデータは、ChatGPT・Gemini・Copilot・Claude等へそのまま投入できます。",
            "09_purpose_ai.png",
            C_KEY_MID,
        ),
        (
            "目的 03",
            "高額な専用基盤不要の\n現実的投資で開始",
            "数千万円規模の閉域網を組まず、中小企業・専門機関でも無理なく継続できます。",
            "10_purpose_cost.png",
            C_KEY_DEEP,
        ),
    ]
    card_w = 3.85
    gap = 0.29
    for i, (badge, title_c, desc_c, img_name, color_c) in enumerate(cards):
        x = 0.60 + i * (card_w + gap)
        style_rect(slide, x, 2.82, card_w, 3.98, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
        style_rect(slide, x, 2.82, card_w, 0.07, fill=color_c, border=None, rounded=False)
        add_badge(slide, x + 0.20, 3.00, 1.30, 0.38, badge, fill=color_c, text_color=C_BASE, border=None, size_pt=14)
        # イラスト枠（薄サーフェス背景＋新VIイラスト）
        style_rect(slide, x + 0.20, 3.48, card_w - 0.40, 1.15, fill=C_SURFACE, border=C_BORDER, border_pt=0.75, corner_radius=0.03)
        add_picture_fitted(slide, img_name, x + 0.22, 3.50, card_w - 0.44, 1.11)

        _, tf_c = add_textbox(slide, x + 0.20, 4.74, card_w - 0.40, 1.98, margin_h=0.0, margin_v=0.0)
        add_para(tf_c, title_c, size_pt=15.5, bold=True, color=C_TEXT, line_spacing=1.22, space_after_pt=6, first=True)
        add_para(tf_c, desc_c, size_pt=14, bold=False, color=C_MUTED, line_spacing=1.30, space_after_pt=0)


def build_slide_04_feature_architecture(prs: Presentation) -> None:
    """P4：仕組みの全体像（3ゾーン物理エアギャップ・CUD記号併用）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "03 / 特徴 ① 仕組みの全体像",
        "通信を遮断した専用端末で無害化し、安全確認済みデータだけを外部AIへ渡します。",
        4,
    )

    # 上段：高精細パノラマ図解（新VI 3ゾーン）
    style_rect(slide, 0.60, 1.44, 12.13, 2.66, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
    add_picture_fitted(slide, "03_arch_airgap.png", 0.74, 1.50, 11.85, 2.54)

    # 下段：3エリア解説カード
    zones = [
        (
            0.60,
            "エリア 1 ｜ 通常業務エリア",
            "オンライン（社内環境）",
            "相談記録・日報・面談メモ等の原本を作成。対象ファイルのみを専用暗号化USBで移動します。",
            C_MUTED,
            C_BASE,
            C_BORDER,
            1.0,
        ),
        (
            4.74,
            "エリア 2 ｜ AI CleanGate",
            "× 完全オフライン（通信遮断）",
            "外部通信を遮断した専用端末内で個人情報・機密を自動マスク。個人PIN認証のうえ担当者が最終確認・承認します。",
            C_ACCENT,
            C_SURFACE_2,
            C_KEY,
            1.8,
        ),
        (
            8.88,
            "エリア 3 ｜ AI活用エリア",
            "○ オンライン（法人契約AI）",
            "安全確認済みデータだけを外部の法人向け生成AIへ投入し、傾向分析や報告書作成に活かします。",
            C_KEY,
            C_SURFACE,
            C_BORDER,
            1.0,
        ),
    ]
    w = 3.85
    for x, head, status, desc, status_col, bg, border, b_pt in zones:
        style_rect(slide, x, 4.26, w, 2.52, fill=bg, border=border, border_pt=b_pt, corner_radius=0.025)
        _, tf = add_textbox(slide, x + 0.18, 4.38, w - 0.36, 2.30, margin_h=0.0, margin_v=0.0)
        head_col = C_KEY if border == C_KEY else C_TEXT
        add_para(tf, head, size_pt=15, bold=True, color=head_col, line_spacing=1.18, space_after_pt=4, first=True)
        add_para(tf, status, size_pt=14, bold=True, color=status_col, line_spacing=1.15, space_after_pt=8)
        add_para(tf, desc, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.34, space_after_pt=0)


def build_slide_05_feature_process(prs: Presentation) -> None:
    """P5：多層安全化プロセス（深緑3階調）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "04 / 特徴 ② 多層安全化プロセス",
        "「自動マスク＋独立再チェック＋人間確認」の多層防御で、安全性を担保します。",
        5,
    )

    # 左カラム：3段階チェック新イラスト＋キャプション
    style_rect(slide, 0.60, 1.46, 5.10, 5.34, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
    add_picture_fitted(slide, "04_security_3step.png", 0.74, 1.56, 4.82, 3.68)
    style_rect(slide, 0.80, 5.36, 4.70, 1.28, fill=C_SURFACE, border=C_KEY, border_pt=1.0, corner_radius=0.03)
    _, tf_cap = add_textbox(slide, 0.96, 5.42, 4.38, 1.16, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_cap,
        "✓ 機械チェックと人間の最終確認を組み合わせ、漏洩リスクを構造的に抑えます。",
        size_pt=14,
        bold=True,
        color=C_KEY,
        line_spacing=1.32,
        space_after_pt=0,
        first=True,
    )

    # 右カラム：縦3段のゆとりあるステップカード
    steps = [
        (
            "第1段階",
            "定型情報・固有名称の自動マスク（標準）",
            "氏名・住所・電話番号等に加え、職員名・取引先名・地域名称を専用辞書で一括保護（タグ置換）します。",
            C_KEY_MID,
        ),
        (
            "第2段階",
            "文脈保持の抽象化・仮名化（拡張予定）",
            "具体表現を「70代男性」「地元製造業」等へ変換する高度抽象化は、今後のオプション・段階拡張として予定しています。",
            C_KEY,
        ),
        (
            "第3段階",
            "独立再チェック ＋ PIN認証・人間確認",
            "別観点の再チェックで残存疑いを赤警告。個人PIN認証済みの担当者が承認し、改ざん検知付きで自動記録します。",
            C_KEY_DEEP,
        ),
    ]
    for i, (st, head, desc, col) in enumerate(steps):
        y = 1.46 + i * 1.83
        style_rect(slide, 5.96, y, 6.77, 1.68, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
        style_rect(slide, 5.96, y, 0.10, 1.68, fill=col, border=None, rounded=False)
        add_badge(slide, 6.24, y + 0.16, 1.30, 0.40, st, fill=col, text_color=C_BASE, border=None, size_pt=14)
        _, tf_h = add_textbox(slide, 7.66, y + 0.14, 4.92, 0.44, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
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

    # 左カード：POINT 01 専用端末
    style_rect(slide, 0.60, 1.46, 5.90, 5.34, fill=C_SURFACE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
    style_rect(slide, 0.60, 1.46, 5.90, 0.07, fill=C_KEY, border=None, rounded=False)
    add_badge(slide, 0.84, 1.68, 1.48, 0.40, "POINT 01", fill=C_KEY, text_color=C_BASE, border=None, size_pt=14)
    _, tf_l = add_textbox(slide, 0.84, 2.16, 5.42, 1.56, margin_h=0.0, margin_v=0.0)
    add_para(tf_l, "既存PCを流用しない「専用端末」での一式納品", size_pt=16, bold=True, color=C_KEY, line_spacing=1.22, space_after_pt=6, first=True)
    add_para(
        tf_l,
        "外部通信経路を端末レベルで遮断し、不要アプリを排除した専用機として納品。起動と電源操作だけで迷わず扱えます。",
        size_pt=14,
        bold=False,
        color=C_TEXT,
        line_spacing=1.32,
        space_after_pt=0,
    )
    add_screenshot_fitted(
        slide,
        "012_デスクトップ画面_AI-CleanGate-icon.png",
        0.84,
        3.82,
        2.62,
        2.12,
        frame_fill=C_BASE,
        frame_border=C_BORDER,
    )
    add_screenshot_fitted(
        slide,
        "011_デスクトップ画面_電源オフ＆再起動.png",
        3.64,
        3.82,
        2.62,
        2.12,
        frame_fill=C_BASE,
        frame_border=C_BORDER,
    )
    _, tf_lc = add_textbox(slide, 0.84, 6.08, 5.42, 0.56, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_lc,
        "▲ 実機画面：専用アイコンと電源ボタンのみの構成",
        size_pt=14,
        bold=True,
        color=C_KEY,
        align=PP_ALIGN.CENTER,
        line_spacing=1.18,
        space_after_pt=0,
        first=True,
    )

    # 右カード：POINT 02 迷わない1画面運用
    style_rect(slide, 6.83, 1.46, 5.90, 5.34, fill=C_SURFACE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
    style_rect(slide, 6.83, 1.46, 5.90, 0.07, fill=C_KEY_MID, border=None, rounded=False)
    add_badge(slide, 7.07, 1.68, 1.48, 0.40, "POINT 02", fill=C_KEY_MID, text_color=C_BASE, border=None, size_pt=14)
    _, tf_r = add_textbox(slide, 7.07, 2.16, 5.42, 1.20, margin_h=0.0, margin_v=0.0)
    add_para(tf_r, "IT専任者不在でも迷わない1画面運用", size_pt=16, bold=True, color=C_KEY, line_spacing=1.22, space_after_pt=6, first=True)
    add_para(
        tf_r,
        "個人PINログイン後、「外部通信 遮断中」を常時表示。ファイル投入だけで即座に安全化処理が始まります。",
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
        frame_fill=C_BASE,
        frame_border=C_BORDER,
    )
    _, tf_rc = add_textbox(slide, 7.07, 6.16, 5.42, 0.52, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_rc,
        "▲ 画面イメージ：ログイン後の基本操作画面",
        size_pt=14,
        bold=True,
        color=C_KEY,
        align=PP_ALIGN.CENTER,
        line_spacing=1.18,
        space_after_pt=0,
        first=True,
    )


def build_slide_07_demo_flow(prs: Presentation) -> None:
    """P7：実画面デモ ① 基本操作フロー（一括投入→並列比較→USB保存）."""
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
            C_KEY_MID,
        ),
        (
            "STEP 2",
            "原文・匿名化を並列比較",
            "042_ファイル詳細（原文vs匿名化後・PASS状態）.png",
            "色分け表示で変換箇所を直感確認。問題なければ「確認OK」で確定します。",
            C_KEY,
        ),
        (
            "STEP 3",
            "安全化後にUSBへ保存",
            "056_ファイル詳細（原文vs匿名化後・USBに保存）.png",
            "確定データを専用USBへ一括出力。完了後はワンクリックでログアウトでき、100件単位の連続処理にも対応します。",
            C_KEY_DEEP,
        ),
    ]
    cw = 3.85
    cgap = 0.29
    for i, (badge, head, img_name, desc, col) in enumerate(steps):
        x = 0.60 + i * (cw + cgap)
        style_rect(slide, x, 1.46, cw, 5.34, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
        style_rect(slide, x, 1.46, cw, 0.07, fill=col, border=None, rounded=False)
        add_badge(slide, x + 0.16, 1.66, 1.18, 0.38, badge, fill=col, text_color=C_BASE, border=None, size_pt=14)
        _, tf_h = add_textbox(slide, x + 1.42, 1.64, cw - 1.56, 0.42, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_h, head, size_pt=14.5, bold=True, color=col, line_spacing=1.15, space_after_pt=0, first=True)

        add_screenshot_fitted(
            slide,
            img_name,
            x + 0.14,
            2.14,
            cw - 0.28,
            2.96,
            frame_fill=C_SURFACE,
            frame_border=C_BORDER,
        )

        _, tf_d = add_textbox(slide, x + 0.18, 5.20, cw - 0.36, 1.48, margin_h=0.0, margin_v=0.0)
        add_para(tf_d, desc, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.34, space_after_pt=0, first=True)

        if i < 2:
            add_arrow_right(slide, x + cw + 0.05, 3.48, 0.19, 0.28, color=C_BORDER_STRONG)


def build_slide_08_demo_safety(prs: Presentation) -> None:
    """P8：実画面デモ ② 二重安全装置（赤警告 ▲ → 手動修正 → 深緑PASS ✓）."""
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
            "▲ 警告 ①",
            "残存疑いを赤警告（地元辞書も同時保護）",
            "052_ファイル詳細（原文vs匿名化後・残存疑い）.png",
            "電話番号の断片を「要確認」と赤警告。駅名・地域名など固有辞書も一括保護します。",
            C_ACCENT,
            C_ACCENT_SOFT,
            C_ACCENT_BORDER,
        ),
        (
            6.81,
            "✓ 確定 ②",
            "手動修正でマスク → 即座に自動チェックPASS",
            "054_ファイル詳細（原文vs匿名化後・手動修正中）.png",
            "該当箇所を画面上で直接修正すると再チェックが即実行され、緑のPASSを確認して確定できます。",
            C_KEY,
            C_SURFACE,
            C_BORDER,
        ),
    ]
    for x, badge, head, img_name, desc, col, bg, border in panels:
        style_rect(slide, x, 1.44, 5.92, 5.38, fill=C_BASE, border=border, border_pt=1.2, corner_radius=0.025)
        style_rect(slide, x, 1.44, 5.92, 0.07, fill=col, border=None, rounded=False)
        add_badge(slide, x + 0.16, 1.62, 1.24, 0.38, badge, fill=col, text_color=C_BASE, border=None, size_pt=14)
        _, tf_h = add_textbox(slide, x + 1.48, 1.60, 4.32, 0.42, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_h, head, size_pt=14, bold=True, color=col, line_spacing=1.15, space_after_pt=0, first=True)

        add_screenshot_fitted(
            slide,
            img_name,
            x + 0.16,
            2.08,
            5.60,
            3.72,
            frame_fill=C_SURFACE,
            frame_border=C_BORDER,
        )

        style_rect(slide, x + 0.16, 5.88, 5.60, 0.82, fill=bg, border=border, border_pt=0.8, corner_radius=0.03)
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

    # 左カラム：効果新イラスト
    style_rect(slide, 0.60, 1.48, 4.80, 5.30, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
    add_picture_fitted(slide, "05_benefits_value.png", 0.76, 1.62, 4.48, 5.02)

    # 右カラム：3つの効果カード
    effects = [
        (
            "効果 01",
            "現場負担の大幅軽減",
            "手作業では回らなかった大量記録の加工を自動化・標準化。担当者は要確認箇所のチェックに集中できます。",
            C_KEY_MID,
        ),
        (
            "効果 02",
            "知見の組織資産化と分析高度化",
            "個人に埋もれていた記録を横断分析。離脱・課題の予兆把握、新人教育資料や報告書の根拠づくりに活かせます。",
            C_KEY,
        ),
        (
            "効果 03",
            "監査・取引先・行政への説明責任",
            "隔離端末での無害化と個人PIN認証・最終承認ログ（改ざん検知・時刻異常監視付き）を自動保存し、監査や委託元へ客観的に説明できます。",
            C_KEY_DEEP,
        ),
    ]
    for i, (tag, head, desc, col) in enumerate(effects):
        y = 1.48 + i * 1.82
        style_rect(slide, 5.66, y, 7.07, 1.66, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
        style_rect(slide, 5.66, y, 0.10, 1.66, fill=col, border=None, rounded=False)
        add_badge(slide, 5.94, y + 0.16, 1.30, 0.40, tag, fill=C_SURFACE, text_color=col, border=C_BORDER, size_pt=14)
        _, tf_h = add_textbox(slide, 7.38, y + 0.14, 5.18, 0.44, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_h, head, size_pt=16, bold=True, color=C_TEXT, line_spacing=1.15, space_after_pt=0, first=True)
        _, tf_d = add_textbox(slide, 5.94, y + 0.66, 6.60, 0.90, margin_h=0.0, margin_v=0.0)
        add_para(tf_d, desc, size_pt=14, bold=False, color=C_MUTED, line_spacing=1.34, space_after_pt=0, first=True)


def build_slide_10_use_cases_formats(prs: Presentation) -> None:
    """P10：主な対象業務と対応ファイル形式（右ダミー枠を 11_usecase_hub.png へ本実装）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "09 / 主な対象業務と対応ファイル形式",
        "日々の蓄積文書を幅広くカバーし、横断分析や報告書作成へ活かせます。",
        10,
    )

    _, tf_sec = add_textbox(slide, 0.60, 1.42, 7.65, 0.40, margin_h=0.0, margin_v=0.0)
    add_para(tf_sec, "特に高い効果を発揮する対象業務（日次・月次文書の横断活用）", size_pt=15, bold=True, color=C_KEY, line_spacing=1.15, space_after_pt=0, first=True)

    # 左カラム：5業務リスト
    use_cases = [
        ("相談記録・支援日報", "傾向分析・支援品質の標準化・離脱予兆の早期把握", C_KEY),
        ("面談カルテ・審査メモ", "要点整理・属人知見のナレッジ共有・引き継ぎ効率化", C_KEY),
        ("苦情・問い合わせ履歴", "発生要因の分類・再発防止策の立案・品質改善", C_KEY),
        ("営業報告書・商談記録", "受注の勝ち筋抽出・提案書改善・営業ナレッジ展開", C_KEY_MID),
        ("顧客・住民アンケート", "潜在ニーズの横断分類・次期企画や提言の根拠づくり", C_KEY_MID),
    ]
    for i, (t, d, col) in enumerate(use_cases):
        y = 1.90 + i * 0.66
        style_rect(slide, 0.60, y, 7.65, 0.58, fill=C_BASE, border=C_BORDER, border_pt=0.9, corner_radius=0.03)
        style_rect(slide, 0.60, y, 0.09, 0.58, fill=col, border=None, rounded=False)
        _, tf = add_textbox(slide, 0.82, y + 0.04, 7.30, 0.50, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_mixed_para(
            tf,
            [(t + "：", 14, True, C_TEXT), (d, 14, False, C_MUTED)],
            line_spacing=1.15,
            space_after_pt=0,
            first=True,
        )

    # 右カラム：多様な業務文書集約イラスト（本実装）
    style_rect(slide, 8.52, 1.46, 4.21, 3.68, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
    add_picture_fitted(slide, "11_usecase_hub.png", 8.64, 1.54, 3.97, 3.52)

    # 下段：対応ファイル形式バー
    style_rect(slide, 0.60, 5.34, 12.13, 1.44, fill=C_SURFACE, border=C_KEY, border_pt=1.0, corner_radius=0.025)
    _, tf_f = add_textbox(slide, 0.88, 5.44, 11.57, 1.24, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_f, "対応ファイル形式（日常業務の主要テキスト系文書をカバー）", size_pt=15.5, bold=True, color=C_KEY, line_spacing=1.2, space_after_pt=8, first=True)
    add_mixed_para(
        tf_f,
        [
            ("○ 対応形式： ", 14.5, True, C_TEXT),
            ("テキスト（.txt）／ CSV ／ Word（.docx）／ Excel（.xlsx）／ テキスト抽出可能な PDF", 14.5, True, C_KEY),
        ],
        line_spacing=1.25,
        space_after_pt=6,
    )
    add_para(tf_f, "× 非対象：紙書類・スキャン画像データの文字読み取り（OCR）は非対象です。", size_pt=14, bold=False, color=C_MUTED, line_spacing=1.2, space_after_pt=0)


def build_slide_11_models(prs: Presentation) -> None:
    """P11：3モデルラインナップ（ダミー枠3箇所を 12〜14 へ本実装・推奨主力バッジ1点赤強調）."""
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
            "12_model_entry.png",
            False,
        ),
        (
            "ミッドレンジ",
            "★ 推奨主力",
            "省スペース一体型（高速）",
            "日常処理から横断分析まで実用速度で快適に稼働する主力モデルです。",
            "推奨：営業店・士業・中堅部門",
            "13_model_mid.png",
            True,
        ),
        (
            "ハイエンド",
            "大量一括処理向け",
            "大容量・据置モデル",
            "数千件規模の記録をまとめて高速一括処理するハイパワー据置モデルです。",
            "推奨：本部・審査部門・大型案件",
            "14_model_high.png",
            False,
        ),
    ]
    mw = 3.85
    mgap = 0.29
    for i, (m_name, badge_text, m_form, m_desc, m_target, img_name, is_main) in enumerate(models):
        x = 0.60 + i * (mw + mgap)
        bg = C_SURFACE_2 if is_main else C_BASE
        border = C_KEY if is_main else C_BORDER
        b_pt = 2.0 if is_main else 1.0
        style_rect(slide, x, 1.48, mw, 5.32, fill=bg, border=border, border_pt=b_pt, corner_radius=0.025)

        add_badge(
            slide,
            x + 0.20,
            1.66,
            2.05 if not is_main else 1.75,
            0.38,
            badge_text,
            fill=C_ACCENT if is_main else C_SURFACE,
            text_color=C_BASE if is_main else C_MUTED,
            border=None if is_main else C_BORDER,
            size_pt=14,
        )
        # 端末外観＆性能バランス図解（本実装）
        style_rect(slide, x + 0.20, 2.14, mw - 0.40, 1.42, fill=C_SURFACE_2 if is_main else C_SURFACE, border=C_BORDER, border_pt=0.75, corner_radius=0.03)
        add_picture_fitted(slide, img_name, x + 0.22, 2.16, mw - 0.44, 1.38)

        _, tf = add_textbox(slide, x + 0.20, 3.66, mw - 0.40, 2.26, margin_h=0.0, margin_v=0.0)
        add_para(tf, m_name, size_pt=19, bold=True, color=C_KEY if is_main else C_TEXT, line_spacing=1.15, space_after_pt=4, first=True)
        add_para(tf, m_form, size_pt=14, bold=True, color=C_KEY if is_main else C_MUTED, line_spacing=1.18, space_after_pt=8)
        add_para(tf, m_desc, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.34, space_after_pt=0)

        # 下部推奨枠
        style_rect(
            slide,
            x + 0.20,
            6.04,
            mw - 0.40,
            0.58,
            fill=C_BASE if is_main else C_SURFACE,
            border=C_KEY if is_main else C_BORDER,
            border_pt=0.9,
            corner_radius=0.03,
        )
        _, tf_t = add_textbox(slide, x + 0.26, 6.08, mw - 0.52, 0.50, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_t, m_target, size_pt=14, bold=True, color=C_KEY if is_main else C_MUTED, align=PP_ALIGN.CENTER, line_spacing=1.1, space_after_pt=0, first=True)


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
        # 上部：直販プラン識別バー（白地＋深緑枠で標準プランの濃緑塗りと即識別）
        style_rect(slide, 0.60, 1.44, 12.13, 0.62, fill=C_SURFACE, border=C_KEY, border_pt=1.4, corner_radius=0.025)
        _, tf_dir = add_textbox(slide, 0.84, 1.48, 11.65, 0.54, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_mixed_para(
            tf_dir,
            [
                ("【直販プラン】対象： ", 14.5, True, C_KEY),
                ("小規模事業者 ／ 中小企業 ／ NPO法人 ／ 地域支援事業所（直接販売向け）", 14.5, True, C_TEXT),
            ],
            align=PP_ALIGN.CENTER,
            line_spacing=1.15,
            space_after_pt=0,
            first=True,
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
                C_KEY,
                C_BASE,
            ),
            (
                6.83,
                "監査・セキュリティ",
                "7日保持・改ざん検知を搭載",
                "個人PIN認証・権限分離に加え、改ざん検知・時刻異常監視付きの運用ログと暗号化バックアップを標準搭載しています。",
                [
                    "確認日時・担当者IDを自動記録（本文非保存）",
                    "過去7日分を自動ローテーション・提出出力可",
                    "無操作自動ロック・暗号化バックアップ復元対応",
                ],
                C_KEY_MID,
                C_SURFACE,
            ),
        ]
        for x, badge, head, body, bullets, col, bg in cards:
            style_rect(slide, x, 2.24, 5.90, 4.52, fill=bg, border=C_BORDER, border_pt=1.1, corner_radius=0.025)
            style_rect(slide, x, 2.24, 5.90, 0.07, fill=col, border=None, rounded=False)
            add_badge(slide, x + 0.28, 2.50, 2.35, 0.42, badge, fill=col, text_color=C_BASE, border=None, size_pt=14)
            _, tf = add_textbox(slide, x + 0.28, 3.06, 5.34, 3.54, margin_h=0.0, margin_v=0.0)
            add_para(tf, head, size_pt=17.5, bold=True, color=col, line_spacing=1.24, space_after_pt=12, first=True)
            add_para(tf, body, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.38, space_after_pt=16)
            for b in bullets:
                add_mixed_para(
                    tf,
                    [("✓ ", 14.5, True, col), (b, 14, True, C_TEXT)],
                    line_spacing=1.36,
                    space_after_pt=8,
                )
    else:
        add_chrome(
            slide,
            "11 / 標準プランの特長",
            "厳格な調達・監査要件と5年後の最新化まで見据えた標準プランです。",
            page_num,
        )
        # 上部：対象セグメント明示バー（濃緑塗り）
        style_rect(slide, 0.60, 1.44, 12.13, 0.66, fill=C_KEY, border=None, corner_radius=0.025)
        _, tf_tgt = add_textbox(slide, 0.84, 1.48, 11.65, 0.58, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_mixed_para(
            tf_tgt,
            [
                ("対象： ", 14.5, True, C_KEY_PALE),
                ("金融機関紹介 ／ 金融機関 ／ 医療法人 ／ 行政案件受託NPO ／ 士業法人", 15, True, C_BASE),
            ],
            align=PP_ALIGN.CENTER,
            line_spacing=1.15,
            space_after_pt=0,
            first=True,
        )

        # 下部：標準プランの3本柱カード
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
                C_KEY,
                C_BASE,
            ),
            (
                "監査・セキュリティ",
                "5年間保持・改ざん検知を搭載",
                "個人PIN認証・権限分離に加え、改ざん検知と時刻異常監視を備えた監査ログを5年間保持します。",
                [
                    "日時・担当者・結果を自動記録（本文非保存）",
                    "改ざん整合性検証・監査提出用USB出力に対応",
                    "暗号化バックアップによる代替機復元に対応",
                ],
                C_KEY_MID,
                C_SURFACE,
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
                C_KEY_DEEP,
                C_BASE,
            ),
        ]
        cw = 3.85
        cgap = 0.29
        for i, (badge, head, body, bullets, col, bg) in enumerate(std_cards):
            x = 0.60 + i * (cw + cgap)
            style_rect(slide, x, 2.28, cw, 4.48, fill=bg, border=C_BORDER, border_pt=1.1, corner_radius=0.025)
            style_rect(slide, x, 2.28, cw, 0.07, fill=col, border=None, rounded=False)
            add_badge(slide, x + 0.22, 2.52, 2.25, 0.40, badge, fill=col, text_color=C_BASE, border=None, size_pt=14)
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
    """P13 / P13b：価格設定の透明性（主力モデルの初期合計目安1箇所のみ赤強調）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    if is_direct:
        set_slide_hidden(slide, True)
        add_chrome(
            slide,
            "12 / 価格設定の透明性（直販プラン）",
            "最適PC実費精算・ソフト月額0円・一律構築費で、導入しやすい価格を実現します。",
            page_num,
            note_text="※本資料の価格はすべて税抜価格です。端末は最適PC実費精算（監査・認証・バックアップ機能標準搭載）。",
        )
        hdr_bg = C_KEY_MID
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
            note_text="※本資料の価格はすべて税抜価格です。端末は調達時実費精算（監査・認証・バックアップ機能標準搭載）。",
        )
        hdr_bg = C_KEY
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
        style_rect(slide, x, 1.48, pw, 1.84, fill=C_SURFACE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
        style_rect(slide, x, 1.48, pw, 0.06, fill=hdr_bg, border=None, rounded=False)
        _, tf = add_textbox(slide, x + 0.18, 1.60, pw - 0.36, 1.64, margin_h=0.0, margin_v=0.0)
        add_para(tf, p_tag, size_pt=14, bold=True, color=hdr_bg, line_spacing=1.1, space_after_pt=4, first=True)
        add_para(tf, p_head, size_pt=15, bold=True, color=C_TEXT, line_spacing=1.18, space_after_pt=6)
        add_para(tf, p_desc, size_pt=14, bold=False, color=C_MUTED, line_spacing=1.28, space_after_pt=0)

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
            color=C_BASE,
            bg=hdr_bg,
            align=PP_ALIGN.CENTER if ci >= 1 else PP_ALIGN.LEFT,
            border_hex="0B382B",
        )

    for ri, (c0, c1, c2, c3, highlight) in enumerate(table_data, start=1):
        row_bg = C_SURFACE_2 if highlight else (C_BASE if ri % 2 == 1 else C_SURFACE)
        for ci, val in enumerate([c0, c1, c2, c3]):
            is_total = (ci == 3)
            # 最重要数値（主力モデルの初期合計）1箇所のみクリムゾン赤で強調
            if is_total and highlight:
                cell_col = C_ACCENT
                cell_pt = 17.5
                cell_weight = "bold"
            elif is_total:
                cell_col = C_KEY
                cell_pt = 15.5
                cell_weight = "bold"
            else:
                cell_col = C_KEY_DEEP if highlight else C_TEXT
                cell_pt = 14.0
                cell_weight = "semibold" if (highlight or ci == 0) else "regular"
            format_cell(
                tbl.cell(ri, ci),
                val,
                size_pt=cell_pt,
                weight=cell_weight,
                color=cell_col,
                bg=row_bg,
                align=PP_ALIGN.CENTER if ci >= 1 else PP_ALIGN.LEFT,
            )


def _build_tco_comparison_slide(prs: Presentation, *, is_direct: bool, page_num: int) -> None:
    """P14 / P14b：1年・3年・6年 総コスト比較表（最重要6年TCO 1〜2箇所のみ赤強調）."""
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
        ours_hdr = C_KEY_MID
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
            ("3年 総コスト", "104〜114万円", "約210〜220万円", "約243万円〜", "約167〜550万円", True),
            ("6年 総コスト", "158〜168万円", "約390〜400万円", "約321万円〜", "約329〜1,090万", True),
        ]
        bottom_head = "○ 法定耐用年数（PC 4年／サーバー 5年）を踏まえた長期視点"
        bottom_body = "5年目に端末を1回買い替えても、ソフト月額0円の当社はA社・B社・C社に対し大幅な優位を維持します。"
    else:
        add_chrome(
            slide,
            "13 / 総コスト比較：1年・3年・6年（標準プラン・端末代込）",
            "端末代込みの支払総額で比較すると、長期運用ほど総コスト差が大きく広がります。",
            page_num,
            note_text="※当社・A社は同端末52万円込（A社は保守・辞書・構築別）。C社は専用端末不要・外部送信あり。",
        )
        ours_hdr = C_KEY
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
            ("3年 総コスト", "146万円", "約237万円", "約243万円〜", "約167〜550万円", True),
            ("6年 総コスト", "200万円", "約417万円", "約321万円〜", "約329〜1,090万", True),
        ]
        bottom_head = "○ 法定耐用年数（PC 4年／サーバー 5年）と 5年経過後アップグレード込み試算"
        bottom_body = "5年後に新端末入替＋最新版アップグレード（40万＋52万）を行っても当社292万円（既存継続240万円）。\nA社（約469万円）・B社（321万円〜＋更新費）・C社（329万円〜）を大きく下回ります。"

    rows, cols = 6, 5
    tbl_shape = slide.shapes.add_table(rows, cols, Inches(0.60), Inches(1.38), Inches(12.13), Inches(4.18))
    tbl = tbl_shape.table
    for ci, cw in enumerate([2.13, 2.45, 2.55, 2.50, 2.50]):
        tbl.columns[ci].width = Inches(cw)

    for ci, h_text in enumerate(headers):
        bg = ours_hdr if ci == 1 else C_TEXT
        format_cell(
            tbl.cell(0, ci),
            h_text,
            size_pt=14,
            bold=True,
            color=C_BASE,
            bg=bg,
            align=PP_ALIGN.CENTER if ci >= 1 else PP_ALIGN.LEFT,
            border_hex="0B382B",
            margin_h=0.06,
        )

    for ri, (c0, c1, c2, c3, c4, is_tco) in enumerate(comp_rows, start=1):
        base_bg = C_BASE if ri % 2 == 1 else C_SURFACE
        is_6yr = (ri == 5)
        for ci, val in enumerate([c0, c1, c2, c3, c4]):
            is_ours = (ci == 1)
            cell_bg = C_SURFACE_2 if is_ours else base_bg
            if is_ours and is_6yr:
                cell_col = C_ACCENT
                cell_pt = 16.5
                cell_weight = "bold"
            elif is_ours:
                cell_col = C_KEY
                cell_pt = 15.0 if is_tco else 14.0
                cell_weight = "bold" if is_tco else "semibold"
            else:
                cell_col = C_TEXT
                cell_pt = 14.0
                cell_weight = "semibold" if (is_tco or ci == 0) else "regular"
            format_cell(
                tbl.cell(ri, ci),
                val,
                size_pt=cell_pt,
                weight=cell_weight,
                color=cell_col,
                bg=cell_bg,
                align=PP_ALIGN.CENTER if ci >= 1 else PP_ALIGN.LEFT,
                margin_h=0.06,
            )

    # 下部：法定耐用年数・5年目買替補足バー
    style_rect(slide, 0.60, 5.70, 12.13, 1.12, fill=C_SURFACE, border=C_KEY, border_pt=1.1, corner_radius=0.025)
    style_rect(slide, 0.60, 5.70, 0.10, 1.12, fill=ours_hdr, border=None, rounded=False)
    _, tf_bt = add_textbox(slide, 0.90, 5.76, 11.62, 1.00, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_bt, bottom_head, size_pt=14.5, bold=True, color=C_KEY, line_spacing=1.15, space_after_pt=4, first=True)
    add_para(tf_bt, bottom_body, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.28, space_after_pt=0)


def build_slide_15_dict_overview(prs: Presentation) -> None:
    """P15：辞書カスタマイズオプション概要と1件単価（料金目安1箇所赤強調）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "14 / 辞書カスタマイズオプション ① 概要・料金目安",
        "地域・業界に特化した専用マスタ辞書を、買い切りオプションで事前搭載できます。",
        15,
    )

    # 左カラム：新VIイラスト＋標準辞書との違い
    style_rect(slide, 0.60, 1.48, 4.95, 3.24, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
    add_picture_fitted(slide, "06_dict_custom.png", 0.76, 1.56, 4.63, 3.08)

    style_rect(slide, 0.60, 4.88, 4.95, 1.90, fill=C_SURFACE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
    _, tf_diff = add_textbox(slide, 0.82, 4.98, 4.52, 1.70, margin_h=0.0, margin_v=0.0)
    add_para(tf_diff, "初期導入費の標準辞書との違い", size_pt=15, bold=True, color=C_KEY, line_spacing=1.18, space_after_pt=8, first=True)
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

    # 右カラム：提供条件3カード
    conds = [
        (
            "条件 01",
            "買い切り提供（月額課金なし）",
            "導入時または必要時に単発で追加できます。\n毎月のライセンス料は一切発生しません。",
            C_KEY_MID,
            False,
        ),
        (
            "条件 02",
            "あるがまま（AS-IS）でのご提供",
            "弊社整備済みのマスタ辞書を現状有姿にて\n端末へ事前搭載してお渡しします。",
            C_KEY,
            False,
        ),
        (
            "料金目安",
            "1件あたり 50円（目安：400件 2万円）",
            "件数に応じた明快な単価設定（例：800件＝4万円）。必要な規模だけ柔軟に追加できます。",
            C_KEY_DEEP,
            True,
        ),
    ]
    for i, (tag, head, desc, col, is_price) in enumerate(conds):
        y = 1.48 + i * 1.82
        style_rect(
            slide,
            5.82,
            y,
            6.91,
            1.66,
            fill=C_SURFACE_2 if is_price else C_BASE,
            border=C_KEY if is_price else C_BORDER,
            border_pt=1.4 if is_price else 1.0,
            corner_radius=0.025,
        )
        style_rect(slide, 5.82, y, 0.10, 1.66, fill=col, border=None, rounded=False)
        add_badge(slide, 6.10, y + 0.16, 1.38, 0.40, tag, fill=col, text_color=C_BASE, border=None, size_pt=14)
        _, tf_h = add_textbox(slide, 7.62, y + 0.14, 4.96, 0.44, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_h, head, size_pt=16 if is_price else 15.5, bold=True, color=C_ACCENT if is_price else col, line_spacing=1.15, space_after_pt=0, first=True)
        _, tf_d = add_textbox(slide, 6.10, y + 0.66, 6.42, 0.90, margin_h=0.0, margin_v=0.0)
        add_para(tf_d, desc, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.34, space_after_pt=0, first=True)


def build_slide_16_dict_lineup(prs: Presentation) -> None:
    """P16：5種マスタ辞書ラインナップ一覧."""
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
            color=C_BASE,
            bg=C_KEY,
            align=PP_ALIGN.CENTER if ci == 1 else PP_ALIGN.LEFT,
            border_hex="0B382B",
        )

    dict_rows = [
        ("地名辞書", "2万円〜", "対象エリアの町名・字名・地域通称の網羅検出"),
        ("駅名辞書", "2万円〜", "沿線・近隣エリアの鉄道駅名・最寄り表記の検出"),
        ("会社名辞書", "2万円〜", "地域企業・地場取引先・関連法人名称の一括検出"),
        ("医療機関名辞書", "2万円〜", "病院・クリニック・診療所・薬局名の網羅検出"),
        ("小中高大学校名辞書", "2万円〜", "近隣の小学校・中学校・高校・大学名の検出"),
    ]
    for ri, (d_name, d_price, d_desc) in enumerate(dict_rows, start=1):
        bg = C_BASE if ri % 2 == 1 else C_SURFACE
        format_cell(tbl.cell(ri, 0), d_name, size_pt=15, bold=True, color=C_TEXT, bg=bg)
        format_cell(tbl.cell(ri, 1), d_price, size_pt=15.5, bold=True, color=C_KEY, bg=bg, align=PP_ALIGN.CENTER)
        format_cell(tbl.cell(ri, 2), d_desc, size_pt=14, bold=False, color=C_MUTED, bg=bg)

    style_rect(slide, 0.60, 5.94, 12.13, 0.84, fill=C_SURFACE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
    _, tf_n = add_textbox(slide, 0.86, 6.00, 11.60, 0.72, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_n,
        "※導入後の継続的な辞書更新をご希望の場合は、次頁の「更新辞書データ送付（USB）」をご利用ください。",
        size_pt=14,
        bold=False,
        color=C_MUTED,
        line_spacing=1.25,
        space_after_pt=0,
        first=True,
    )


def build_slide_17_maintenance(prs: Presentation) -> None:
    """P17：分離型保守オプション（ダミー枠2箇所を 15・16 へ本実装・主力フル保守1点赤強調）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "16 / 保守オプション（分離型・任意選択）",
        "必要な項目だけを選べる分離型保守で、故障対策と辞書更新を低負担で支えます。",
        17,
        note_text="※OS・AI刷新は5年経過後アップグレードで対応（標準）。保守内容・金額の調整もご相談ください。",
    )

    # 左カード：保守① 代替機提供保証
    style_rect(slide, 0.60, 1.46, 5.92, 4.10, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
    style_rect(slide, 0.60, 1.46, 5.92, 0.07, fill=C_KEY, border=None, rounded=False)
    add_badge(slide, 0.84, 1.66, 2.08, 0.38, "保守オプション ①", fill=C_SURFACE, text_color=C_KEY, border=C_BORDER, size_pt=14)
    style_rect(slide, 0.84, 2.12, 5.44, 1.06, fill=C_SURFACE, border=C_BORDER, border_pt=0.75, corner_radius=0.03)
    add_picture_fitted(slide, "15_maint_backup.png", 0.86, 2.14, 5.40, 1.02)
    _, tf_m1 = add_textbox(slide, 0.84, 3.26, 5.44, 2.20, margin_h=0.0, margin_v=0.0)
    add_para(tf_m1, "故障修理時の代替機提供保証", size_pt=16, weight="semibold", color=C_TEXT, line_spacing=1.18, space_after_pt=4, first=True)
    add_para(tf_m1, "月額 5,000円（ハイエンド 10,000円）", size_pt=14.5, weight="bold", color=C_KEY, line_spacing=1.18, space_after_pt=8)
    add_para(
        tf_m1,
        "・故障受付後に代替機を手配（目安：10〜14営業日）。\n"
        "・暗号化バックアップで設定・辞書・監査ログを安全移行。\n"
        "・故障時実費：代替機 月2万円＋修理実費（返却時初期化）。",
        size_pt=14,
        bold=False,
        color=C_MUTED,
        line_spacing=1.24,
        space_after_pt=0,
    )

    # 右カード：保守② 更新辞書データ送付（USB）
    style_rect(slide, 6.81, 1.46, 5.92, 4.10, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
    style_rect(slide, 6.81, 1.46, 5.92, 0.07, fill=C_KEY_MID, border=None, rounded=False)
    add_badge(slide, 7.05, 1.66, 2.08, 0.38, "保守オプション ②", fill=C_SURFACE, text_color=C_KEY_MID, border=C_BORDER, size_pt=14)
    style_rect(slide, 7.05, 2.12, 5.44, 1.06, fill=C_SURFACE, border=C_BORDER, border_pt=0.75, corner_radius=0.03)
    add_picture_fitted(slide, "16_maint_usb.png", 7.07, 2.14, 5.40, 1.02)
    _, tf_m2 = add_textbox(slide, 7.05, 3.26, 5.44, 2.20, margin_h=0.0, margin_v=0.0)
    add_para(tf_m2, "更新辞書データ送付（USB）", size_pt=16, weight="semibold", color=C_TEXT, line_spacing=1.18, space_after_pt=4, first=True)
    add_para(tf_m2, "月額 10,000円（全モデル一律）", size_pt=14.5, weight="bold", color=C_KEY_MID, line_spacing=1.18, space_after_pt=8)
    add_para(
        tf_m2,
        "・職員名・取引先名・地域名称の更新辞書をUSBで送付。\n"
        "・画面上からワンクリック安全取込（自社語句を保護）。\n"
        "・日常語句追加や他拠点展開用の辞書出力にも対応します。",
        size_pt=14,
        bold=False,
        color=C_MUTED,
        line_spacing=1.24,
        space_after_pt=0,
    )

    # 下部：月額保守の目安サマリーバー（主力フル保守1点赤強調）
    style_rect(slide, 0.60, 5.72, 12.13, 1.08, fill=C_SURFACE, border=C_KEY, border_pt=1.0, corner_radius=0.025)
    _, tf_sum = add_textbox(slide, 0.88, 5.78, 11.58, 0.96, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_sum, "月額保守の目安（必要なメニューだけを選択可能）", size_pt=15, weight="semibold", color=C_KEY, line_spacing=1.18, space_after_pt=6, first=True)
    add_mixed_para(
        tf_sum,
        [
            ("保証のみ： ", 14, False, C_TEXT, "regular"),
            ("月 5,000円〜　　", 15, True, C_KEY, "bold"),
            ("主力フル保守： ", 14, True, C_TEXT, "semibold"),
            ("月 15,000円　　", 15.5, True, C_ACCENT, "bold"),
            ("ハイエンドフル保守： ", 14, False, C_TEXT, "regular"),
            ("月 20,000円", 15, True, C_KEY, "bold"),
        ],
        line_spacing=1.2,
        space_after_pt=0,
    )


def build_slide_18_spot_training(prs: Presentation) -> None:
    """P18：スポット導入支援研修（ダミー枠を 17_training_online.png へ本実装・価格1点赤強調）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "17 / スポット導入支援研修（任意）",
        "規程整備や現場定着を後押しする単発の個別研修もご用意しています。",
        18,
    )

    # 上部左：価格ヒーローカード
    style_rect(slide, 0.60, 1.48, 7.65, 1.66, fill=C_SURFACE, border=C_KEY, border_pt=1.5, corner_radius=0.025)
    add_badge(slide, 0.86, 1.68, 2.20, 0.40, "任意スポット支援", fill=C_KEY, text_color=C_BASE, border=None, size_pt=14)
    _, tf_hero = add_textbox(slide, 0.86, 2.16, 7.15, 0.88, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_mixed_para(
        tf_hero,
        [
            ("スポット導入支援研修　", 19.5, True, C_TEXT),
            ("2時間 60,000円", 21, True, C_ACCENT),
        ],
        line_spacing=1.18,
        space_after_pt=4,
        first=True,
    )
    add_para(tf_hero, "オンライン個別指導・必要なタイミングでの単発利用可", size_pt=14, bold=True, color=C_MUTED, line_spacing=1.15, space_after_pt=0)

    # 上部右：オンライン個別研修イラスト（本実装）
    style_rect(slide, 8.52, 1.48, 4.21, 1.66, fill=C_SURFACE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
    add_picture_fitted(slide, "17_training_online.png", 8.56, 1.52, 4.13, 1.58)

    # 中段：支援内容3カード
    items = [
        (
            "支援 01",
            "運用規程の個別カスタマイズ",
            "JDLA推奨規程をベースに、貴社の業種・委託契約・監査要件に合わせた個別整備を支援します。",
            C_KEY,
        ),
        (
            "支援 02",
            "現場ワークフローへの定着設計",
            "担当者間の役割分担、USB受け渡し手順、目視チェックの運用ルールなど、現場で無理なく回る手順を整理します。",
            C_KEY_MID,
        ),
        (
            "支援 03",
            "追加の操作・生成AI活用指導",
            "新任担当者向けの追加操作レクチャーや、安全化済みデータをクラウドAIで分析する実践的な活用法を指導します。",
            C_KEY_DEEP,
        ),
    ]
    cw = 3.85
    cgap = 0.29
    for i, (tag, head, desc, col) in enumerate(items):
        x = 0.60 + i * (cw + cgap)
        style_rect(slide, x, 3.30, cw, 2.40, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
        style_rect(slide, x, 3.30, cw, 0.07, fill=col, border=None, rounded=False)
        add_badge(slide, x + 0.22, 3.52, 1.30, 0.40, tag, fill=C_SURFACE, text_color=col, border=C_BORDER, size_pt=14)
        _, tf_i = add_textbox(slide, x + 0.22, 4.02, cw - 0.44, 1.58, margin_h=0.0, margin_v=0.0)
        add_para(tf_i, head, size_pt=15.5, bold=True, color=C_TEXT, line_spacing=1.2, space_after_pt=6, first=True)
        add_para(tf_i, desc, size_pt=14, bold=False, color=C_MUTED, line_spacing=1.30, space_after_pt=0)

    # 下部補足バー
    style_rect(slide, 0.60, 5.84, 12.13, 0.98, fill=C_SURFACE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
    _, tf_n = add_textbox(slide, 0.84, 5.90, 11.65, 0.86, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(
        tf_n,
        "※AI運用規程は一般社団法人日本ディープラーニング協会（JDLA）「AI利用規程（例）【解説付き】」を推奨。\n"
        "※標準の運用規程整備ガイドと初回操作研修は初期導入費に含まれており、原則は自走運用を推奨しています。",
        size_pt=14,
        bold=False,
        color=C_MUTED,
        line_spacing=1.28,
        space_after_pt=0,
        first=True,
    )


def build_slide_19_trial_flow(prs: Presentation) -> None:
    """P19：無料事前確認の進め方."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "18 / 導入前の無料事前確認 ① 進め方",
        "ご契約前に「架空サンプル10ファイル」で安全化の仕上がりを無料確認できます。",
        19,
    )

    trial_steps = [
        ("STEP 1", "架空の業務サンプル（10ファイル）をご送付", "普段扱う日報・相談記録・面談メモ等の形式に近い架空データをお送りいただきます。", C_KEY_MID),
        ("STEP 2", "弊社環境で安全化処理を実施・結果をご返却", "実際に AI CleanGate の標準プロセスで個人情報・固有名称を無害化（マスク処理）したテキストをお戻しします。", C_KEY),
        ("STEP 3", "オンライン無料相談（1時間）でご説明", "変換結果の読みやすさや外部AIでの活用イメージ、最適なプランを一緒に確認します。", C_KEY_DEEP),
    ]
    for i, (st, head, desc, col) in enumerate(trial_steps):
        y = 1.48 + i * 1.82
        style_rect(slide, 0.60, y, 6.85, 1.66, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
        style_rect(slide, 0.60, y, 0.10, 1.66, fill=col, border=None, rounded=False)
        add_badge(slide, 0.88, y + 0.16, 1.30, 0.40, st, fill=col, text_color=C_BASE, border=None, size_pt=14)
        _, tf_h = add_textbox(slide, 2.32, y + 0.14, 4.98, 0.44, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
        add_para(tf_h, head, size_pt=15, bold=True, color=C_TEXT, line_spacing=1.15, space_after_pt=0, first=True)
        _, tf_d = add_textbox(slide, 0.88, y + 0.66, 6.40, 0.90, margin_h=0.0, margin_v=0.0)
        add_para(tf_d, desc, size_pt=14, bold=False, color=C_MUTED, line_spacing=1.34, space_after_pt=0, first=True)

    style_rect(slide, 7.72, 1.48, 5.01, 5.30, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
    add_picture_fitted(slide, "07_trial_support.png", 7.88, 1.62, 4.69, 5.02)


def build_slide_20_trial_points(prs: Presentation) -> None:
    """P20：確認ポイントと安全上のお約束（ダミー枠を 18_trial_dummy.png へ本実装・赤1点×警告）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "19 / 導入前の無料事前確認 ② 確認ポイントと安全上のお約束",
        "導入前に確認できる3つのポイントと、サンプル送付時のお約束です。",
        20,
    )

    points = [
        ("確認 01", "文章の自然さと分析価値", "安全化後の文章が、外部の生成AIで傾向分析や要約に十分機能するかを実物で確認できます。", C_KEY),
        ("確認 02", "自社特有の語句への対応力", "業界用語や地域・業務特有の言い回しがどのように処理・保護されるかを把握できます。", C_KEY_MID),
        ("確認 03", "現場での確認負荷イメージ", "担当者が最終目視確認を行う際の分かりやすさや所要感をご自身の目で確認できます。", C_KEY_DEEP),
    ]
    cw = 3.85
    cgap = 0.29
    for i, (tag, head, desc, col) in enumerate(points):
        x = 0.60 + i * (cw + cgap)
        style_rect(slide, x, 1.50, cw, 2.86, fill=C_SURFACE if i == 0 else C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
        style_rect(slide, x, 1.50, cw, 0.07, fill=col, border=None, rounded=False)
        add_badge(slide, x + 0.22, 1.74, 1.30, 0.40, tag, fill=col, text_color=C_BASE, border=None, size_pt=14)
        _, tf = add_textbox(slide, x + 0.22, 2.28, cw - 0.44, 1.94, margin_h=0.0, margin_v=0.0)
        add_para(tf, head, size_pt=16, bold=True, color=col, line_spacing=1.22, space_after_pt=10, first=True)
        add_para(tf, desc, size_pt=14, bold=False, color=C_TEXT, line_spacing=1.36, space_after_pt=0)

    # 下段左：実データ送付不可の大切なお約束（赤アクセント1箇所＋CUD記号 ×）
    style_rect(slide, 0.60, 4.60, 8.15, 2.18, fill=C_ACCENT_SOFT, border=C_ACCENT_BORDER, border_pt=1.4, corner_radius=0.025)
    style_rect(slide, 0.60, 4.60, 0.12, 2.18, fill=C_ACCENT, border=None, rounded=False)
    _, tf_am = add_textbox(slide, 0.94, 4.74, 7.62, 1.90, margin_h=0.0, margin_v=0.0, anchor=MSO_ANCHOR.MIDDLE)
    add_para(tf_am, "× 安全上の大切なお約束（実データ送付不可）", size_pt=16.5, bold=True, color=C_ACCENT, line_spacing=1.2, space_after_pt=8, first=True)
    add_para(
        tf_am,
        "実在の個人情報・機密情報を含む実データの送付はお受けしておりません。\n"
        "無料事前確認では、必ず架空の氏名・社名・住所・数値に置き換えたサンプルデータ（10ファイル）をご送付ください。",
        size_pt=14,
        bold=False,
        color=C_TEXT,
        line_spacing=1.36,
        space_after_pt=0,
    )

    # 下段右：実データNG × → 架空サンプル ○ イラスト（本実装）
    style_rect(slide, 9.00, 4.60, 3.73, 2.18, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
    add_picture_fitted(slide, "18_trial_dummy.png", 9.08, 4.66, 3.57, 2.06)


def _build_faq_page(prs: Presentation, *, tracker: str, title: str, page_num: int, faqs: list[tuple[str, str]], accent: RGBColor) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(slide, tracker, title, page_num)

    for i, (q_text, a_text) in enumerate(faqs):
        y = 1.48 + i * 1.82
        style_rect(slide, 0.60, y, 12.13, 1.66, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
        style_rect(slide, 0.60, y, 0.10, 1.66, fill=accent, border=None, rounded=False)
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
        accent=C_KEY,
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
                "日常操作は個人PINログイン後の専用1画面で完結する設計です。画面からの語句追加に加え、USB更新辞書のワンクリック安全取込にも対応しています。",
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
        accent=C_KEY_MID,
    )


def build_slide_23_closing(prs: Presentation) -> None:
    """P23：導入の流れ・ご相談窓口（濃緑パネル＋反転ロゴ＋白地CTAバッジ1点赤強調）."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_chrome(
        slide,
        "22 / 導入の流れ・ご相談窓口",
        "無料事前確認またはオンライン個別相談から、貴社に合う導入の形を整理します。",
        23,
    )

    # 上段：4ステップ導入フロー
    flow = [
        ("STEP 1", "無料事前確認", "架空10ファイルで安全化の仕上がりを無料体験", C_KEY),
        ("STEP 2", "オンライン相談", "1時間の無料相談で対象業務と最適プランを整理", C_KEY),
        ("STEP 3", "端末手配・構築", "専用端末の調達、環境設定、固有辞書の初期設計", C_KEY_MID),
        ("STEP 4", "納品・運用開始", "規程整備ガイドと初回操作研修を経て現場定着", C_KEY_DEEP),
    ]
    fw = 2.84
    fgap = 0.256
    for i, (st, head, desc, col) in enumerate(flow):
        x = 0.60 + i * (fw + fgap)
        style_rect(slide, x, 1.48, fw, 2.36, fill=C_BASE, border=C_BORDER, border_pt=1.0, corner_radius=0.025)
        add_badge(slide, x + 0.18, 1.68, 1.28, 0.40, st, fill=col, text_color=C_BASE, border=None, size_pt=14)
        _, tf = add_textbox(slide, x + 0.18, 2.20, fw - 0.36, 1.54, margin_h=0.0, margin_v=0.0)
        add_para(tf, head, size_pt=15.5, bold=True, color=C_TEXT, line_spacing=1.18, space_after_pt=8, first=True)
        add_para(tf, desc, size_pt=14, bold=False, color=C_MUTED, line_spacing=1.32, space_after_pt=0)
        if i < 3:
            add_arrow_right(slide, x + fw + 0.04, 2.52, 0.17, 0.24, color=C_BORDER_STRONG)

    # 下段：正統派深緑お問い合わせパネル
    style_rect(slide, 0.60, 4.06, 12.13, 2.72, fill=C_KEY, border=None, corner_radius=0.025)
    style_rect(slide, 0.60, 4.06, 0.14, 2.72, fill=C_KEY_DEEP, border=None, rounded=False)

    # 左上：白地CTAバッジ（濃緑面に直接赤を置かず、白地上に赤文字でコントラスト確保）
    add_badge(
        slide,
        1.00,
        4.26,
        3.95,
        0.44,
        "▶ 無料事前確認・無料相談 受付中",
        fill=C_BASE,
        text_color=C_ACCENT,
        border=None,
        size_pt=14,
    )

    _, tf_left = add_textbox(slide, 1.00, 4.82, 6.75, 1.80, margin_h=0.0, margin_v=0.0)
    add_para(tf_left, "まずは「現状の整理」からお気軽にご相談ください", size_pt=18, bold=True, color=C_BASE, line_spacing=1.22, space_after_pt=10, first=True)
    add_para(
        tf_left,
        "「どの業務データから試すべきか」「自社規程とどう整合させるか」といった検討段階のご相談も歓迎しています。導入後の定着支援や体験型研修・伴走支援まで一貫してサポートします。",
        size_pt=14,
        bold=False,
        color=C_KEY_PALE,
        line_spacing=1.38,
        space_after_pt=0,
    )

    # 右側窓口ボックス（濃緑ダーク＋反転ロゴ）
    style_rect(slide, 7.98, 4.24, 4.48, 2.36, fill=C_KEY_DEEP, border=C_KEY_LINE, border_pt=1.0, corner_radius=0.03)
    add_brand_logo(slide, 8.20, 4.38, 2.35, 0.50, reverse=True, align_h="left", align_v="middle")
    _, tf_right = add_textbox(slide, 8.20, 4.94, 4.04, 1.56, margin_h=0.0, margin_v=0.0)
    add_para(tf_right, "合同会社朝吉システムズ", size_pt=16.5, bold=True, color=C_BASE, line_spacing=1.18, space_after_pt=8, first=True)
    add_para(
        tf_right,
        "・対応エリア：大阪近隣〜日本全国\n・相談形式：オンライン（1時間無料）\n・事前確認：架空10ファイル無料",
        size_pt=14,
        bold=False,
        color=C_KEY_PALE,
        line_spacing=1.34,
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
