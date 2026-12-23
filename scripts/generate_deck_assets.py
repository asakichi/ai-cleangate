#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI CleanGate 営業提案資料用 高精細フラット＆アイソメトリック風イラスト生成スクリプト

4x スーパーサンプリング（SSAA）＋ ソフトシャドウ ＋ グラデーション ＋ クリーン幾何アイコンにより、
朝吉デザインシステム（#0F172A / #1D4ED8 / #0F766E / #B45309 / #38BDF8）に完全統一された
テキストなし・300DPI相当の PNG イラスト資産を docs/assets/ へ生成する。
"""

from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = PROJECT_ROOT / "docs" / "assets"

# カラーパレット（朝吉デザインシステム完全準拠）
DARK_BG = (15, 23, 42, 255)
DARK_CARD = (30, 41, 59, 255)
DARK_LINE = (51, 65, 85, 255)
WHITE = (255, 255, 255, 255)
BG_SOFT = (248, 250, 252, 255)
SLATE_900 = (24, 24, 27, 255)
SLATE_600 = (82, 82, 91, 255)
SLATE_400 = (148, 163, 184, 255)
SLATE_200 = (226, 232, 240, 255)
SLATE_100 = (241, 245, 249, 255)

BRAND = (29, 78, 216, 255)
BRAND_DARK = (30, 58, 138, 255)
BRAND_MID = (59, 130, 246, 255)
BRAND_LIGHT = (239, 246, 255, 255)
BRAND_SOFT = (191, 219, 254, 255)
SKY = (56, 189, 248, 255)

TEAL = (15, 118, 110, 255)
TEAL_MID = (20, 184, 166, 255)
TEAL_LIGHT = (240, 253, 250, 255)
TEAL_SOFT = (153, 246, 228, 255)

AMBER = (180, 83, 9, 255)
AMBER_MID = (245, 158, 11, 255)
AMBER_LIGHT = (255, 251, 235, 255)
AMBER_SOFT = (253, 230, 138, 255)

RED_SOFT = (220, 38, 38, 255)
SKIN = (248, 213, 190, 255)
HAIR = (30, 41, 59, 255)

SS = 2  # 2x スーパーサンプリング（出力サイズ自体が高解像度 1200px+ のため 2400px で描画し超滑らか）


def S(v: float) -> int:
    return int(round(v * SS))


def new_canvas(w: int, h: int, bg: tuple[int, int, int, int]) -> Image.Image:
    return Image.new("RGBA", (w * SS, h * SS), bg)


def finish_canvas(img: Image.Image, w: int, h: int, path: Path) -> None:
    out = img.resize((w, h), Image.Resampling.LANCZOS).convert("RGB")
    path.parent.mkdir(parents=True, exist_ok=True)
    out.save(path, format="PNG", optimize=True)


def add_soft_glow(img: Image.Image, cx: float, cy: float, rx: float, ry: float, color: tuple[int, int, int], alpha: int = 70, blur: float = 45) -> None:
    layer = Image.new("RGBA", img.size, (*color, 0))
    d = ImageDraw.Draw(layer)
    d.ellipse([S(cx - rx), S(cy - ry), S(cx + rx), S(cy + ry)], fill=(*color, alpha))
    layer = layer.filter(ImageFilter.GaussianBlur(S(blur)))
    img.alpha_composite(layer)


def add_drop_shadow_rrect(
    img: Image.Image,
    x: float,
    y: float,
    w: float,
    h: float,
    r: float = 18,
    dx: float = 0,
    dy: float = 10,
    blur: float = 16,
    alpha: int = 26,
    shadow_rgb: tuple[int, int, int] = (15, 23, 42),
) -> None:
    layer = Image.new("RGBA", img.size, (*shadow_rgb, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle([S(x + dx), S(y + dy), S(x + w + dx), S(y + h + dy)], radius=S(r), fill=(*shadow_rgb, alpha))
    layer = layer.filter(ImageFilter.GaussianBlur(S(blur)))
    img.alpha_composite(layer)


def draw_card(
    img: Image.Image,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    r: float = 18,
    fill=WHITE,
    outline=SLATE_200,
    width: float = 2,
    shadow: bool = True,
    shadow_alpha: int = 24,
) -> None:
    if shadow:
        add_drop_shadow_rrect(img, x, y, w, h, r=r, dy=8, blur=14, alpha=shadow_alpha)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(x), S(y), S(x + w), S(y + h)], radius=S(r), fill=fill, outline=outline, width=S(width) if outline else 0)


def draw_shield(draw: ImageDraw.ImageDraw, cx: float, cy: float, w: float, h: float, fill, outline=None, width: float = 3) -> None:
    hw = w / 2.0
    top = cy - h * 0.50
    mid = cy - h * 0.05
    bot = cy + h * 0.50
    pts = [
        (S(cx), S(top)),
        (S(cx + hw), S(top + h * 0.16)),
        (S(cx + hw * 0.94), S(mid)),
        (S(cx + hw * 0.62), S(cy + h * 0.28)),
        (S(cx), S(bot)),
        (S(cx - hw * 0.62), S(cy + h * 0.28)),
        (S(cx - hw * 0.94), S(mid)),
        (S(cx - hw), S(top + h * 0.16)),
    ]
    draw.polygon(pts, fill=fill)
    if outline:
        draw.line(pts + [pts[0]], fill=outline, width=S(width), joint="curve")


def draw_check(draw: ImageDraw.ImageDraw, cx: float, cy: float, size: float, color=WHITE, width: float = 6) -> None:
    pts = [
        (S(cx - size * 0.42), S(cy + size * 0.02)),
        (S(cx - size * 0.10), S(cy + size * 0.34)),
        (S(cx + size * 0.46), S(cy - size * 0.32)),
    ]
    draw.line(pts, fill=color, width=S(width), joint="curve")


def draw_padlock(draw: ImageDraw.ImageDraw, cx: float, cy: float, size: float, body_color=AMBER, shackle_color=AMBER) -> None:
    bw = size * 0.88
    bh = size * 0.68
    sw = size * 0.52
    sh = size * 0.48
    # シャックル
    draw.arc(
        [S(cx - sw / 2), S(cy - bh / 2 - sh * 0.72), S(cx + sw / 2), S(cy - bh / 2 + sh * 0.45)],
        start=180,
        end=360,
        fill=shackle_color,
        width=S(max(3, size * 0.12)),
    )
    draw.line(
        [(S(cx - sw / 2), S(cy - bh / 2 - sh * 0.14)), (S(cx - sw / 2), S(cy - bh / 2 + 4))],
        fill=shackle_color,
        width=S(max(3, size * 0.12)),
    )
    draw.line(
        [(S(cx + sw / 2), S(cy - bh / 2 - sh * 0.14)), (S(cx + sw / 2), S(cy - bh / 2 + 4))],
        fill=shackle_color,
        width=S(max(3, size * 0.12)),
    )
    # ボディ
    draw.rounded_rectangle(
        [S(cx - bw / 2), S(cy - bh / 2 + 2), S(cx + bw / 2), S(cy + bh / 2 + 2)],
        radius=S(size * 0.14),
        fill=body_color,
    )
    # 鍵穴
    kr = size * 0.10
    draw.ellipse([S(cx - kr), S(cy - kr + 2), S(cx + kr), S(cy + kr + 2)], fill=WHITE)
    draw.rectangle([S(cx - kr * 0.45), S(cy + 2), S(cx + kr * 0.45), S(cy + bh * 0.28 + 2)], fill=WHITE)


def draw_cloud(draw: ImageDraw.ImageDraw, cx: float, cy: float, w: float, h: float, fill=BRAND_LIGHT, outline=BRAND, width: float = 4) -> None:
    # クリーンな丸みクラウド
    circles = [
        (cx - w * 0.26, cy + h * 0.08, h * 0.34),
        (cx - w * 0.06, cy - h * 0.14, h * 0.44),
        (cx + w * 0.20, cy - h * 0.02, h * 0.38),
        (cx + w * 0.32, cy + h * 0.12, h * 0.28),
    ]
    if outline:
        ow = width
        for x, y, r in circles:
            draw.ellipse([S(x - r - ow), S(y - r - ow), S(x + r + ow), S(y + r + ow)], fill=outline)
        draw.rounded_rectangle(
            [S(cx - w * 0.42 - ow), S(cy + h * 0.04), S(cx + w * 0.44 + ow), S(cy + h * 0.42 + ow)],
            radius=S(h * 0.22),
            fill=outline,
        )
    for x, y, r in circles:
        draw.ellipse([S(x - r), S(y - r), S(x + r), S(y + r)], fill=fill)
    draw.rounded_rectangle(
        [S(cx - w * 0.42), S(cy + h * 0.04), S(cx + w * 0.44), S(cy + h * 0.42)],
        radius=S(h * 0.20),
        fill=fill,
    )


def draw_sparkle(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, color=SKY) -> None:
    ir = r * 0.26
    pts = [
        (S(cx), S(cy - r)),
        (S(cx + ir), S(cy - ir)),
        (S(cx + r), S(cy)),
        (S(cx + ir), S(cy + ir)),
        (S(cx), S(cy + r)),
        (S(cx - ir), S(cy + ir)),
        (S(cx - r), S(cy)),
        (S(cx - ir), S(cy - ir)),
    ]
    draw.polygon(pts, fill=color)


def draw_doc_icon(img: Image.Image, x: float, y: float, w: float, h: float, *, accent=BRAND, line_colors=None, badge: str | None = None) -> None:
    draw_card(img, x, y, w, h, r=12, fill=WHITE, outline=SLATE_200, width=2, shadow=True, shadow_alpha=20)
    d = ImageDraw.Draw(img)
    # 上部アクセントバー
    d.rounded_rectangle([S(x + 12), S(y + 14), S(x + w * 0.52), S(y + 24)], radius=S(5), fill=accent)
    # テキスト行表現
    cols = line_colors or [SLATE_200, SLATE_200, SLATE_200, SLATE_200]
    for i, c in enumerate(cols):
        ly = y + 38 + i * 18
        if ly + 10 > y + h - 12:
            break
        lw = w - 28 if i % 2 == 0 else (w - 44)
        d.rounded_rectangle([S(x + 12), S(ly), S(x + 12 + lw), S(ly + 8)], radius=S(4), fill=c)
    if badge == "lock":
        br = 18
        bx, by = x + w - 8, y + h - 8
        d.ellipse([S(bx - br), S(by - br), S(bx + br), S(by + br)], fill=AMBER_LIGHT, outline=AMBER, width=S(2.5))
        draw_padlock(d, bx, by + 1, 18, body_color=AMBER, shackle_color=AMBER)
    elif badge == "check":
        br = 18
        bx, by = x + w - 8, y + h - 8
        d.ellipse([S(bx - br), S(by - br), S(bx + br), S(by + br)], fill=TEAL, outline=WHITE, width=S(2.5))
        draw_check(d, bx, by, 18, color=WHITE, width=3.5)


def draw_laptop(img: Image.Image, cx: float, cy: float, w: float, *, frame_color=DARK_BG, screen_color=WHITE, accent=BRAND) -> tuple[float, float, float, float]:
    """クリーンなノートPCを描画し、画面領域 (sx, sy, sw, sh) を返す."""
    sw = w * 0.84
    sh = sw * 0.62
    sx = cx - sw / 2
    sy = cy - sh * 0.62
    add_drop_shadow_rrect(img, sx - 8, sy - 8, sw + 16, sh + 26, r=14, dy=12, blur=16, alpha=30)
    d = ImageDraw.Draw(img)
    # ベゼル
    d.rounded_rectangle([S(sx - 8), S(sy - 8), S(sx + sw + 8), S(sy + sh + 8)], radius=S(12), fill=frame_color)
    # 画面
    d.rounded_rectangle([S(sx), S(sy), S(sx + sw), S(sy + sh)], radius=S(6), fill=screen_color)
    # カメラ点
    d.ellipse([S(cx - 2.5), S(sy - 5.5), S(cx + 2.5), S(sy - 0.5)], fill=SLATE_400)
    # ベース（キーボード部）
    by = sy + sh + 8
    d.polygon(
        [
            (S(cx - w * 0.48), S(by)),
            (S(cx + w * 0.48), S(by)),
            (S(cx + w * 0.53), S(by + 16)),
            (S(cx - w * 0.53), S(by + 16)),
        ],
        fill=SLATE_200,
    )
    d.rounded_rectangle([S(cx - w * 0.53), S(by + 12), S(cx + w * 0.53), S(by + 20)], radius=S(4), fill=SLATE_400)
    d.rounded_rectangle([S(cx - w * 0.12), S(by + 2), S(cx + w * 0.12), S(by + 8)], radius=S(3), fill=accent)
    return sx, sy, sw, sh


def draw_person_bust(draw: ImageDraw.ImageDraw, cx: float, cy: float, scale: float = 1.0, shirt=BRAND, tie=WHITE, hair_style: str = "short") -> None:
    """モダンフラットなビジネスパーソン（上半身）を描画."""
    r = 34 * scale
    # 体（肩）
    draw.pieslice(
        [S(cx - 66 * scale), S(cy + 18 * scale), S(cx + 66 * scale), S(cy + 146 * scale)],
        start=180,
        end=360,
        fill=shirt,
    )
    draw.rectangle([S(cx - 66 * scale), S(cy + 80 * scale), S(cx + 66 * scale), S(cy + 115 * scale)], fill=shirt)
    # 襟・Vネック
    draw.polygon(
        [
            (S(cx - 18 * scale), S(cy + 20 * scale)),
            (S(cx + 18 * scale), S(cy + 20 * scale)),
            (S(cx), S(cy + 58 * scale)),
        ],
        fill=WHITE,
    )
    if tie:
        draw.polygon(
            [
                (S(cx - 5 * scale), S(cy + 30 * scale)),
                (S(cx + 5 * scale), S(cy + 30 * scale)),
                (S(cx + 7 * scale), S(cy + 66 * scale)),
                (S(cx), S(cy + 74 * scale)),
                (S(cx - 7 * scale), S(cy + 66 * scale)),
            ],
            fill=tie,
        )
    # 首
    draw.rounded_rectangle([S(cx - 12 * scale), S(cy + 4 * scale), S(cx + 12 * scale), S(cy + 30 * scale)], radius=S(6 * scale), fill=SKIN)
    # 髪（後ろ）
    if hair_style == "bob":
        draw.rounded_rectangle([S(cx - r * 1.15), S(cy - r * 1.15), S(cx + r * 1.15), S(cy + r * 0.65)], radius=S(r * 0.6), fill=HAIR)
    # 顔
    draw.ellipse([S(cx - r), S(cy - r * 1.15), S(cx + r), S(cy + r * 0.85)], fill=SKIN)
    # 髪（前）
    draw.pieslice([S(cx - r * 1.08), S(cy - r * 1.25), S(cx + r * 1.08), S(cy + r * 0.10)], start=175, end=365, fill=HAIR)
    # 目・やさしい口元
    er = 3.2 * scale
    draw.ellipse([S(cx - 12 * scale - er), S(cy - 8 * scale - er), S(cx - 12 * scale + er), S(cy - 8 * scale + er)], fill=HAIR)
    draw.ellipse([S(cx + 12 * scale - er), S(cy - 8 * scale - er), S(cx + 12 * scale + er), S(cy - 8 * scale + er)], fill=HAIR)
    draw.arc(
        [S(cx - 10 * scale), S(cy + 1 * scale), S(cx + 10 * scale), S(cy + 16 * scale)],
        start=15,
        end=165,
        fill=(140, 82, 70, 255),
        width=S(max(2, 2.5 * scale)),
    )


def draw_wifi_off(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float) -> None:
    """明確な通信遮断（Wi-Fi OFF）バッジを描画."""
    draw.ellipse([S(cx - r), S(cy - r), S(cx + r), S(cy + r)], fill=(254, 242, 242, 255), outline=RED_SOFT, width=S(3.5))
    # Wi-Fi 円弧
    for k, rad in enumerate([r * 0.62, r * 0.42, r * 0.24]):
        draw.arc(
            [S(cx - rad), S(cy - rad + r * 0.14), S(cx + rad), S(cy + rad + r * 0.14)],
            start=220,
            end=320,
            fill=SLATE_600,
            width=S(3.5),
        )
    draw.ellipse([S(cx - 4), S(cy + r * 0.24 - 4), S(cx + 4), S(cy + r * 0.24 + 4)], fill=SLATE_600)
    # 赤斜線
    off = r * 0.65
    draw.line([(S(cx - off), S(cy - off)), (S(cx + off), S(cy + off))], fill=RED_SOFT, width=S(5))


def draw_usb_stick(img: Image.Image, cx: float, cy: float, scale: float = 1.0) -> None:
    d = ImageDraw.Draw(img)
    w, h = 58 * scale, 26 * scale
    # コネクタ金属部
    d.rounded_rectangle([S(cx + w * 0.35), S(cy - h * 0.34), S(cx + w * 0.72), S(cy + h * 0.34)], radius=S(3), fill=SLATE_400)
    d.rectangle([S(cx + w * 0.52), S(cy - h * 0.20), S(cx + w * 0.62), S(cy - h * 0.06)], fill=DARK_BG)
    d.rectangle([S(cx + w * 0.52), S(cy + h * 0.06), S(cx + w * 0.62), S(cy + h * 0.20)], fill=DARK_BG)
    # 本体
    d.rounded_rectangle([S(cx - w * 0.55), S(cy - h * 0.5), S(cx + w * 0.40), S(cy + h * 0.5)], radius=S(6 * scale), fill=BRAND_DARK)
    # 小型鍵マーク
    draw_padlock(d, cx - w * 0.08, cy, 16 * scale, body_color=SKY, shackle_color=SKY)


def draw_arrow_flat(draw: ImageDraw.ImageDraw, x1: float, y1: float, x2: float, y2: float, color=BRAND, shaft_w: float = 6, head: float = 16) -> None:
    angle = math.atan2(y2 - y1, x2 - x1)
    sx = x2 - math.cos(angle) * (head * 0.75)
    sy = y2 - math.sin(angle) * (head * 0.75)
    draw.line([(S(x1), S(y1)), (S(sx), S(sy))], fill=color, width=S(shaft_w))
    p1 = (S(x2), S(y2))
    p2 = (S(x2 - head * math.cos(angle - 0.52)), S(y2 - head * math.sin(angle - 0.52)))
    p3 = (S(x2 - head * math.cos(angle + 0.52)), S(y2 - head * math.sin(angle + 0.52)))
    draw.polygon([p1, p2, p3], fill=color)


# ==============================================================================
# 1. 表紙ビジュアル（ダークネイビー溶け込み・1000x1000）
# ==============================================================================
def gen_01_cover() -> None:
    W, H = 1000, 1000
    img = new_canvas(W, H, DARK_BG)

    # 背景の洗練されたグロー＆同心円軌道
    add_soft_glow(img, 500, 480, 340, 340, (29, 78, 216), alpha=95, blur=70)
    add_soft_glow(img, 620, 360, 220, 220, (15, 118, 110), alpha=75, blur=65)
    d = ImageDraw.Draw(img)
    for r, col in [(360, (30, 58, 138, 120)), (285, (37, 99, 235, 110)), (210, (56, 189, 248, 100))]:
        d.ellipse([S(500 - r), S(480 - r), S(500 + r), S(480 + r)], outline=col, width=S(2))

    # 左側：鍵付き機密データカード（流入）
    draw_card(img, 85, 360, 185, 220, r=18, fill=DARK_CARD, outline=(71, 85, 105, 255), width=2.5, shadow=True, shadow_alpha=90)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(112), S(395), S(205), S(410)], radius=S(5), fill=AMBER_MID)
    for i in range(4):
        lw = 128 if i % 2 == 0 else 96
        d.rounded_rectangle([S(112), S(432 + i * 24), S(112 + lw), S(443 + i * 24)], radius=S(4), fill=(100, 116, 139, 255))
    d.ellipse([S(220), S(525), S(284), S(589)], fill=(69, 26, 3, 255), outline=AMBER_MID, width=S(3))
    draw_padlock(d, 252, 558, 28, body_color=AMBER_MID, shackle_color=AMBER_MID)

    # 流入矢印
    draw_arrow_flat(d, 286, 470, 355, 470, color=BRAND_MID, shaft_w=7, head=20)

    # 中央：CleanGate 多層シールド＋独立端末
    draw_shield(d, 500, 480, 290, 345, fill=(22, 37, 74, 255), outline=SKY, width=5)
    draw_shield(d, 500, 480, 244, 290, fill=(15, 23, 42, 255), outline=TEAL_MID, width=2.5)
    sx, sy, sw, sh = draw_laptop(img, 500, 498, 175, frame_color=(51, 65, 85, 255), screen_color=DARK_BG, accent=SKY)
    d = ImageDraw.Draw(img)
    # 画面内のクリーンチェックUI
    d.rounded_rectangle([S(sx + 14), S(sy + 14), S(sx + sw - 14), S(sy + 30)], radius=S(4), fill=BRAND)
    d.rounded_rectangle([S(sx + 14), S(sy + 40), S(sx + sw * 0.58), S(sy + 50)], radius=S(3), fill=TEAL_MID)
    d.rounded_rectangle([S(sx + 14), S(sy + 58), S(sx + sw * 0.72), S(sy + 68)], radius=S(3), fill=SLATE_400)
    d.ellipse([S(sx + sw - 36), S(sy + sh - 36), S(sx + sw - 10), S(sy + sh - 10)], fill=TEAL_MID)
    draw_check(d, sx + sw - 23, sy + sh - 23, 14, color=WHITE, width=3)

    # 上部のオフライン隔離バッジ
    draw_wifi_off(d, 500, 356, 32)

    # 流出矢印
    draw_arrow_flat(d, 646, 470, 718, 470, color=TEAL_MID, shaft_w=7, head=20)

    # 右側：クリーン化された安全データ ➔ クラウドAI
    draw_cloud(d, 825, 415, 195, 130, fill=(22, 48, 72, 255), outline=SKY, width=4)
    draw_sparkle(d, 800, 408, 22, color=SKY)
    draw_sparkle(d, 855, 385, 14, color=TEAL_SOFT)
    draw_sparkle(d, 868, 430, 12, color=BRAND_SOFT)

    # 右下：承認済みクリーンカード
    draw_card(img, 742, 515, 175, 118, r=16, fill=DARK_CARD, outline=TEAL_MID, width=2.5, shadow=True, shadow_alpha=90)
    d = ImageDraw.Draw(img)
    for i in range(3):
        d.rounded_rectangle([S(766), S(542 + i * 22), S(766 + (115 if i != 1 else 86)), S(551 + i * 22)], radius=S(4), fill=TEAL_SOFT)
    d.ellipse([S(872), S(590), S(926), S(644)], fill=TEAL_MID, outline=DARK_BG, width=S(3))
    draw_check(d, 899, 617, 26, color=WHITE, width=4.5)

    # 周囲の装飾ノード
    for nx, ny, nr, nc in [(210, 230, 8, SKY), (780, 225, 10, TEAL_MID), (185, 740, 7, BRAND_MID), (810, 755, 9, SKY), (500, 805, 8, TEAL_SOFT)]:
        d.ellipse([S(nx - nr), S(ny - nr), S(nx + nr), S(ny + nr)], fill=nc)

    finish_canvas(img, W, H, ASSETS_DIR / "01_cover_cleangate.png")


# ==============================================================================
# 2. 背景・ジレンマイラスト（白背景・1200x900）
# ==============================================================================
def gen_02_dilemma() -> None:
    W, H = 1200, 900
    img = new_canvas(W, H, WHITE)
    add_soft_glow(img, 280, 480, 250, 240, (219, 234, 254), alpha=150, blur=45)
    add_soft_glow(img, 930, 320, 220, 200, (204, 251, 241), alpha=140, blur=45)
    add_soft_glow(img, 600, 460, 170, 220, (254, 243, 199), alpha=150, blur=45)

    # 左側：積み上がる貴重な一次情報（文書カード3枚重ね）
    draw_doc_icon(img, 90, 220, 190, 230, accent=BRAND, line_colors=[BRAND_SOFT, SLATE_200, AMBER_SOFT, SLATE_200])
    draw_doc_icon(img, 145, 290, 195, 235, accent=TEAL, line_colors=[TEAL_SOFT, SLATE_200, AMBER_SOFT, SLATE_200])
    draw_doc_icon(img, 200, 360, 200, 240, accent=BRAND_DARK, line_colors=[BRAND_SOFT, AMBER_SOFT, SLATE_200, SLATE_200], badge="lock")

    # 左下：悩む担当者（フラット人物）
    d = ImageDraw.Draw(img)
    draw_card(img, 95, 625, 315, 205, r=24, fill=BRAND_LIGHT, outline=BRAND_SOFT, width=2, shadow=True, shadow_alpha=18)
    d = ImageDraw.Draw(img)
    draw_person_bust(d, 252, 700, scale=0.95, shirt=BRAND_DARK, tie=SKY, hair_style="short")
    # 思考の吹き出しドット
    for bx, by, br in [(432, 695, 8), (458, 672, 12), (488, 646, 16)]:
        d.ellipse([S(bx - br), S(by - br), S(bx + br), S(by + br)], fill=WHITE, outline=AMBER_MID, width=S(2.5))

    # 中央：立ちはだかる個人情報・手作業の壁（アンバーバリア）
    d.rounded_rectangle([S(578), S(145), S(622), S(775)], radius=S(20), fill=AMBER_LIGHT, outline=AMBER_MID, width=S(4))
    # ストライプ模様
    for sy in range(185, 745, 55):
        d.line([(S(586), S(sy)), (S(614), S(sy + 24))], fill=AMBER_SOFT, width=S(6))
    # 中央の大型ロックシールド
    draw_shield(d, 600, 440, 160, 190, fill=AMBER_LIGHT, outline=AMBER, width=5)
    draw_padlock(d, 600, 442, 64, body_color=AMBER, shackle_color=AMBER)

    # ブロックされる矢印
    draw_arrow_flat(d, 425, 450, 510, 450, color=AMBER_MID, shaft_w=8, head=22)

    # 右側：活用したい最新の生成AI（クラウド＋分析カード）
    draw_cloud(d, 915, 295, 280, 185, fill=BRAND_LIGHT, outline=BRAND, width=5)
    draw_sparkle(d, 870, 285, 28, color=BRAND)
    draw_sparkle(d, 955, 260, 18, color=TEAL_MID)
    draw_sparkle(d, 975, 315, 16, color=SKY)

    # 右下：実現したい分析チャートカード（淡く待機）
    draw_card(img, 760, 470, 330, 245, r=20, fill=WHITE, outline=SLATE_200, width=2.5, shadow=True, shadow_alpha=22)
    d = ImageDraw.Draw(img)
    bars = [70, 115, 95, 145, 165]
    for i, bh in enumerate(bars):
        bx = 805 + i * 52
        col = BRAND if i >= 3 else BRAND_SOFT
        d.rounded_rectangle([S(bx), S(670 - bh), S(bx + 32), S(670)], radius=S(6), fill=col)
    # 上昇トレンド線
    pts = [(S(821 + i * 52), S(650 - bh)) for i, bh in enumerate(bars)]
    d.line(pts, fill=TEAL, width=S(4.5), joint="curve")
    for px, py in pts:
        d.ellipse([px - S(6), py - S(6), px + S(6), py + S(6)], fill=WHITE, outline=TEAL, width=S(3))

    finish_canvas(img, W, H, ASSETS_DIR / "02_bg_dilemma.png")


# ==============================================================================
# 3. 仕組みの全体像（3ゾーン物理エアギャップ 横長パノラマ 2200x660）
# ==============================================================================
def gen_03_architecture() -> None:
    W, H = 2200, 660
    img = new_canvas(W, H, WHITE)

    # 3つのゾーン背景パネル
    # ゾーン1：通常業務エリア（左）
    draw_card(img, 40, 45, 560, 570, r=28, fill=SLATE_100, outline=SLATE_200, width=3, shadow=False)
    # ゾーン2：安全化専用エリア（中央・強調）
    add_soft_glow(img, 1100, 330, 340, 280, (191, 219, 254), alpha=180, blur=40)
    draw_card(img, 770, 30, 660, 600, r=32, fill=BRAND_LIGHT, outline=BRAND, width=5, shadow=True, shadow_alpha=32)
    # ゾーン3：AI活用エリア（右）
    draw_card(img, 1600, 45, 560, 570, r=28, fill=TEAL_LIGHT, outline=TEAL_SOFT, width=3, shadow=False)

    # --- ゾーン1内部：社内デスクトップPC＋書類 ---
    sx, sy, sw, sh = draw_laptop(img, 260, 360, 280, frame_color=SLATE_600, screen_color=WHITE, accent=SLATE_400)
    d = ImageDraw.Draw(img)
    for i in range(4):
        d.rounded_rectangle([S(sx + 22), S(sy + 24 + i * 26), S(sx + sw - (30 if i % 2 == 0 else 75)), S(sy + 36 + i * 26)], radius=S(4), fill=SLATE_200)
    draw_doc_icon(img, 415, 220, 130, 160, accent=AMBER, line_colors=[AMBER_SOFT, SLATE_200, SLATE_200], badge="lock")
    # オンラインWi-Fiアイコン（左上）
    d = ImageDraw.Draw(img)
    wx, wy = 135, 135
    d.ellipse([S(wx - 40), S(wy - 40), S(wx + 40), S(wy + 40)], fill=WHITE, outline=SLATE_400, width=S(2.5))
    for rad in [24, 16, 9]:
        d.arc([S(wx - rad), S(wy - rad + 8), S(wx + rad), S(wy + rad + 8)], start=220, end=320, fill=BRAND, width=S(3.5))
    d.ellipse([S(wx - 4), S(wy + 12), S(wx + 4), S(wy + 20)], fill=BRAND)

    # --- 矢印1：暗号化USB ---
    draw_arrow_flat(d, 618, 330, 748, 330, color=BRAND, shaft_w=9, head=26)
    draw_card(img, 622, 195, 126, 95, r=16, fill=WHITE, outline=BRAND_SOFT, width=2.5, shadow=True, shadow_alpha=20)
    draw_usb_stick(img, 682, 242, scale=1.25)

    # --- ゾーン2内部：完全オフライン専用端末＋大型シールド＋Wi-Fi遮断 ---
    d = ImageDraw.Draw(img)
    draw_shield(d, 1100, 345, 420, 440, fill=WHITE, outline=BRAND_SOFT, width=5)
    sx2, sy2, sw2, sh2 = draw_laptop(img, 1100, 385, 285, frame_color=DARK_BG, screen_color=WHITE, accent=BRAND)
    d = ImageDraw.Draw(img)
    # 画面内：変換＆確認UI
    d.rounded_rectangle([S(sx2 + 16), S(sy2 + 14), S(sx2 + sw2 - 16), S(sy2 + 34)], radius=S(5), fill=BRAND)
    # 左ペイン（元）→ 右ペイン（安全化済み）
    d.rounded_rectangle([S(sx2 + 16), S(sy2 + 44), S(sx2 + sw2 * 0.46), S(sy2 + sh2 - 16)], radius=S(6), fill=SLATE_100, outline=SLATE_200, width=S(1.5))
    d.rounded_rectangle([S(sx2 + sw2 * 0.54), S(sy2 + 44), S(sx2 + sw2 - 16), S(sy2 + sh2 - 16)], radius=S(6), fill=TEAL_LIGHT, outline=TEAL_SOFT, width=S(1.5))
    for i in range(3):
        d.rounded_rectangle([S(sx2 + 24), S(sy2 + 58 + i * 20), S(sx2 + sw2 * 0.42), S(sy2 + 66 + i * 20)], radius=S(3), fill=AMBER_SOFT if i == 1 else SLATE_400)
        d.rounded_rectangle([S(sx2 + sw2 * 0.58), S(sy2 + 58 + i * 20), S(sx2 + sw2 - 24), S(sy2 + 66 + i * 20)], radius=S(3), fill=TEAL_MID if i == 1 else TEAL_SOFT)
    # 上部に明確なWi-Fi遮断アイコン
    draw_wifi_off(d, 1100, 145, 48)
    # 右下に承認チェックバッジ
    d.ellipse([S(1240), S(450), S(1320), S(530)], fill=TEAL, outline=WHITE, width=S(5))
    draw_check(d, 1280, 490, 38, color=WHITE, width=6)

    # --- 矢印2：安全確認済みデータ ---
    draw_arrow_flat(d, 1452, 330, 1582, 330, color=TEAL, shaft_w=9, head=26)
    draw_doc_icon(img, 1466, 160, 98, 125, accent=TEAL, line_colors=[TEAL_SOFT, SLATE_200], badge="check")

    # --- ゾーン3内部：最新クラウドAI＋分析活用 ---
    d = ImageDraw.Draw(img)
    draw_cloud(d, 1880, 225, 310, 190, fill=WHITE, outline=TEAL, width=5)
    draw_sparkle(d, 1835, 215, 28, color=BRAND)
    draw_sparkle(d, 1925, 195, 20, color=TEAL_MID)
    draw_sparkle(d, 1948, 250, 16, color=SKY)
    # 下部に分析グラフ＋レポートカード
    draw_card(img, 1680, 375, 400, 195, r=18, fill=WHITE, outline=TEAL_SOFT, width=2.5, shadow=True, shadow_alpha=20)
    d = ImageDraw.Draw(img)
    for i, bh in enumerate([50, 88, 72, 112, 130]):
        bx = 1720 + i * 44
        d.rounded_rectangle([S(bx), S(535 - bh), S(bx + 26), S(535)], radius=S(5), fill=TEAL if i >= 3 else TEAL_SOFT)
    # 右側ミニインサイト行
    for i in range(4):
        d.rounded_rectangle([S(1955), S(415 + i * 30), S(2050 if i % 2 == 0 else 2030), S(427 + i * 30)], radius=S(5), fill=BRAND_SOFT if i == 0 else SLATE_200)

    finish_canvas(img, W, H, ASSETS_DIR / "03_arch_airgap.png")


# ==============================================================================
# 4. 3段階チェック＋人間確認イラスト（白背景・1200x900）
# ==============================================================================
def gen_04_security_3step() -> None:
    W, H = 1200, 900
    img = new_canvas(W, H, WHITE)
    add_soft_glow(img, 540, 440, 360, 260, (219, 234, 254), alpha=150, blur=50)
    add_soft_glow(img, 930, 500, 220, 220, (204, 251, 241), alpha=150, blur=45)

    # 左：生データ文書
    draw_doc_icon(img, 65, 315, 165, 215, accent=AMBER, line_colors=[AMBER_SOFT, SLATE_200, AMBER_SOFT, SLATE_200], badge="lock")
    d = ImageDraw.Draw(img)
    draw_arrow_flat(d, 248, 422, 312, 422, color=BRAND, shaft_w=7, head=18)

    # 中央：3枚の斜め重なりフィルター層（第1・第2・第3段階）
    layers = [
        (325, 220, BRAND, BRAND_LIGHT),
        (455, 265, BRAND_DARK, BRAND_LIGHT),
        (585, 310, TEAL, TEAL_LIGHT),
    ]
    for idx, (lx, ly, col, bg) in enumerate(layers):
        draw_card(img, lx, ly, 165, 310, r=20, fill=bg, outline=col, width=3.5, shadow=True, shadow_alpha=24)
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([S(lx + 18), S(ly + 18), S(lx + 147), S(ly + 42)], radius=S(8), fill=col)
        # フィルターバー模様
        for j in range(5):
            fy = ly + 66 + j * 42
            d.rounded_rectangle([S(lx + 24), S(fy), S(lx + 141), S(fy + 16)], radius=S(6), fill=WHITE, outline=SLATE_200, width=S(1.5))
            if j == idx + 1:
                d.rounded_rectangle([S(lx + 30), S(fy + 3), S(lx + 96), S(fy + 13)], radius=S(4), fill=col)
            else:
                d.rounded_rectangle([S(lx + 30), S(fy + 3), S(lx + 115), S(fy + 13)], radius=S(4), fill=SLATE_200)

    draw_arrow_flat(d, 765, 440, 835, 440, color=TEAL, shaft_w=7, head=18)

    # 右上：確認1画面PC
    sx, sy, sw, sh = draw_laptop(img, 995, 330, 285, frame_color=DARK_BG, screen_color=WHITE, accent=TEAL)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(sx + 14), S(sy + 14), S(sx + sw - 14), S(sy + 32)], radius=S(5), fill=TEAL)
    for i in range(4):
        fill_c = (254, 202, 202, 255) if i == 1 else SLATE_200
        d.rounded_rectangle([S(sx + 18), S(sy + 48 + i * 24), S(sx + sw - 26), S(sy + 60 + i * 24)], radius=S(4), fill=fill_c)
    # 承認スタンプボタン
    d.rounded_rectangle([S(sx + sw - 82), S(sy + sh - 30), S(sx + sw - 14), S(sy + sh - 10)], radius=S(6), fill=TEAL)

    # 右下：確認する担当者＋承認＆記録バッジ
    draw_card(img, 840, 515, 305, 255, r=24, fill=TEAL_LIGHT, outline=TEAL_SOFT, width=2.5, shadow=True, shadow_alpha=20)
    d = ImageDraw.Draw(img)
    draw_person_bust(d, 960, 610, scale=0.95, shirt=TEAL, tie=WHITE, hair_style="bob")
    # 承認チェック大型バッジ
    d.ellipse([S(1038), S(548), S(1122), S(632)], fill=TEAL, outline=WHITE, width=S(5))
    draw_check(d, 1080, 590, 40, color=WHITE, width=6)
    # 監査時計アイコン（承認記録）
    d.ellipse([S(1050), S(658), S(1112), S(720)], fill=WHITE, outline=BRAND, width=S(4))
    d.line([(S(1081), S(689)), (S(1081), S(670))], fill=BRAND, width=S(4))
    d.line([(S(1081), S(689)), (S(1096), S(697))], fill=BRAND, width=S(4))

    finish_canvas(img, W, H, ASSETS_DIR / "04_security_3step.png")


# ==============================================================================
# 5. 得られる効果イラスト（白背景・1200x900）
# ==============================================================================
def gen_05_benefits() -> None:
    W, H = 1200, 900
    img = new_canvas(W, H, WHITE)
    add_soft_glow(img, 600, 420, 420, 300, (219, 234, 254), alpha=150, blur=55)
    add_soft_glow(img, 880, 320, 260, 220, (204, 251, 241), alpha=150, blur=50)

    # 上段メイン：分析ダッシュボードカード
    draw_card(img, 140, 90, 610, 385, r=24, fill=WHITE, outline=BRAND_SOFT, width=3, shadow=True, shadow_alpha=26)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(140), S(90), S(750), S(142)], radius=S(20), fill=BRAND)
    d.rectangle([S(140), S(122), S(750), S(142)], fill=BRAND)
    for k in range(3):
        d.ellipse([S(172 + k * 24), S(109), S(186 + k * 24), S(123)], fill=BRAND_SOFT)

    # 棒グラフ＋上昇曲線
    bars = [85, 130, 115, 175, 215, 240]
    for i, bh in enumerate(bars):
        bx = 195 + i * 78
        c = TEAL if i >= 4 else (BRAND_MID if i >= 2 else BRAND_SOFT)
        d.rounded_rectangle([S(bx), S(430 - bh), S(bx + 44), S(430)], radius=S(8), fill=c)
    pts = [(S(217 + i * 78), S(402 - bh)) for i, bh in enumerate(bars)]
    d.line(pts, fill=BRAND_DARK, width=S(5.5), joint="curve")
    for px, py in pts:
        d.ellipse([px - S(8), py - S(8), px + S(8), py + S(8)], fill=WHITE, outline=BRAND_DARK, width=S(3.5))

    # 右上：説明責任・監査証跡シールドカード
    draw_card(img, 795, 125, 315, 310, r=24, fill=TEAL_LIGHT, outline=TEAL_SOFT, width=3, shadow=True, shadow_alpha=24)
    d = ImageDraw.Draw(img)
    draw_shield(d, 952, 265, 165, 195, fill=TEAL, outline=WHITE, width=4)
    draw_check(d, 952, 265, 76, color=WHITE, width=10)

    # 下段：笑顔で協働する2人のビジネスパーソン＋ナレッジ共有ブック
    draw_card(img, 115, 520, 445, 290, r=26, fill=BRAND_LIGHT, outline=BRAND_SOFT, width=2.5, shadow=True, shadow_alpha=20)
    d = ImageDraw.Draw(img)
    draw_person_bust(d, 255, 635, scale=1.05, shirt=BRAND, tie=SKY, hair_style="short")
    draw_person_bust(d, 425, 635, scale=1.05, shirt=TEAL, tie=WHITE, hair_style="bob")

    # 右下：ナレッジ資産化カード（開いた本＋電球スパークル）
    draw_card(img, 605, 520, 480, 290, r=26, fill=WHITE, outline=SLATE_200, width=2.5, shadow=True, shadow_alpha=22)
    d = ImageDraw.Draw(img)
    # 開いたハンドブック
    d.rounded_rectangle([S(665), S(590), S(820), S(755)], radius=S(12), fill=BRAND_LIGHT, outline=BRAND, width=S(3.5))
    d.rounded_rectangle([S(820), S(590), S(975), S(755)], radius=S(12), fill=TEAL_LIGHT, outline=TEAL, width=S(3.5))
    for i in range(4):
        d.rounded_rectangle([S(690), S(620 + i * 28), S(795), S(632 + i * 28)], radius=S(5), fill=BRAND_SOFT)
        d.rounded_rectangle([S(845), S(620 + i * 28), S(950), S(632 + i * 28)], radius=S(5), fill=TEAL_SOFT)
    draw_sparkle(d, 1020, 585, 28, color=AMBER_MID)
    draw_sparkle(d, 990, 545, 16, color=BRAND_MID)

    finish_canvas(img, W, H, ASSETS_DIR / "05_benefits_value.png")


# ==============================================================================
# 6. 辞書カスタマイズオプション（5種アイコン集約・1000x1000）
# ==============================================================================
def draw_dict_badge(img: Image.Image, cx: float, cy: float, r: float, kind: str, color) -> None:
    add_drop_shadow_rrect(img, cx - r, cy - r, r * 2, r * 2, r=r, dy=8, blur=14, alpha=26)
    d = ImageDraw.Draw(img)
    d.ellipse([S(cx - r), S(cy - r), S(cx + r), S(cy + r)], fill=WHITE, outline=color, width=S(5))
    d.ellipse([S(cx - r + 10), S(cy - r + 10), S(cx + r - 10), S(cy + r - 10)], fill=BRAND_LIGHT if color == BRAND else TEAL_LIGHT)

    if kind == "pin":  # 地名（マップピン）
        pr = r * 0.36
        d.ellipse([S(cx - pr), S(cy - pr * 1.25), S(cx + pr), S(cy + pr * 0.75)], fill=color)
        d.polygon([(S(cx - pr * 0.85), S(cy + pr * 0.15)), (S(cx + pr * 0.85), S(cy + pr * 0.15)), (S(cx), S(cy + pr * 1.38))], fill=color)
        d.ellipse([S(cx - pr * 0.42), S(cy - pr * 0.67), S(cx + pr * 0.42), S(cy + pr * 0.17)], fill=WHITE)
    elif kind == "train":  # 駅名（電車）
        tw, th = r * 0.72, r * 0.84
        d.rounded_rectangle([S(cx - tw / 2), S(cy - th / 2), S(cx + tw / 2), S(cy + th * 0.34)], radius=S(12), fill=color)
        d.rounded_rectangle([S(cx - tw * 0.36), S(cy - th * 0.34), S(cx + tw * 0.36), S(cy - th * 0.02)], radius=S(5), fill=WHITE)
        d.ellipse([S(cx - tw * 0.28), S(cy + th * 0.10), S(cx - tw * 0.12), S(cy + th * 0.24)], fill=AMBER_SOFT)
        d.ellipse([S(cx + tw * 0.12), S(cy + th * 0.10), S(cx + tw * 0.28), S(cy + th * 0.24)], fill=AMBER_SOFT)
        d.line([(S(cx - tw * 0.32), S(cy + th * 0.36)), (S(cx - tw * 0.46), S(cy + th * 0.54))], fill=color, width=S(5))
        d.line([(S(cx + tw * 0.32), S(cy + th * 0.36)), (S(cx + tw * 0.46), S(cy + th * 0.54))], fill=color, width=S(5))
    elif kind == "company":  # 会社名（オフィスビル）
        d.rounded_rectangle([S(cx - 32), S(cy - 38), S(cx + 8), S(cy + 36)], radius=S(6), fill=color)
        d.rounded_rectangle([S(cx + 4), S(cy - 14), S(cx + 34), S(cy + 36)], radius=S(6), fill=BRAND_MID)
        for row in range(3):
            for col in range(2):
                d.rectangle([S(cx - 24 + col * 14), S(cy - 26 + row * 18), S(cx - 16 + col * 14), S(cy - 16 + row * 18)], fill=WHITE)
        for row in range(2):
            d.rectangle([S(cx + 14), S(cy - 2 + row * 18), S(cx + 24), S(cy + 8 + row * 18)], fill=WHITE)
    elif kind == "hospital":  # 医療機関名（病院十字）
        d.rounded_rectangle([S(cx - 34), S(cy - 28), S(cx + 34), S(cy + 34)], radius=S(10), fill=color)
        d.rounded_rectangle([S(cx - 10), S(cy - 16), S(cx + 10), S(cy + 22)], radius=S(3), fill=WHITE)
        d.rounded_rectangle([S(cx - 20), S(cy - 6), S(cx + 20), S(cy + 12)], radius=S(3), fill=WHITE)
    elif kind == "school":  # 学校名（校舎・角帽）
        # 角帽（グラデュエーションキャップ）
        d.polygon([(S(cx), S(cy - 34)), (S(cx + 46), S(cy - 10)), (S(cx), S(cy + 14)), (S(cx - 46), S(cy - 10))], fill=color)
        d.pieslice([S(cx - 28), S(cy - 6), S(cx + 28), S(cy + 36)], start=0, end=180, fill=BRAND_DARK if color == BRAND else TEAL)
        d.line([(S(cx + 38), S(cy - 8)), (S(cx + 38), S(cy + 24))], fill=AMBER_MID, width=S(4.5))
        d.ellipse([S(cx + 33), S(cy + 20), S(cx + 43), S(cy + 30)], fill=AMBER_MID)


def gen_06_dict_custom() -> None:
    W, H = 1000, 1000
    img = new_canvas(W, H, WHITE)
    cx, cy = 500, 500
    add_soft_glow(img, cx, cy, 340, 340, (219, 234, 254), alpha=165, blur=55)
    add_soft_glow(img, cx, cy, 210, 210, (204, 251, 241), alpha=150, blur=40)

    d = ImageDraw.Draw(img)
    # 接続リング
    orbit_r = 325
    d.ellipse([S(cx - orbit_r), S(cy - orbit_r), S(cx + orbit_r), S(cy + orbit_r)], outline=BRAND_SOFT, width=S(3.5))

    # 5種のバッジ座標（正五角形配置）
    items = [
        (-90, "pin", BRAND),
        (-18, "train", TEAL),
        (54, "company", BRAND),
        (126, "hospital", TEAL),
        (198, "school", BRAND),
    ]
    for deg, _, col in items:
        rad = math.radians(deg)
        bx = cx + orbit_r * math.cos(rad)
        by = cy + orbit_r * math.sin(rad)
        d.line([(S(cx), S(cy)), (S(bx), S(by))], fill=BRAND_SOFT if col == BRAND else TEAL_SOFT, width=S(6))

    # 中央コア：専用マスタ辞書（シールド＋辞書ブック）
    add_drop_shadow_rrect(img, cx - 145, cy - 145, 290, 290, r=145, dy=12, blur=20, alpha=34)
    d = ImageDraw.Draw(img)
    d.ellipse([S(cx - 145), S(cy - 145), S(cx + 145), S(cy + 145)], fill=BRAND_DARK, outline=SKY, width=S(6))
    d.ellipse([S(cx - 122), S(cy - 122), S(cx + 122), S(cy + 122)], fill=BRAND)
    # ブックアイコン
    d.rounded_rectangle([S(cx - 72), S(cy - 54), S(cx), S(cy + 58)], radius=S(10), fill=WHITE)
    d.rounded_rectangle([S(cx), S(cy - 54), S(cx + 72), S(cy + 58)], radius=S(10), fill=BRAND_LIGHT)
    for i in range(4):
        d.rounded_rectangle([S(cx - 56), S(cy - 34 + i * 22), S(cx - 14), S(cy - 25 + i * 22)], radius=S(4), fill=BRAND_SOFT)
        d.rounded_rectangle([S(cx + 14), S(cy - 34 + i * 22), S(cx + 56), S(cy - 25 + i * 22)], radius=S(4), fill=TEAL_SOFT)
    # コア右下チェック
    d.ellipse([S(cx + 56), S(cy + 56), S(cx + 126), S(cy + 126)], fill=TEAL_MID, outline=WHITE, width=S(5))
    draw_check(d, cx + 91, cy + 91, 34, color=WHITE, width=6)

    # 5種アイコンバッジ描画
    for deg, kind, col in items:
        rad = math.radians(deg)
        bx = cx + orbit_r * math.cos(rad)
        by = cy + orbit_r * math.sin(rad)
        draw_dict_badge(img, bx, by, 86, kind, col)

    finish_canvas(img, W, H, ASSETS_DIR / "06_dict_custom.png")


# ==============================================================================
# 7. 無料事前確認・オンライン相談イラスト（白背景・1200x900）
# ==============================================================================
def gen_07_trial_support() -> None:
    W, H = 1200, 900
    img = new_canvas(W, H, WHITE)
    add_soft_glow(img, 580, 440, 400, 290, (219, 234, 254), alpha=155, blur=55)
    add_soft_glow(img, 920, 560, 220, 200, (204, 251, 241), alpha=150, blur=45)

    # 中央：オンライン相談ノートPC（画面内にアドバイザー）
    sx, sy, sw, sh = draw_laptop(img, 520, 455, 580, frame_color=DARK_BG, screen_color=BRAND_LIGHT, accent=BRAND)
    d = ImageDraw.Draw(img)
    # 画面左：オンライン担当者ビデオ枠
    d.rounded_rectangle([S(sx + 18), S(sy + 18), S(sx + sw * 0.50), S(sy + sh - 18)], radius=S(12), fill=WHITE, outline=BRAND_SOFT, width=S(2))
    draw_person_bust(d, sx + sw * 0.27, sy + sh * 0.44, scale=0.88, shirt=BRAND_DARK, tie=SKY, hair_style="short")
    # オンライン通話グリーンランプ
    d.ellipse([S(sx + 32), S(sy + 32), S(sx + 46), S(sy + 46)], fill=TEAL_MID)

    # 画面右：画面共有中のビフォー→アフター確認UI
    d.rounded_rectangle([S(sx + sw * 0.54), S(sy + 18), S(sx + sw - 18), S(sy + sh - 18)], radius=S(12), fill=WHITE, outline=TEAL_SOFT, width=S(2))
    d.rounded_rectangle([S(sx + sw * 0.58), S(sy + 34), S(sx + sw - 34), S(sy + 54)], radius=S(6), fill=TEAL)
    for i in range(5):
        col = TEAL_SOFT if i in (1, 3) else SLATE_200
        d.rounded_rectangle([S(sx + sw * 0.58), S(sy + 72 + i * 32), S(sx + sw - (40 if i % 2 == 0 else 72)), S(sy + 86 + i * 32)], radius=S(5), fill=col)

    # 左上：送付する架空サンプル文書
    draw_doc_icon(img, 55, 145, 160, 200, accent=BRAND, line_colors=[BRAND_SOFT, SLATE_200, SLATE_200, SLATE_200])
    d = ImageDraw.Draw(img)
    draw_arrow_flat(d, 224, 245, 266, 265, color=BRAND, shaft_w=7, head=18)

    # 右側：返却される安全化確認済み文書カード（大型チェック付き）
    draw_doc_icon(img, 880, 190, 210, 265, accent=TEAL, line_colors=[TEAL_SOFT, SLATE_200, TEAL_SOFT, SLATE_200, SLATE_200], badge="check")
    d = ImageDraw.Draw(img)
    draw_arrow_flat(d, 805, 355, 868, 325, color=TEAL, shaft_w=7, head=18)

    # 右下：安心マークの相談者（クライアント）
    draw_card(img, 815, 515, 310, 255, r=24, fill=TEAL_LIGHT, outline=TEAL_SOFT, width=2.5, shadow=True, shadow_alpha=20)
    d = ImageDraw.Draw(img)
    draw_person_bust(d, 970, 612, scale=0.98, shirt=TEAL, tie=WHITE, hair_style="bob")
    draw_sparkle(d, 865, 560, 20, color=BRAND_MID)
    draw_sparkle(d, 1082, 558, 16, color=AMBER_MID)

    finish_canvas(img, W, H, ASSETS_DIR / "07_trial_support.png")


def main() -> None:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    gen_01_cover()
    gen_02_dilemma()
    gen_03_architecture()
    gen_04_security_3step()
    gen_05_benefits()
    gen_06_dict_custom()
    gen_07_trial_support()
    print(f"Generated 7 visual assets in: {ASSETS_DIR}")


if __name__ == "__main__":
    main()
