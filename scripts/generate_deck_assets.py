#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI CleanGate 営業提案資料用 高精細フラット＆建築的幾何イラスト生成スクリプト（新ブランドVI準拠）

ブランド規定（assets/brand/BRAND_GUIDELINES.md）準拠カラー:
  - ベース（白）       : #FFFFFF
  - サーフェス         : #F2F6F4
  - ボーダー           : #D5E0DC
  - キーカラー（深緑） : #125440
  - アクセント（赤）   : #D93848（5%以下・課題／リスク検知／重要1点に限定、濃緑上は必ず白フチ付与）
  - 本文テキスト       : #16231F（純黒不使用）
  - 補足テキスト       : #4E5F59

2x スーパーサンプリング（SSAA）により、テキストなし・高精細 PNG イラスト資産（全18枚）を
docs/assets/ へ生成する。
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path
import sys

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from deck_theme import ASSETS_DIR as _DEFAULT_ASSETS_DIR, BRAND_HEX, hex_to_rgba

ASSETS_DIR = _DEFAULT_ASSETS_DIR

try:
    from PIL import Image, ImageDraw, ImageFilter
except ImportError as exc:
    raise SystemExit(
        "図版生成には Pillow が必要です: pip install -r requirements-docs.txt"
    ) from exc

# ==============================================================================
# 新ブランドVI カラーパレット（scripts/deck_theme.py 経由で BRAND_GUIDELINES.md 準拠）
# ==============================================================================
WHITE = hex_to_rgba(BRAND_HEX["BASE"])
SURFACE = hex_to_rgba(BRAND_HEX["SURFACE"])
SURFACE_2 = hex_to_rgba(BRAND_HEX["SURFACE_2"])
BORDER = hex_to_rgba(BRAND_HEX["BORDER"])
BORDER_STRONG = hex_to_rgba(BRAND_HEX["BORDER_STRONG"])

KEY = hex_to_rgba(BRAND_HEX["KEY"])
KEY_DEEP = hex_to_rgba(BRAND_HEX["KEY_DEEP"])
KEY_CARD = hex_to_rgba(BRAND_HEX["KEY_CARD"])
KEY_MID = hex_to_rgba(BRAND_HEX["KEY_MID"])
KEY_SOFT = hex_to_rgba(BRAND_HEX["KEY_SOFT"])
KEY_PALE = hex_to_rgba(BRAND_HEX["KEY_PALE"])

ACCENT = hex_to_rgba(BRAND_HEX["ACCENT"])
ACCENT_SOFT = hex_to_rgba(BRAND_HEX["ACCENT_SOFT"])
ACCENT_BORDER = hex_to_rgba(BRAND_HEX["ACCENT_BORDER"])

TEXT = hex_to_rgba(BRAND_HEX["TEXT"])
MUTED = hex_to_rgba(BRAND_HEX["MUTED"])

SKIN = hex_to_rgba(BRAND_HEX["SKIN"])
HAIR = TEXT

SS = 2  # 2x スーパーサンプリング


def S(v: float) -> int:
    return int(round(v * SS))


def new_canvas(w: int, h: int, bg: tuple[int, int, int, int]) -> Image.Image:
    return Image.new("RGBA", (w * SS, h * SS), bg)


def finish_canvas(img: Image.Image, w: int, h: int, path: Path) -> None:
    out = img.resize((w, h), Image.Resampling.LANCZOS).convert("RGB")
    # LANCZOS 負ローブによる純黒 (0, 0, 0) クリップを防止（BRAND_GUIDELINES.md 純黒不使用遵守）
    r, g, b = out.split()
    r = r.point(lambda v: 11 if v < 11 else v)
    g = g.point(lambda v: 20 if v < 20 else v)
    b = b.point(lambda v: 18 if v < 18 else v)
    out = Image.merge("RGB", (r, g, b))
    path.parent.mkdir(parents=True, exist_ok=True)
    out.save(path, format="PNG", optimize=True)


def add_soft_glow(
    img: Image.Image,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    color: tuple[int, int, int],
    alpha: int = 55,
    blur: float = 42,
) -> None:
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
    r: float = 12,
    dx: float = 0,
    dy: float = 6,
    blur: float = 12,
    alpha: int = 18,
    shadow_rgb: tuple[int, int, int] = (18, 84, 64),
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
    r: float = 12,
    fill=WHITE,
    outline=BORDER,
    width: float = 2,
    shadow: bool = False,
    shadow_alpha: int = 16,
) -> None:
    if shadow:
        add_drop_shadow_rrect(img, x, y, w, h, r=r, dy=6, blur=10, alpha=shadow_alpha)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(
        [S(x), S(y), S(x + w), S(y + h)],
        radius=S(r),
        fill=fill,
        outline=outline,
        width=S(width) if outline else 0,
    )


def draw_shield(draw: ImageDraw.ImageDraw, cx: float, cy: float, w: float, h: float, fill, outline=None, width: float = 3.5) -> None:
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


def draw_cross(draw: ImageDraw.ImageDraw, cx: float, cy: float, size: float, color=WHITE, width: float = 5) -> None:
    off = size * 0.34
    draw.line([(S(cx - off), S(cy - off)), (S(cx + off), S(cy + off))], fill=color, width=S(width))
    draw.line([(S(cx + off), S(cy - off)), (S(cx - off), S(cy + off))], fill=color, width=S(width))


def draw_padlock(draw: ImageDraw.ImageDraw, cx: float, cy: float, size: float, body_color=ACCENT, shackle_color=ACCENT) -> None:
    bw = size * 0.88
    bh = size * 0.68
    sw = size * 0.52
    sh = size * 0.48
    w_sh = max(2.5, size * 0.12)
    draw.arc(
        [S(cx - sw / 2), S(cy - bh / 2 - sh * 0.72), S(cx + sw / 2), S(cy - bh / 2 + sh * 0.45)],
        start=180,
        end=360,
        fill=shackle_color,
        width=S(w_sh),
    )
    draw.line(
        [(S(cx - sw / 2), S(cy - bh / 2 - sh * 0.14)), (S(cx - sw / 2), S(cy - bh / 2 + 4))],
        fill=shackle_color,
        width=S(w_sh),
    )
    draw.line(
        [(S(cx + sw / 2), S(cy - bh / 2 - sh * 0.14)), (S(cx + sw / 2), S(cy - bh / 2 + 4))],
        fill=shackle_color,
        width=S(w_sh),
    )
    draw.rounded_rectangle(
        [S(cx - bw / 2), S(cy - bh / 2 + 2), S(cx + bw / 2), S(cy + bh / 2 + 2)],
        radius=S(size * 0.14),
        fill=body_color,
    )
    kr = size * 0.10
    draw.ellipse([S(cx - kr), S(cy - kr + 2), S(cx + kr), S(cy + kr + 2)], fill=WHITE)
    draw.rectangle([S(cx - kr * 0.45), S(cy + 2), S(cx + kr * 0.45), S(cy + bh * 0.28 + 2)], fill=WHITE)


def draw_cloud(draw: ImageDraw.ImageDraw, cx: float, cy: float, w: float, h: float, fill=SURFACE, outline=KEY, width: float = 4) -> None:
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


def draw_sparkle(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, color=KEY) -> None:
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


def draw_doc_icon(
    img: Image.Image,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    accent=KEY,
    line_colors=None,
    badge: str | None = None,
) -> None:
    draw_card(img, x, y, w, h, r=10, fill=WHITE, outline=BORDER, width=2, shadow=True, shadow_alpha=14)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(x + 12), S(y + 14), S(x + w * 0.52), S(y + 23)], radius=S(3), fill=accent)
    cols = line_colors or [BORDER, BORDER, BORDER, BORDER]
    for i, c in enumerate(cols):
        ly = y + 36 + i * 18
        if ly + 10 > y + h - 12:
            break
        lw = w - 28 if i % 2 == 0 else (w - 44)
        d.rounded_rectangle([S(x + 12), S(ly), S(x + 12 + lw), S(ly + 8)], radius=S(3), fill=c)
    if badge == "lock":
        br = 18
        bx, by = x + w - 8, y + h - 8
        d.ellipse([S(bx - br), S(by - br), S(bx + br), S(by + br)], fill=ACCENT_SOFT, outline=ACCENT, width=S(2.5))
        draw_padlock(d, bx, by + 1, 18, body_color=ACCENT, shackle_color=ACCENT)
    elif badge == "lock_muted":
        br = 18
        bx, by = x + w - 8, y + h - 8
        d.ellipse([S(bx - br), S(by - br), S(bx + br), S(by + br)], fill=SURFACE, outline=MUTED, width=S(2.5))
        draw_padlock(d, bx, by + 1, 18, body_color=MUTED, shackle_color=MUTED)
    elif badge == "check":
        br = 18
        bx, by = x + w - 8, y + h - 8
        d.ellipse([S(bx - br), S(by - br), S(bx + br), S(by + br)], fill=KEY, outline=WHITE, width=S(2.5))
        draw_check(d, bx, by, 18, color=WHITE, width=3.5)
    elif badge == "cross":
        br = 18
        bx, by = x + w - 8, y + h - 8
        d.ellipse([S(bx - br), S(by - br), S(bx + br), S(by + br)], fill=ACCENT, outline=WHITE, width=S(2.5))
        draw_cross(d, bx, by, 18, color=WHITE, width=3.5)


def draw_laptop(
    img: Image.Image,
    cx: float,
    cy: float,
    w: float,
    *,
    frame_color=TEXT,
    screen_color=WHITE,
    accent=KEY,
    base_color=BORDER,
) -> tuple[float, float, float, float]:
    sw = w * 0.84
    sh = sw * 0.62
    sx = cx - sw / 2
    sy = cy - sh * 0.62
    add_drop_shadow_rrect(img, sx - 8, sy - 8, sw + 16, sh + 26, r=10, dy=8, blur=12, alpha=18)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(sx - 8), S(sy - 8), S(sx + sw + 8), S(sy + sh + 8)], radius=S(10), fill=frame_color)
    d.rounded_rectangle([S(sx), S(sy), S(sx + sw), S(sy + sh)], radius=S(4), fill=screen_color)
    d.ellipse([S(cx - 2.5), S(sy - 5.5), S(cx + 2.5), S(sy - 0.5)], fill=BORDER_STRONG)
    by = sy + sh + 8
    d.polygon(
        [
            (S(cx - w * 0.48), S(by)),
            (S(cx + w * 0.48), S(by)),
            (S(cx + w * 0.53), S(by + 14)),
            (S(cx - w * 0.53), S(by + 14)),
        ],
        fill=base_color,
    )
    d.rounded_rectangle([S(cx - w * 0.53), S(by + 10), S(cx + w * 0.53), S(by + 17)], radius=S(3), fill=BORDER_STRONG)
    d.rounded_rectangle([S(cx - w * 0.12), S(by + 2), S(cx + w * 0.12), S(by + 7)], radius=S(2), fill=accent)
    return sx, sy, sw, sh


def draw_person_bust(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    scale: float = 1.0,
    shirt=KEY,
    tie=WHITE,
    hair_style: str = "short",
) -> None:
    r = 34 * scale
    draw.pieslice(
        [S(cx - 66 * scale), S(cy + 18 * scale), S(cx + 66 * scale), S(cy + 146 * scale)],
        start=180,
        end=360,
        fill=shirt,
    )
    draw.rectangle([S(cx - 66 * scale), S(cy + 80 * scale), S(cx + 66 * scale), S(cy + 115 * scale)], fill=shirt)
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
    draw.rounded_rectangle([S(cx - 12 * scale), S(cy + 4 * scale), S(cx + 12 * scale), S(cy + 30 * scale)], radius=S(6 * scale), fill=SKIN)
    if hair_style == "bob":
        draw.rounded_rectangle([S(cx - r * 1.15), S(cy - r * 1.15), S(cx + r * 1.15), S(cy + r * 0.65)], radius=S(r * 0.6), fill=HAIR)
    draw.ellipse([S(cx - r), S(cy - r * 1.15), S(cx + r), S(cy + r * 0.85)], fill=SKIN)
    draw.pieslice([S(cx - r * 1.08), S(cy - r * 1.25), S(cx + r * 1.08), S(cy + r * 0.10)], start=175, end=365, fill=HAIR)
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


def draw_wifi_off(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, *, on_dark: bool = False) -> None:
    """通信遮断（Wi-Fi OFF）バッジ。濃緑上では必ず白地ベース＋白フチを挟む（VI規定厳守）."""
    if on_dark:
        draw.ellipse([S(cx - r - 4), S(cy - r - 4), S(cx + r + 4), S(cy + r + 4)], fill=WHITE)
    draw.ellipse([S(cx - r), S(cy - r), S(cx + r), S(cy + r)], fill=WHITE, outline=ACCENT, width=S(3.5))
    for rad in [r * 0.62, r * 0.42, r * 0.24]:
        draw.arc(
            [S(cx - rad), S(cy - rad + r * 0.14), S(cx + rad), S(cy + rad + r * 0.14)],
            start=220,
            end=320,
            fill=MUTED,
            width=S(3.2),
        )
    draw.ellipse([S(cx - 3.5), S(cy + r * 0.24 - 3.5), S(cx + 3.5), S(cy + r * 0.24 + 3.5)], fill=MUTED)
    off = r * 0.62
    draw.line([(S(cx - off), S(cy - off)), (S(cx + off), S(cy + off))], fill=ACCENT, width=S(4.5))


def draw_usb_stick(img: Image.Image, cx: float, cy: float, scale: float = 1.0) -> None:
    d = ImageDraw.Draw(img)
    w, h = 58 * scale, 26 * scale
    d.rounded_rectangle([S(cx + w * 0.35), S(cy - h * 0.34), S(cx + w * 0.72), S(cy + h * 0.34)], radius=S(3), fill=BORDER_STRONG)
    d.rectangle([S(cx + w * 0.52), S(cy - h * 0.20), S(cx + w * 0.62), S(cy - h * 0.06)], fill=TEXT)
    d.rectangle([S(cx + w * 0.52), S(cy + h * 0.06), S(cx + w * 0.62), S(cy + h * 0.20)], fill=TEXT)
    d.rounded_rectangle([S(cx - w * 0.55), S(cy - h * 0.5), S(cx + w * 0.40), S(cy + h * 0.5)], radius=S(5 * scale), fill=KEY)
    draw_padlock(d, cx - w * 0.08, cy, 15 * scale, body_color=WHITE, shackle_color=KEY_PALE)


def draw_arrow_flat(draw: ImageDraw.ImageDraw, x1: float, y1: float, x2: float, y2: float, color=KEY, shaft_w: float = 6, head: float = 16) -> None:
    angle = math.atan2(y2 - y1, x2 - x1)
    sx = x2 - math.cos(angle) * (head * 0.75)
    sy = y2 - math.sin(angle) * (head * 0.75)
    draw.line([(S(x1), S(y1)), (S(sx), S(sy))], fill=color, width=S(shaft_w))
    p1 = (S(x2), S(y2))
    p2 = (S(x2 - head * math.cos(angle - 0.52)), S(y2 - head * math.sin(angle - 0.52)))
    p3 = (S(x2 - head * math.cos(angle + 0.52)), S(y2 - head * math.sin(angle + 0.52)))
    draw.polygon([p1, p2, p3], fill=color)


def draw_cg_monogram(draw: ImageDraw.ImageDraw, cx: float, cy: float, size: float, *, reverse: bool = False) -> None:
    """ブランドロゴの C・G モノグラム＋右上赤いスクエアを描画."""
    scale = size / 64.0
    ox = cx - 32.0 * scale
    oy = cy - 32.0 * scale
    stroke_col = WHITE if reverse else KEY
    sw = max(2.5, 6.8 * scale)
    # 建築的な直線基調の C・G 輪郭
    pts = [
        (S(ox + 41 * scale), S(oy + 12.5 * scale)),
        (S(ox + 16 * scale), S(oy + 12.5 * scale)),
        (S(ox + 11.5 * scale), S(oy + 17 * scale)),
        (S(ox + 11.5 * scale), S(oy + 47 * scale)),
        (S(ox + 16 * scale), S(oy + 51.5 * scale)),
        (S(ox + 48 * scale), S(oy + 51.5 * scale)),
        (S(ox + 52 * scale), S(oy + 47.5 * scale)),
        (S(ox + 52 * scale), S(oy + 33.5 * scale)),
        (S(ox + 30 * scale), S(oy + 33.5 * scale)),
    ]
    draw.line(pts, fill=stroke_col, width=S(sw), joint="curve")
    # 右上の赤いスクエア（濃緑上は白フチ付与）
    rx1 = ox + 46.2 * scale
    ry1 = oy + 9.1 * scale
    rx2 = rx1 + 9.2 * scale
    ry2 = ry1 + 9.2 * scale
    if reverse:
        pad = 2.0 * scale
        draw.rounded_rectangle([S(rx1 - pad), S(ry1 - pad), S(rx2 + pad), S(ry2 + pad)], radius=S(2.8 * scale), fill=WHITE)
    draw.rounded_rectangle([S(rx1), S(ry1), S(rx2), S(ry2)], radius=S(2.2 * scale), fill=ACCENT)


# ==============================================================================
# 1. 表紙ビジュアル（濃緑 #125440 溶け込み・1000x1000）
# ==============================================================================
def gen_01_cover() -> None:
    W, H = 1000, 1000
    img = new_canvas(W, H, KEY)

    # 濃緑背景の建築的な同心グリッド＋ソフトハイライト
    add_soft_glow(img, 500, 480, 350, 350, (38, 128, 100), alpha=85, blur=70)
    add_soft_glow(img, 500, 480, 200, 200, (11, 56, 43), alpha=110, blur=55)
    d = ImageDraw.Draw(img)
    for r, col in [(365, (38, 128, 100, 110)), (290, (158, 194, 181, 95)), (215, (213, 232, 224, 90))]:
        d.ellipse([S(500 - r), S(480 - r), S(500 + r), S(480 + r)], outline=col, width=S(2))

    # 左側：鍵付き機密データカード（濃緑上の白フチ付き赤1点）
    draw_card(img, 80, 360, 188, 222, r=14, fill=KEY_DEEP, outline=KEY_SOFT, width=2.2, shadow=False)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(108), S(394), S(198), S(408)], radius=S(4), fill=KEY_PALE)
    for i in range(4):
        lw = 132 if i % 2 == 0 else 96
        d.rounded_rectangle([S(108), S(432 + i * 24), S(108 + lw), S(442 + i * 24)], radius=S(3), fill=KEY_MID)
    # 機密ロックバッジ（白地＋赤ロックで濃緑上コントラスト完全確保）
    d.ellipse([S(216), S(524), S(284), S(592)], fill=WHITE, outline=KEY_PALE, width=S(2))
    draw_padlock(d, 250, 559, 28, body_color=ACCENT, shackle_color=ACCENT)

    # 流入矢印
    draw_arrow_flat(d, 286, 470, 354, 470, color=KEY_PALE, shaft_w=6, head=19)

    # 中央：CleanGate 多層シールド＋独立端末
    draw_shield(d, 500, 480, 294, 348, fill=KEY_DEEP, outline=WHITE, width=4.5)
    draw_shield(d, 500, 480, 248, 294, fill=KEY, outline=KEY_SOFT, width=2.2)
    sx, sy, sw, sh = draw_laptop(img, 500, 498, 178, frame_color=KEY_DEEP, screen_color=WHITE, accent=KEY, base_color=KEY_PALE)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(sx + 12), S(sy + 12), S(sx + sw - 12), S(sy + 28)], radius=S(3), fill=KEY)
    d.rounded_rectangle([S(sx + 12), S(sy + 38), S(sx + sw * 0.58), S(sy + 48)], radius=S(3), fill=KEY_SOFT)
    d.rounded_rectangle([S(sx + 12), S(sy + 56), S(sx + sw * 0.72), S(sy + 66)], radius=S(3), fill=BORDER)
    d.ellipse([S(sx + sw - 36), S(sy + sh - 36), S(sx + sw - 10), S(sy + sh - 10)], fill=KEY)
    draw_check(d, sx + sw - 23, sy + sh - 23, 14, color=WHITE, width=3)

    # 上部：オフライン隔離バッジ（白地＋赤斜線）
    draw_wifi_off(d, 500, 354, 32, on_dark=True)

    # 流出矢印
    draw_arrow_flat(d, 648, 470, 718, 470, color=WHITE, shaft_w=6, head=19)

    # 右側：クラウドAI＋承認済みクリーンカード
    draw_cloud(d, 825, 412, 198, 130, fill=KEY_DEEP, outline=WHITE, width=3.5)
    draw_sparkle(d, 800, 406, 22, color=WHITE)
    draw_sparkle(d, 856, 384, 14, color=KEY_PALE)
    draw_sparkle(d, 868, 428, 11, color=KEY_SOFT)

    draw_card(img, 740, 514, 178, 120, r=14, fill=WHITE, outline=KEY_PALE, width=2.5, shadow=False)
    d = ImageDraw.Draw(img)
    for i in range(3):
        d.rounded_rectangle([S(764), S(542 + i * 22), S(764 + (116 if i != 1 else 86)), S(551 + i * 22)], radius=S(3), fill=KEY_SOFT if i == 0 else BORDER)
    d.ellipse([S(872), S(588), S(928), S(644)], fill=KEY, outline=WHITE, width=S(4))
    draw_check(d, 900, 616, 26, color=WHITE, width=4.5)

    # 装飾ドット（建築的スクエアに変更してロゴモチーフと統一）
    for nx, ny, ns, nc in [(210, 232, 10, KEY_PALE), (782, 228, 12, WHITE), (186, 742, 9, KEY_SOFT), (812, 756, 11, KEY_PALE), (500, 806, 10, WHITE)]:
        d.rounded_rectangle([S(nx - ns / 2), S(ny - ns / 2), S(nx + ns / 2), S(ny + ns / 2)], radius=S(2), fill=nc)

    finish_canvas(img, W, H, ASSETS_DIR / "01_cover_cleangate.png")


# ==============================================================================
# 2. 背景・ジレンマイラスト（白背景・1200x900・赤不使用：S02の赤上限を右2壁へ集約）
# ==============================================================================
def gen_02_dilemma() -> None:
    W, H = 1200, 900
    img = new_canvas(W, H, WHITE)
    add_soft_glow(img, 280, 480, 250, 240, (231, 240, 236), alpha=180, blur=45)
    add_soft_glow(img, 930, 320, 220, 200, (231, 240, 236), alpha=160, blur=45)

    # 左側：積み上がる貴重な一次情報（保護対象の錠前はミュートダーク表現）
    draw_doc_icon(img, 90, 220, 190, 230, accent=KEY_MID, line_colors=[KEY_PALE, BORDER, BORDER_STRONG, BORDER])
    draw_doc_icon(img, 145, 290, 195, 235, accent=KEY, line_colors=[KEY_PALE, BORDER, BORDER_STRONG, BORDER])
    draw_doc_icon(img, 200, 360, 200, 240, accent=KEY_DEEP, line_colors=[KEY_PALE, BORDER_STRONG, BORDER, BORDER], badge="lock_muted")

    # 左下：悩む担当者
    draw_card(img, 95, 625, 315, 205, r=18, fill=SURFACE, outline=BORDER, width=2, shadow=False)
    d = ImageDraw.Draw(img)
    draw_person_bust(d, 252, 700, scale=0.95, shirt=KEY_DEEP, tie=KEY_PALE, hair_style="short")
    for bx, by, br in [(432, 695, 7), (458, 672, 10), (488, 646, 14)]:
        d.ellipse([S(bx - br), S(by - br), S(bx + br), S(by + br)], fill=WHITE, outline=MUTED, width=S(2.5))

    # 中央：立ちはだかる保護の壁（ミュートダークの重厚バリア＋錠前）
    d.rounded_rectangle([S(578), S(145), S(622), S(775)], radius=S(12), fill=SURFACE, outline=MUTED, width=S(3.5))
    for sy in range(185, 745, 55):
        d.line([(S(586), S(sy)), (S(614), S(sy + 24))], fill=BORDER_STRONG, width=S(5))
    draw_shield(d, 600, 440, 160, 190, fill=WHITE, outline=MUTED, width=4.5)
    draw_padlock(d, 600, 442, 64, body_color=MUTED, shackle_color=MUTED)

    # ブロックされる矢印
    draw_arrow_flat(d, 425, 450, 508, 450, color=MUTED, shaft_w=7, head=20)

    # 右側：活用したい最新の生成AI（深緑基調）
    draw_cloud(d, 915, 295, 280, 185, fill=SURFACE, outline=KEY, width=4.5)
    draw_sparkle(d, 870, 285, 28, color=KEY)
    draw_sparkle(d, 955, 260, 18, color=KEY_MID)
    draw_sparkle(d, 975, 315, 15, color=KEY_SOFT)

    # 右下：実現したい分析チャートカード
    draw_card(img, 760, 470, 330, 245, r=16, fill=WHITE, outline=BORDER, width=2.2, shadow=False)
    d = ImageDraw.Draw(img)
    bars = [70, 115, 95, 145, 165]
    for i, bh in enumerate(bars):
        bx = 805 + i * 52
        col = KEY if i >= 3 else KEY_SOFT
        d.rounded_rectangle([S(bx), S(670 - bh), S(bx + 32), S(670)], radius=S(4), fill=col)
    pts = [(S(821 + i * 52), S(650 - bh)) for i, bh in enumerate(bars)]
    d.line(pts, fill=KEY_DEEP, width=S(4), joint="curve")
    for px, py in pts:
        d.ellipse([px - S(6), py - S(6), px + S(6), py + S(6)], fill=WHITE, outline=KEY_DEEP, width=S(3))

    finish_canvas(img, W, H, ASSETS_DIR / "02_bg_dilemma.png")


# ==============================================================================
# 3. 仕組みの全体像（3ゾーン物理エアギャップ 横長パノラマ 2200x660）
# ==============================================================================
def gen_03_architecture() -> None:
    W, H = 2200, 660
    img = new_canvas(W, H, WHITE)

    # 3ゾーン背景パネル
    draw_card(img, 40, 45, 560, 570, r=20, fill=SURFACE, outline=BORDER, width=2.5, shadow=False)
    draw_card(img, 770, 30, 660, 600, r=22, fill=SURFACE_2, outline=KEY, width=4.5, shadow=True, shadow_alpha=20)
    draw_card(img, 1600, 45, 560, 570, r=20, fill=SURFACE, outline=KEY_SOFT, width=2.5, shadow=False)

    # ゾーン1：社内業務PC＋鍵付き書類
    sx, sy, sw, sh = draw_laptop(img, 260, 360, 280, frame_color=MUTED, screen_color=WHITE, accent=MUTED)
    d = ImageDraw.Draw(img)
    for i in range(4):
        d.rounded_rectangle([S(sx + 22), S(sy + 24 + i * 26), S(sx + sw - (30 if i % 2 == 0 else 75)), S(sy + 35 + i * 26)], radius=S(3), fill=BORDER)
    draw_doc_icon(img, 415, 220, 130, 160, accent=MUTED, line_colors=[BORDER_STRONG, BORDER, BORDER], badge="lock_muted")
    d = ImageDraw.Draw(img)
    wx, wy = 135, 135
    d.ellipse([S(wx - 38), S(wy - 38), S(wx + 38), S(wy + 38)], fill=WHITE, outline=BORDER_STRONG, width=S(2.5))
    for rad in [23, 15, 8]:
        d.arc([S(wx - rad), S(wy - rad + 8), S(wx + rad), S(wy + rad + 8)], start=220, end=320, fill=KEY, width=S(3.2))
    d.ellipse([S(wx - 4), S(wy + 12), S(wx + 4), S(wy + 20)], fill=KEY)

    # 矢印1：暗号化USB
    draw_arrow_flat(d, 618, 330, 748, 330, color=KEY, shaft_w=8, head=24)
    draw_card(img, 622, 195, 126, 95, r=12, fill=WHITE, outline=KEY_SOFT, width=2.2, shadow=False)
    draw_usb_stick(img, 682, 242, scale=1.22)

    # ゾーン2：AI CleanGate 完全オフライン専用端末
    d = ImageDraw.Draw(img)
    draw_shield(d, 1100, 345, 420, 440, fill=WHITE, outline=KEY_SOFT, width=4)
    sx2, sy2, sw2, sh2 = draw_laptop(img, 1100, 385, 285, frame_color=KEY_DEEP, screen_color=WHITE, accent=KEY)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(sx2 + 16), S(sy2 + 14), S(sx2 + sw2 - 16), S(sy2 + 32)], radius=S(4), fill=KEY)
    d.rounded_rectangle([S(sx2 + 16), S(sy2 + 44), S(sx2 + sw2 * 0.46), S(sy2 + sh2 - 16)], radius=S(4), fill=SURFACE, outline=BORDER, width=S(1.5))
    d.rounded_rectangle([S(sx2 + sw2 * 0.54), S(sy2 + 44), S(sx2 + sw2 - 16), S(sy2 + sh2 - 16)], radius=S(4), fill=SURFACE_2, outline=KEY_SOFT, width=S(1.5))
    for i in range(3):
        d.rounded_rectangle([S(sx2 + 24), S(sy2 + 58 + i * 20), S(sx2 + sw2 * 0.42), S(sy2 + 66 + i * 20)], radius=S(3), fill=ACCENT_BORDER if i == 1 else BORDER_STRONG)
        d.rounded_rectangle([S(sx2 + sw2 * 0.58), S(sy2 + 58 + i * 20), S(sx2 + sw2 - 24), S(sy2 + 66 + i * 20)], radius=S(3), fill=KEY if i == 1 else KEY_SOFT)
    # 通信遮断マーク（赤×の1点象徴）
    draw_wifi_off(d, 1100, 142, 48)
    # 承認チェックバッジ
    d.ellipse([S(1242), S(450), S(1322), S(530)], fill=KEY, outline=WHITE, width=S(5))
    draw_check(d, 1282, 490, 38, color=WHITE, width=6)

    # 矢印2：安全確認済みデータ
    draw_arrow_flat(d, 1452, 330, 1582, 330, color=KEY, shaft_w=8, head=24)
    draw_doc_icon(img, 1466, 160, 98, 125, accent=KEY, line_colors=[KEY_PALE, BORDER], badge="check")

    # ゾーン3：最新クラウドAI＋分析活用
    d = ImageDraw.Draw(img)
    draw_cloud(d, 1880, 225, 310, 190, fill=WHITE, outline=KEY, width=4.5)
    draw_sparkle(d, 1835, 215, 26, color=KEY)
    draw_sparkle(d, 1925, 195, 18, color=KEY_MID)
    draw_sparkle(d, 1948, 250, 14, color=KEY_SOFT)
    draw_card(img, 1680, 375, 400, 195, r=14, fill=WHITE, outline=BORDER, width=2.2, shadow=False)
    d = ImageDraw.Draw(img)
    for i, bh in enumerate([50, 88, 72, 112, 130]):
        bx = 1720 + i * 44
        d.rounded_rectangle([S(bx), S(535 - bh), S(bx + 26), S(535)], radius=S(4), fill=KEY if i >= 3 else KEY_SOFT)
    for i in range(4):
        d.rounded_rectangle([S(1955), S(415 + i * 30), S(2050 if i % 2 == 0 else 2030), S(427 + i * 30)], radius=S(4), fill=KEY_MID if i == 0 else BORDER)

    finish_canvas(img, W, H, ASSETS_DIR / "03_arch_airgap.png")


# ==============================================================================
# 4. 3段階チェック＋人間確認イラスト（白背景・1200x900）
# ==============================================================================
def gen_04_security_3step() -> None:
    W, H = 1200, 900
    img = new_canvas(W, H, WHITE)
    add_soft_glow(img, 540, 440, 360, 260, (231, 240, 236), alpha=170, blur=50)

    # 左：生データ文書
    draw_doc_icon(img, 65, 315, 165, 215, accent=ACCENT, line_colors=[ACCENT_BORDER, BORDER, ACCENT_BORDER, BORDER], badge="lock")
    d = ImageDraw.Draw(img)
    draw_arrow_flat(d, 248, 422, 312, 422, color=KEY, shaft_w=7, head=18)

    # 中央：3枚の斜め重なりフィルター層（深緑階調）
    layers = [
        (325, 220, KEY_MID, WHITE),
        (455, 265, KEY, SURFACE),
        (585, 310, KEY_DEEP, SURFACE_2),
    ]
    for idx, (lx, ly, col, bg) in enumerate(layers):
        draw_card(img, lx, ly, 165, 310, r=14, fill=bg, outline=col, width=3.2, shadow=True, shadow_alpha=18)
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([S(lx + 18), S(ly + 18), S(lx + 147), S(ly + 40)], radius=S(5), fill=col)
        for j in range(5):
            fy = ly + 66 + j * 42
            d.rounded_rectangle([S(lx + 24), S(fy), S(lx + 141), S(fy + 16)], radius=S(4), fill=WHITE, outline=BORDER, width=S(1.5))
            if j == idx + 1:
                d.rounded_rectangle([S(lx + 30), S(fy + 3), S(lx + 96), S(fy + 13)], radius=S(3), fill=col)
            else:
                d.rounded_rectangle([S(lx + 30), S(fy + 3), S(lx + 115), S(fy + 13)], radius=S(3), fill=BORDER)

    draw_arrow_flat(d, 765, 440, 835, 440, color=KEY, shaft_w=7, head=18)

    # 右上：確認1画面PC（要確認ハイライト1行をクリムゾン赤系で表現）
    sx, sy, sw, sh = draw_laptop(img, 995, 330, 285, frame_color=KEY_DEEP, screen_color=WHITE, accent=KEY)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(sx + 14), S(sy + 14), S(sx + sw - 14), S(sy + 30)], radius=S(4), fill=KEY)
    for i in range(4):
        fill_c = ACCENT_BORDER if i == 1 else BORDER
        d.rounded_rectangle([S(sx + 18), S(sy + 48 + i * 24), S(sx + sw - 26), S(sy + 60 + i * 24)], radius=S(3), fill=fill_c)
    d.rounded_rectangle([S(sx + sw - 82), S(sy + sh - 30), S(sx + sw - 14), S(sy + sh - 10)], radius=S(4), fill=KEY)

    # 右下：確認する担当者＋承認＆記録バッジ
    draw_card(img, 840, 515, 305, 255, r=18, fill=SURFACE, outline=BORDER, width=2.2, shadow=False)
    d = ImageDraw.Draw(img)
    draw_person_bust(d, 960, 610, scale=0.95, shirt=KEY, tie=WHITE, hair_style="bob")
    d.ellipse([S(1038), S(548), S(1122), S(632)], fill=KEY, outline=WHITE, width=S(5))
    draw_check(d, 1080, 590, 40, color=WHITE, width=6)
    d.ellipse([S(1050), S(658), S(1112), S(720)], fill=WHITE, outline=KEY_MID, width=S(3.5))
    d.line([(S(1081), S(689)), (S(1081), S(670))], fill=KEY, width=S(3.5))
    d.line([(S(1081), S(689)), (S(1096), S(697))], fill=KEY, width=S(3.5))

    finish_canvas(img, W, H, ASSETS_DIR / "04_security_3step.png")


# ==============================================================================
# 5. 得られる効果イラスト（白背景・1200x900）
# ==============================================================================
def gen_05_benefits() -> None:
    W, H = 1200, 900
    img = new_canvas(W, H, WHITE)
    add_soft_glow(img, 600, 430, 420, 300, (231, 240, 236), alpha=170, blur=55)

    # 上段メイン：分析ダッシュボードカード
    draw_card(img, 140, 90, 610, 385, r=18, fill=WHITE, outline=BORDER, width=2.5, shadow=True, shadow_alpha=18)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(140), S(90), S(750), S(142)], radius=S(14), fill=KEY)
    d.rectangle([S(140), S(122), S(750), S(142)], fill=KEY)
    for k in range(3):
        d.ellipse([S(172 + k * 24), S(109), S(186 + k * 24), S(123)], fill=KEY_PALE)

    bars = [85, 130, 115, 175, 215, 240]
    for i, bh in enumerate(bars):
        bx = 195 + i * 78
        c = KEY if i >= 4 else (KEY_MID if i >= 2 else KEY_SOFT)
        d.rounded_rectangle([S(bx), S(430 - bh), S(bx + 44), S(430)], radius=S(5), fill=c)
    pts = [(S(217 + i * 78), S(402 - bh)) for i, bh in enumerate(bars)]
    d.line(pts, fill=KEY_DEEP, width=S(4.5), joint="curve")
    for idx, (px, py) in enumerate(pts):
        dot_col = ACCENT if idx == len(pts) - 1 else KEY_DEEP
        d.ellipse([px - S(8), py - S(8), px + S(8), py + S(8)], fill=WHITE, outline=dot_col, width=S(3.5))

    # 右上：説明責任・監査証跡シールドカード
    draw_card(img, 795, 125, 315, 310, r=18, fill=SURFACE, outline=KEY_SOFT, width=2.5, shadow=False)
    d = ImageDraw.Draw(img)
    draw_shield(d, 952, 265, 165, 195, fill=KEY, outline=WHITE, width=4)
    draw_check(d, 952, 265, 76, color=WHITE, width=10)

    # 下段左：協働する2人の担当者
    draw_card(img, 115, 520, 445, 290, r=18, fill=SURFACE, outline=BORDER, width=2.2, shadow=False)
    d = ImageDraw.Draw(img)
    draw_person_bust(d, 255, 635, scale=1.05, shirt=KEY_DEEP, tie=KEY_PALE, hair_style="short")
    draw_person_bust(d, 425, 635, scale=1.05, shirt=KEY_MID, tie=WHITE, hair_style="bob")

    # 下段右：ナレッジ資産化カード
    draw_card(img, 605, 520, 480, 290, r=18, fill=WHITE, outline=BORDER, width=2.2, shadow=False)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(665), S(590), S(820), S(755)], radius=S(8), fill=SURFACE, outline=KEY, width=S(3))
    d.rounded_rectangle([S(820), S(590), S(975), S(755)], radius=S(8), fill=SURFACE_2, outline=KEY_MID, width=S(3))
    for i in range(4):
        d.rounded_rectangle([S(690), S(620 + i * 28), S(795), S(632 + i * 28)], radius=S(4), fill=KEY_SOFT)
        d.rounded_rectangle([S(845), S(620 + i * 28), S(950), S(632 + i * 28)], radius=S(4), fill=KEY_PALE)
    draw_sparkle(d, 1020, 585, 26, color=KEY)
    draw_sparkle(d, 990, 545, 14, color=KEY_MID)

    finish_canvas(img, W, H, ASSETS_DIR / "05_benefits_value.png")


# ==============================================================================
# 6. 辞書カスタマイズオプション（5種アイコン集約・1000x1000）
# ==============================================================================
def draw_dict_badge(img: Image.Image, cx: float, cy: float, r: float, kind: str, color) -> None:
    add_drop_shadow_rrect(img, cx - r, cy - r, r * 2, r * 2, r=r, dy=6, blur=12, alpha=18)
    d = ImageDraw.Draw(img)
    d.ellipse([S(cx - r), S(cy - r), S(cx + r), S(cy + r)], fill=WHITE, outline=color, width=S(4.5))
    d.ellipse([S(cx - r + 10), S(cy - r + 10), S(cx + r - 10), S(cy + r - 10)], fill=SURFACE)

    if kind == "pin":
        pr = r * 0.36
        d.ellipse([S(cx - pr), S(cy - pr * 1.25), S(cx + pr), S(cy + pr * 0.75)], fill=color)
        d.polygon([(S(cx - pr * 0.85), S(cy + pr * 0.15)), (S(cx + pr * 0.85), S(cy + pr * 0.15)), (S(cx), S(cy + pr * 1.38))], fill=color)
        d.ellipse([S(cx - pr * 0.42), S(cy - pr * 0.67), S(cx + pr * 0.42), S(cy + pr * 0.17)], fill=WHITE)
    elif kind == "train":
        tw, th = r * 0.72, r * 0.84
        d.rounded_rectangle([S(cx - tw / 2), S(cy - th / 2), S(cx + tw / 2), S(cy + th * 0.34)], radius=S(10), fill=color)
        d.rounded_rectangle([S(cx - tw * 0.36), S(cy - th * 0.34), S(cx + tw * 0.36), S(cy - th * 0.02)], radius=S(4), fill=WHITE)
        d.ellipse([S(cx - tw * 0.28), S(cy + th * 0.10), S(cx - tw * 0.12), S(cy + th * 0.24)], fill=KEY_PALE)
        d.ellipse([S(cx + tw * 0.12), S(cy + th * 0.10), S(cx + tw * 0.28), S(cy + th * 0.24)], fill=KEY_PALE)
        d.line([(S(cx - tw * 0.32), S(cy + th * 0.36)), (S(cx - tw * 0.46), S(cy + th * 0.54))], fill=color, width=S(4.5))
        d.line([(S(cx + tw * 0.32), S(cy + th * 0.36)), (S(cx + tw * 0.46), S(cy + th * 0.54))], fill=color, width=S(4.5))
    elif kind == "company":
        d.rounded_rectangle([S(cx - 32), S(cy - 38), S(cx + 8), S(cy + 36)], radius=S(5), fill=color)
        d.rounded_rectangle([S(cx + 4), S(cy - 14), S(cx + 34), S(cy + 36)], radius=S(5), fill=KEY_MID)
        for row in range(3):
            for col in range(2):
                d.rectangle([S(cx - 24 + col * 14), S(cy - 26 + row * 18), S(cx - 16 + col * 14), S(cy - 16 + row * 18)], fill=WHITE)
        for row in range(2):
            d.rectangle([S(cx + 14), S(cy - 2 + row * 18), S(cx + 24), S(cy + 8 + row * 18)], fill=WHITE)
    elif kind == "hospital":
        d.rounded_rectangle([S(cx - 34), S(cy - 28), S(cx + 34), S(cy + 34)], radius=S(8), fill=color)
        d.rounded_rectangle([S(cx - 10), S(cy - 16), S(cx + 10), S(cy + 22)], radius=S(3), fill=WHITE)
        d.rounded_rectangle([S(cx - 20), S(cy - 6), S(cx + 20), S(cy + 12)], radius=S(3), fill=WHITE)
    elif kind == "school":
        d.polygon([(S(cx), S(cy - 34)), (S(cx + 46), S(cy - 10)), (S(cx), S(cy + 14)), (S(cx - 46), S(cy - 10))], fill=color)
        d.pieslice([S(cx - 28), S(cy - 6), S(cx + 28), S(cy + 36)], start=0, end=180, fill=KEY_DEEP)
        d.line([(S(cx + 38), S(cy - 8)), (S(cx + 38), S(cy + 24))], fill=KEY_MID, width=S(4))
        d.ellipse([S(cx + 33), S(cy + 20), S(cx + 43), S(cy + 30)], fill=KEY_MID)


def gen_06_dict_custom() -> None:
    W, H = 1000, 1000
    img = new_canvas(W, H, WHITE)
    cx, cy = 500, 500
    add_soft_glow(img, cx, cy, 340, 340, (231, 240, 236), alpha=180, blur=55)

    d = ImageDraw.Draw(img)
    orbit_r = 325
    d.ellipse([S(cx - orbit_r), S(cy - orbit_r), S(cx + orbit_r), S(cy + orbit_r)], outline=BORDER_STRONG, width=S(3))

    items = [
        (-90, "pin", KEY),
        (-18, "train", KEY_MID),
        (54, "company", KEY),
        (126, "hospital", KEY_MID),
        (198, "school", KEY),
    ]
    for deg, _, col in items:
        rad = math.radians(deg)
        bx = cx + orbit_r * math.cos(rad)
        by = cy + orbit_r * math.sin(rad)
        d.line([(S(cx), S(cy)), (S(bx), S(by))], fill=KEY_SOFT, width=S(5))

    # 中央コア
    add_drop_shadow_rrect(img, cx - 145, cy - 145, 290, 290, r=145, dy=10, blur=18, alpha=26)
    d = ImageDraw.Draw(img)
    d.ellipse([S(cx - 145), S(cy - 145), S(cx + 145), S(cy + 145)], fill=KEY_DEEP, outline=KEY_PALE, width=S(5))
    d.ellipse([S(cx - 122), S(cy - 122), S(cx + 122), S(cy + 122)], fill=KEY)
    d.rounded_rectangle([S(cx - 72), S(cy - 54), S(cx), S(cy + 58)], radius=S(8), fill=WHITE)
    d.rounded_rectangle([S(cx), S(cy - 54), S(cx + 72), S(cy + 58)], radius=S(8), fill=SURFACE)
    for i in range(4):
        d.rounded_rectangle([S(cx - 56), S(cy - 34 + i * 22), S(cx - 14), S(cy - 25 + i * 22)], radius=S(3), fill=KEY_SOFT)
        d.rounded_rectangle([S(cx + 14), S(cy - 34 + i * 22), S(cx + 56), S(cy - 25 + i * 22)], radius=S(3), fill=KEY_MID if i == 0 else BORDER)
    d.ellipse([S(cx + 56), S(cy + 56), S(cx + 126), S(cy + 126)], fill=KEY_MID, outline=WHITE, width=S(5))
    draw_check(d, cx + 91, cy + 91, 34, color=WHITE, width=6)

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
    add_soft_glow(img, 580, 440, 400, 290, (231, 240, 236), alpha=170, blur=55)

    sx, sy, sw, sh = draw_laptop(img, 520, 455, 580, frame_color=KEY_DEEP, screen_color=SURFACE, accent=KEY)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(sx + 18), S(sy + 18), S(sx + sw * 0.50), S(sy + sh - 18)], radius=S(10), fill=WHITE, outline=BORDER, width=S(2))
    draw_person_bust(d, sx + sw * 0.27, sy + sh * 0.44, scale=0.88, shirt=KEY_DEEP, tie=KEY_PALE, hair_style="short")
    d.ellipse([S(sx + 32), S(sy + 32), S(sx + 46), S(sy + 46)], fill=KEY_MID)

    d.rounded_rectangle([S(sx + sw * 0.54), S(sy + 18), S(sx + sw - 18), S(sy + sh - 18)], radius=S(10), fill=WHITE, outline=KEY_SOFT, width=S(2))
    d.rounded_rectangle([S(sx + sw * 0.58), S(sy + 34), S(sx + sw - 34), S(sy + 54)], radius=S(4), fill=KEY)
    for i in range(5):
        col = KEY_PALE if i in (1, 3) else BORDER
        d.rounded_rectangle([S(sx + sw * 0.58), S(sy + 72 + i * 32), S(sx + sw - (40 if i % 2 == 0 else 72)), S(sy + 86 + i * 32)], radius=S(4), fill=col)

    draw_doc_icon(img, 55, 145, 160, 200, accent=KEY_MID, line_colors=[KEY_PALE, BORDER, BORDER, BORDER])
    d = ImageDraw.Draw(img)
    draw_arrow_flat(d, 224, 245, 266, 265, color=KEY, shaft_w=7, head=18)

    draw_doc_icon(img, 880, 190, 210, 265, accent=KEY, line_colors=[KEY_PALE, BORDER, KEY_PALE, BORDER, BORDER], badge="check")
    d = ImageDraw.Draw(img)
    draw_arrow_flat(d, 805, 355, 868, 325, color=KEY, shaft_w=7, head=18)

    draw_card(img, 815, 515, 310, 255, r=18, fill=SURFACE, outline=BORDER, width=2.2, shadow=False)
    d = ImageDraw.Draw(img)
    draw_person_bust(d, 970, 612, scale=0.98, shirt=KEY, tie=WHITE, hair_style="bob")
    draw_sparkle(d, 865, 560, 18, color=KEY)
    draw_sparkle(d, 1082, 558, 14, color=KEY_MID)

    finish_canvas(img, W, H, ASSETS_DIR / "07_trial_support.png")


# ==============================================================================
# 8〜10. P3 目的3カード用イラスト（各 720x240・3:1横長）
# ==============================================================================
def gen_08_purpose_security() -> None:
    W, H = 720, 240
    img = new_canvas(W, H, SURFACE)
    d = ImageDraw.Draw(img)
    # 独立端末＋大型シールド＋通信遮断マーク
    draw_shield(d, 360, 122, 165, 190, fill=WHITE, outline=KEY, width=3.5)
    sx, sy, sw, sh = draw_laptop(img, 360, 134, 118, frame_color=KEY_DEEP, screen_color=SURFACE, accent=KEY)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(sx + 8), S(sy + 8), S(sx + sw - 8), S(sy + 18)], radius=S(2), fill=KEY)
    d.rounded_rectangle([S(sx + 8), S(sy + 24), S(sx + sw * 0.65), S(sy + 31)], radius=S(2), fill=KEY_SOFT)
    # 左右の隔離ドットライン
    d.line([(S(105), S(120)), (S(230), S(120))], fill=BORDER_STRONG, width=S(3))
    d.line([(S(490), S(120)), (S(615), S(120))], fill=BORDER_STRONG, width=S(3))
    # 左にWi-Fi遮断（赤1点）、右に安全チェック（深緑）
    draw_wifi_off(d, 170, 120, 32)
    d.ellipse([S(518), S(88), S(582), S(152)], fill=KEY, outline=WHITE, width=S(3))
    draw_check(d, 550, 120, 30, color=WHITE, width=5)
    finish_canvas(img, W, H, ASSETS_DIR / "08_purpose_security.png")


def gen_09_purpose_ai() -> None:
    W, H = 720, 240
    img = new_canvas(W, H, SURFACE)
    # 左：安全確認済み文書
    draw_doc_icon(img, 110, 48, 118, 144, accent=KEY, line_colors=[KEY_PALE, BORDER, BORDER], badge="check")
    d = ImageDraw.Draw(img)
    draw_arrow_flat(d, 252, 120, 328, 120, color=KEY, shaft_w=6, head=18)
    # 中央：最新クラウドAI
    draw_cloud(d, 435, 112, 165, 108, fill=WHITE, outline=KEY, width=3.5)
    draw_sparkle(d, 412, 108, 20, color=KEY)
    draw_sparkle(d, 464, 92, 12, color=KEY_MID)
    # 右：出力インサイトミニグラフ
    draw_card(img, 540, 56, 118, 128, r=10, fill=WHITE, outline=KEY_SOFT, width=2, shadow=False)
    d = ImageDraw.Draw(img)
    for i, bh in enumerate([30, 52, 76]):
        bx = 562 + i * 28
        d.rounded_rectangle([S(bx), S(162 - bh), S(bx + 18), S(162)], radius=S(3), fill=KEY if i == 2 else KEY_SOFT)
    finish_canvas(img, W, H, ASSETS_DIR / "09_purpose_ai.png")


def gen_10_purpose_cost() -> None:
    W, H = 720, 240
    img = new_canvas(W, H, SURFACE)
    d = ImageDraw.Draw(img)
    # 左：専用1台で完結するコンパクト構成
    sx, sy, sw, sh = draw_laptop(img, 245, 132, 155, frame_color=KEY_DEEP, screen_color=WHITE, accent=KEY)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(sx + 10), S(sy + 10), S(sx + sw - 10), S(sy + 22)], radius=S(3), fill=KEY)
    d.rounded_rectangle([S(sx + 10), S(sy + 30), S(sx + sw * 0.62), S(sy + 40)], radius=S(3), fill=KEY_SOFT)
    # 右：右肩下がりのコスト負担軽減グラフ（3本バー：高→中→低［深緑強調］）
    draw_card(img, 395, 36, 235, 168, r=12, fill=WHITE, outline=BORDER, width=2, shadow=False)
    d = ImageDraw.Draw(img)
    bars = [(115, BORDER_STRONG), (78, KEY_SOFT), (38, KEY)]
    for i, (bh, col) in enumerate(bars):
        bx = 435 + i * 62
        d.rounded_rectangle([S(bx), S(182 - bh), S(bx + 36), S(182)], radius=S(4), fill=col)
    # 下降ガイドライン＋最終チェック
    d.line([(S(453), S(62)), (S(577), S(128))], fill=KEY, width=S(3.5))
    d.ellipse([S(560), S(112), S(594), S(146)], fill=KEY, outline=WHITE, width=S(3))
    draw_check(d, 577, 129, 16, color=WHITE, width=3.2)
    finish_canvas(img, W, H, ASSETS_DIR / "10_purpose_cost.png")


# ==============================================================================
# 11. P10 多様な業務文書の集約イラスト（840x740）
# ==============================================================================
def gen_11_usecase_hub() -> None:
    W, H = 840, 740
    img = new_canvas(W, H, WHITE)
    add_soft_glow(img, 420, 390, 260, 240, (231, 240, 236), alpha=170, blur=48)
    d = ImageDraw.Draw(img)

    # 上段：5種の業務文書カード（弧状に配置）
    doc_coords = [(90, 72), (235, 42), (380, 30), (525, 42), (670, 72)]
    cx, cy = 420, 395
    for idx, (dx, dy) in enumerate(doc_coords):
        dcx, dcy = dx + 42, dy + 54
        d.line([(S(dcx), S(dcy + 46)), (S(cx), S(cy - 50))], fill=KEY_SOFT, width=S(3.5))
        draw_doc_icon(
            img,
            dx,
            dy,
            84,
            106,
            accent=KEY if idx % 2 == 0 else KEY_MID,
            line_colors=[KEY_PALE, BORDER, ACCENT_BORDER if idx == 2 else BORDER],
        )

    # 中央：AI CleanGate ゲートシールド＋モノグラム
    d = ImageDraw.Draw(img)
    draw_shield(d, cx, cy, 245, 278, fill=KEY, outline=KEY_DEEP, width=4)
    draw_shield(d, cx, cy, 206, 234, fill=KEY_DEEP, outline=KEY_PALE, width=2)
    draw_cg_monogram(d, cx, cy - 8, 120, reverse=True)

    # 下部出力：矢印 → 安全化済み分析レポートカード
    draw_arrow_flat(d, cx, 542, cx, 598, color=KEY, shaft_w=7, head=18)
    draw_card(img, 210, 608, 420, 102, r=12, fill=SURFACE, outline=KEY, width=2.5, shadow=False)
    d = ImageDraw.Draw(img)
    d.ellipse([S(236), S(635), S(284), S(683)], fill=KEY)
    draw_check(d, 260, 659, 24, color=WHITE, width=4.5)
    for i in range(3):
        lw = 240 if i == 0 else (280 if i == 1 else 190)
        d.rounded_rectangle([S(306), S(630 + i * 24), S(306 + lw), S(642 + i * 24)], radius=S(4), fill=KEY if i == 0 else KEY_SOFT)

    finish_canvas(img, W, H, ASSETS_DIR / "11_usecase_hub.png")


# ==============================================================================
# 12〜14. P11 3モデルラインナップ端末図解（各 720x300・2.4:1横長）
# ==============================================================================
def _draw_speed_bars(draw: ImageDraw.ImageDraw, x: float, y: float, active_count: int, total: int = 3, accent_last: bool = False) -> None:
    for i in range(total):
        bh = 22 + i * 16
        bx = x + i * 24
        by = y - bh
        if i < active_count:
            col = ACCENT if (accent_last and i == active_count - 1) else KEY
        else:
            col = BORDER
        draw.rounded_rectangle([S(bx), S(by), S(bx + 16), S(y)], radius=S(3), fill=col)


def gen_12_model_entry() -> None:
    W, H = 720, 300
    img = new_canvas(W, H, SURFACE)
    sx, sy, sw, sh = draw_laptop(img, 300, 165, 225, frame_color=MUTED, screen_color=WHITE, accent=KEY_MID)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(sx + 12), S(sy + 12), S(sx + sw - 12), S(sy + 26)], radius=S(3), fill=KEY_MID)
    d.rounded_rectangle([S(sx + 12), S(sy + 36), S(sx + sw * 0.65), S(sy + 46)], radius=S(3), fill=BORDER)
    d.rounded_rectangle([S(sx + 12), S(sy + 54), S(sx + sw * 0.48), S(sy + 64)], radius=S(3), fill=BORDER)
    # 右：速度インジケータ（1/3）＋単体文書
    draw_card(img, 470, 72, 165, 156, r=12, fill=WHITE, outline=BORDER, width=2, shadow=False)
    d = ImageDraw.Draw(img)
    _draw_speed_bars(d, 518, 178, 1, 3)
    d.ellipse([S(594), S(90), S(620), S(116)], fill=KEY_MID)
    draw_check(d, 607, 103, 12, color=WHITE, width=2.8)
    finish_canvas(img, W, H, ASSETS_DIR / "12_model_entry.png")


def gen_13_model_mid() -> None:
    W, H = 720, 300
    img = new_canvas(W, H, SURFACE_2)
    sx, sy, sw, sh = draw_laptop(img, 290, 165, 240, frame_color=KEY_DEEP, screen_color=WHITE, accent=KEY)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(sx + 12), S(sy + 12), S(sx + sw - 12), S(sy + 26)], radius=S(3), fill=KEY)
    # 画面内の高速並列チェック表現
    d.rounded_rectangle([S(sx + 12), S(sy + 36), S(sx + sw * 0.45), S(sy + sh - 14)], radius=S(3), fill=SURFACE, outline=BORDER, width=S(1.5))
    d.rounded_rectangle([S(sx + sw * 0.53), S(sy + 36), S(sx + sw - 12), S(sy + sh - 14)], radius=S(3), fill=SURFACE_2, outline=KEY_SOFT, width=S(1.5))
    d.rounded_rectangle([S(sx + 18), S(sy + 48), S(sx + sw * 0.38), S(sy + 56)], radius=S(2), fill=ACCENT_BORDER)
    d.rounded_rectangle([S(sx + sw * 0.59), S(sy + 48), S(sx + sw - 20), S(sy + 56)], radius=S(2), fill=KEY)
    # 右：速度インジケータ（2/3＋専用アクセラレータチップアイコン）
    draw_card(img, 465, 62, 178, 176, r=12, fill=WHITE, outline=KEY, width=2.5, shadow=False)
    d = ImageDraw.Draw(img)
    _draw_speed_bars(d, 518, 194, 2, 3)
    # 推奨の1点スクエア（ブランドモチーフ統一）
    d.rounded_rectangle([S(602), S(78), S(626), S(102)], radius=S(4), fill=ACCENT)
    # チップ線表現
    d.rounded_rectangle([S(486), S(80), S(524), S(118)], radius=S(5), fill=KEY)
    d.rounded_rectangle([S(496), S(90), S(514), S(108)], radius=S(2), fill=KEY_PALE)
    finish_canvas(img, W, H, ASSETS_DIR / "13_model_mid.png")


def gen_14_model_high() -> None:
    W, H = 720, 300
    img = new_canvas(W, H, SURFACE)
    d = ImageDraw.Draw(img)
    # 据置型ワークステーションタワー＋モニター
    # タワー筐体
    draw_card(img, 140, 48, 118, 206, r=10, fill=KEY_DEEP, outline=KEY, width=2.5, shadow=True, shadow_alpha=18)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(158), S(72), S(240), S(86)], radius=S(3), fill=KEY_MID)
    d.rounded_rectangle([S(158), S(98), S(240), S(110)], radius=S(3), fill=KEY_MID)
    for k in range(4):
        d.line([(S(158), S(148 + k * 16)), (S(240), S(148 + k * 16))], fill=KEY_SOFT, width=S(3))
    d.ellipse([S(222), S(222), S(238), S(238)], fill=KEY_PALE)
    # 隣接モニター
    draw_card(img, 282, 76, 176, 126, r=8, fill=TEXT, outline=None, width=0, shadow=False)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(292), S(86), S(448), S(190)], radius=S(4), fill=WHITE)
    d.rounded_rectangle([S(302), S(96), S(438), S(110)], radius=S(2), fill=KEY)
    for row in range(3):
        d.rounded_rectangle([S(302), S(122 + row * 20), S(420), S(132 + row * 20)], radius=S(2), fill=KEY_SOFT if row == 0 else BORDER)
    d.rectangle([S(358), S(202), S(382), S(236)], fill=BORDER_STRONG)
    d.rounded_rectangle([S(326), S(234), S(414), S(246)], radius=S(4), fill=MUTED)
    # 右：フルパワー速度インジケータ（3/3）
    draw_card(img, 486, 72, 165, 156, r=12, fill=WHITE, outline=BORDER, width=2, shadow=False)
    d = ImageDraw.Draw(img)
    _draw_speed_bars(d, 534, 178, 3, 3)
    d.ellipse([S(610), S(90), S(636), S(116)], fill=KEY)
    draw_check(d, 623, 103, 12, color=WHITE, width=2.8)
    finish_canvas(img, W, H, ASSETS_DIR / "14_model_high.png")


# ==============================================================================
# 15〜16. P17 保守オプション2種イラスト（各 1080x220・横長3ステップ図）
# ==============================================================================
def gen_15_maint_backup() -> None:
    W, H = 1080, 220
    img = new_canvas(W, H, SURFACE)
    d = ImageDraw.Draw(img)

    # 左：故障端末（赤×注意）
    draw_card(img, 48, 28, 250, 164, r=12, fill=WHITE, outline=ACCENT_BORDER, width=2, shadow=False)
    draw_laptop(img, 173, 124, 126, frame_color=MUTED, screen_color=ACCENT_SOFT, accent=ACCENT)
    d = ImageDraw.Draw(img)
    d.ellipse([S(214), S(44), S(254), S(84)], fill=ACCENT, outline=WHITE, width=S(3))
    draw_cross(d, 234, 64, 20, color=WHITE, width=3.8)

    draw_arrow_flat(d, 316, 110, 396, 110, color=KEY, shaft_w=6, head=18)

    # 中央：代替機納品（深緑PC＋チェック）
    draw_card(img, 414, 28, 250, 164, r=12, fill=WHITE, outline=KEY, width=2.5, shadow=False)
    draw_laptop(img, 539, 124, 126, frame_color=KEY_DEEP, screen_color=SURFACE_2, accent=KEY)
    d = ImageDraw.Draw(img)
    d.ellipse([S(580), S(44), S(620), S(84)], fill=KEY, outline=WHITE, width=S(3))
    draw_check(d, 600, 64, 20, color=WHITE, width=3.8)

    draw_arrow_flat(d, 682, 110, 762, 110, color=KEY, shaft_w=6, head=18)

    # 右：返却時の暗号鍵破棄＆完全初期化シールド
    draw_card(img, 780, 28, 250, 164, r=12, fill=WHITE, outline=KEY_SOFT, width=2, shadow=False)
    d = ImageDraw.Draw(img)
    draw_shield(d, 905, 112, 108, 126, fill=KEY, outline=KEY_DEEP, width=2.5)
    draw_check(d, 905, 112, 46, color=WHITE, width=6.5)

    finish_canvas(img, W, H, ASSETS_DIR / "15_maint_backup.png")


def gen_16_maint_usb() -> None:
    W, H = 1080, 220
    img = new_canvas(W, H, SURFACE)
    d = ImageDraw.Draw(img)

    # 左：更新辞書データ作成
    draw_card(img, 48, 28, 250, 164, r=12, fill=WHITE, outline=BORDER, width=2, shadow=False)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(116), S(56), S(173), S(162)], radius=S(6), fill=KEY)
    d.rounded_rectangle([S(173), S(56), S(230), S(162)], radius=S(6), fill=SURFACE_2, outline=KEY, width=S(2.5))
    for i in range(3):
        d.rounded_rectangle([S(184), S(76 + i * 24), S(220), S(86 + i * 24)], radius=S(3), fill=KEY_MID if i == 0 else KEY_SOFT)

    draw_arrow_flat(d, 316, 110, 396, 110, color=KEY, shaft_w=6, head=18)

    # 中央：専用暗号化USB送付
    draw_card(img, 414, 28, 250, 164, r=12, fill=WHITE, outline=KEY, width=2.5, shadow=False)
    draw_usb_stick(img, 534, 110, scale=1.75)

    draw_arrow_flat(d, 682, 110, 762, 110, color=KEY, shaft_w=6, head=18)

    # 右：画面ワンクリック取込完了
    draw_card(img, 780, 28, 250, 164, r=12, fill=WHITE, outline=KEY_SOFT, width=2, shadow=False)
    sx, sy, sw, sh = draw_laptop(img, 905, 124, 126, frame_color=KEY_DEEP, screen_color=WHITE, accent=KEY)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(sx + 8), S(sy + 8), S(sx + sw - 8), S(sy + 18)], radius=S(2), fill=KEY)
    d.ellipse([S(946), S(44), S(986), S(84)], fill=KEY, outline=WHITE, width=S(3))
    draw_check(d, 966, 64, 20, color=WHITE, width=3.8)

    finish_canvas(img, W, H, ASSETS_DIR / "16_maint_usb.png")


# ==============================================================================
# 17. P18 オンライン個別研修イラスト（840x340）
# ==============================================================================
def gen_17_training_online() -> None:
    W, H = 840, 340
    img = new_canvas(W, H, SURFACE)
    sx, sy, sw, sh = draw_laptop(img, 360, 190, 360, frame_color=KEY_DEEP, screen_color=WHITE, accent=KEY)
    d = ImageDraw.Draw(img)
    # 画面左：講師ビデオ
    d.rounded_rectangle([S(sx + 12), S(sy + 12), S(sx + sw * 0.44), S(sy + sh - 12)], radius=S(6), fill=SURFACE, outline=BORDER, width=S(1.5))
    draw_person_bust(d, sx + sw * 0.23, sy + sh * 0.46, scale=0.58, shirt=KEY, tie=KEY_PALE, hair_style="short")
    # 画面右：規程＆ワークフロー共有
    d.rounded_rectangle([S(sx + sw * 0.48), S(sy + 12), S(sx + sw - 12), S(sy + sh - 12)], radius=S(6), fill=SURFACE_2, outline=KEY_SOFT, width=S(1.5))
    d.rounded_rectangle([S(sx + sw * 0.52), S(sy + 22), S(sx + sw - 22), S(sy + 36)], radius=S(3), fill=KEY)
    for i in range(4):
        d.rounded_rectangle([S(sx + sw * 0.52), S(sy + 48 + i * 24), S(sx + sw - (26 if i % 2 == 0 else 48)), S(sy + 58 + i * 24)], radius=S(3), fill=KEY_SOFT if i == 0 else BORDER_STRONG)

    # 右側：規程チェックリストカード
    draw_card(img, 588, 56, 200, 228, r=12, fill=WHITE, outline=KEY, width=2.2, shadow=False)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(610), S(78), S(766), S(96)], radius=S(4), fill=KEY)
    for i in range(3):
        ry = 120 + i * 48
        d.ellipse([S(612), S(ry), S(640), S(ry + 28)], fill=KEY_MID)
        draw_check(d, 626, ry + 14, 14, color=WHITE, width=3)
        d.rounded_rectangle([S(654), S(ry + 6), S(764 if i != 2 else 736), S(ry + 20)], radius=S(3), fill=BORDER_STRONG)

    finish_canvas(img, W, H, ASSETS_DIR / "17_training_online.png")


# ==============================================================================
# 18. P20 架空データ変換イラスト（740x440・CUD対応 × / ○ 明示）
# ==============================================================================
def _draw_dashed_rect(draw: ImageDraw.ImageDraw, x: float, y: float, w: float, h: float, color, width: float = 3.5, dash: float = 14, gap: float = 10) -> None:
    """CUD対応（実線／破線の明確な区別）のための破線枠を描画."""
    edges = [
        (x, y, x + w, y),
        (x + w, y, x + w, y + h),
        (x + w, y + h, x, y + h),
        (x, y + h, x, y),
    ]
    for x1, y1, x2, y2 in edges:
        dist = math.hypot(x2 - x1, y2 - y1)
        ux, uy = (x2 - x1) / dist, (y2 - y1) / dist
        pos = 0.0
        while pos < dist:
            end = min(pos + dash, dist)
            draw.line(
                [(S(x1 + ux * pos), S(y1 + uy * pos)), (S(x1 + ux * end), S(y1 + uy * end))],
                fill=color,
                width=S(width),
            )
            pos += dash + gap


def gen_18_trial_dummy() -> None:
    W, H = 740, 440
    img = new_canvas(W, H, WHITE)
    d = ImageDraw.Draw(img)

    # 左パネル：実データ送付NG（赤×・破線枠：CUD実線/破線対比）
    draw_card(img, 36, 48, 268, 344, r=8, fill=ACCENT_SOFT, outline=None, width=0, shadow=False)
    d = ImageDraw.Draw(img)
    _draw_dashed_rect(d, 36, 48, 268, 344, color=ACCENT, width=3.5, dash=14, gap=10)
    draw_doc_icon(img, 96, 108, 148, 186, accent=ACCENT, line_colors=[ACCENT_BORDER, ACCENT_BORDER, BORDER, BORDER], badge="cross")
    d = ImageDraw.Draw(img)
    # 下部明示×バッジ
    d.ellipse([S(142), S(312), S(198), S(368)], fill=ACCENT, outline=WHITE, width=S(3))
    draw_cross(d, 170, 340, 26, color=WHITE, width=5)

    # 中央矢印
    draw_arrow_flat(d, 326, 220, 412, 220, color=KEY, shaft_w=8, head=22)

    # 右パネル：架空サンプル10ファイル OK（深緑○・実線枠）
    draw_card(img, 434, 48, 268, 344, r=14, fill=SURFACE, outline=KEY, width=3, shadow=False)
    draw_doc_icon(img, 476, 92, 134, 172, accent=KEY_SOFT, line_colors=[BORDER, BORDER, BORDER])
    draw_doc_icon(img, 504, 114, 146, 184, accent=KEY, line_colors=[KEY_PALE, BORDER, KEY_PALE, BORDER], badge="check")
    d = ImageDraw.Draw(img)
    # 下部明示○バッジ（CUD対応：色＋形状の二重伝達）
    d.ellipse([S(540), S(312), S(596), S(368)], fill=KEY, outline=WHITE, width=S(3))
    d.ellipse([S(554), S(326), S(582), S(354)], outline=WHITE, width=S(5))

    finish_canvas(img, W, H, ASSETS_DIR / "18_trial_dummy.png")


def main(argv: list[str] | None = None) -> None:
    global ASSETS_DIR
    generators = {
        "01": gen_01_cover,
        "02": gen_02_dilemma,
        "03": gen_03_architecture,
        "04": gen_04_security_3step,
        "05": gen_05_benefits,
        "06": gen_06_dict_custom,
        "07": gen_07_trial_support,
        "08": gen_08_purpose_security,
        "09": gen_09_purpose_ai,
        "10": gen_10_purpose_cost,
        "11": gen_11_usecase_hub,
        "12": gen_12_model_entry,
        "13": gen_13_model_mid,
        "14": gen_14_model_high,
        "15": gen_15_maint_backup,
        "16": gen_16_maint_usb,
        "17": gen_17_training_online,
        "18": gen_18_trial_dummy,
    }
    parser = argparse.ArgumentParser(description="AI CleanGate 営業提案資料向け PNG 図版生成ツール")
    parser.add_argument("--out-dir", type=Path, default=_DEFAULT_ASSETS_DIR, help="出力先ディレクトリ")
    parser.add_argument(
        "--only",
        nargs="+",
        choices=sorted(generators.keys()),
        default=None,
        help="再生成する図版番号を指定（例: --only 01 18）",
    )
    args = parser.parse_args(argv)
    prev_assets_dir = ASSETS_DIR
    ASSETS_DIR = args.out_dir
    try:
        ASSETS_DIR.mkdir(parents=True, exist_ok=True)
        selected = args.only if args.only else sorted(generators.keys())
        for key in selected:
            generators[key]()
        print(f"Generated {len(selected)} visual assets in: {ASSETS_DIR}")
    finally:
        ASSETS_DIR = prev_assets_dir


if __name__ == "__main__":
    main()
