"""AI CleanGate 営業資料・図版生成スクリプト共通テーマ定義（SSOT）.

assets/brand/BRAND_GUIDELINES.md に準拠するブランドカラー・タイポグラフィ・
パス定義を一元管理し、build_sales_deck.py と generate_deck_assets.py の
カラー・設定ドリフトを構造的に防止する（標準ライブラリのみでインポート可能）。
"""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = PROJECT_ROOT / "docs"
OUTPUT_PATH = DOCS_DIR / "AI_CleanGate_営業提案資料.pptx"
ASSETS_DIR = DOCS_DIR / "assets"
BRAND_DIR = PROJECT_ROOT / "assets" / "brand"
SCREENSHOT_DIR = PROJECT_ROOT / "screen-shot"

# 新ブランド VI カラーパレット（正本: assets/brand/BRAND_GUIDELINES.md）
BRAND_HEX: dict[str, str] = {
    "BASE": "#FFFFFF",
    "SURFACE": "#F2F6F4",
    "SURFACE_2": "#E7F0EC",
    "BORDER": "#D5E0DC",
    "BORDER_STRONG": "#B5C9C1",
    "KEY": "#125440",
    "KEY_DEEP": "#0B382B",
    "KEY_CARD": "#19664F",
    "KEY_MID": "#1F6E56",
    "KEY_SOFT": "#9EC2B5",
    "KEY_PALE": "#D5E8E0",
    "KEY_LINE": "#2B705A",
    "ACCENT": "#D93848",
    "ACCENT_SOFT": "#FBEAEC",
    "ACCENT_BORDER": "#F0B5BC",
    "TEXT": "#16231F",
    "MUTED": "#4E5F59",
    "SKIN": "#F4D3BF",
}

FONT_JP = "IBM Plex Sans JP"
FONT_WEIGHTS: dict[str, tuple[str, bool]] = {
    "regular": ("IBM Plex Sans JP", False),
    "medium": ("IBM Plex Sans JP Medium", False),
    "semibold": ("IBM Plex Sans JP SemiBold", False),
    "bold": ("IBM Plex Sans JP", True),
}
MIN_FONT_PT = 14.0
TOTAL_SLIDES = 23


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    """#RRGGBB 形式のカラーコードを (R, G, B) タプルへ変換する."""
    raw = hex_color.strip().lstrip("#")
    if len(raw) != 6:
        raise ValueError(f"Expected 6-digit hex color, got {hex_color!r}")
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def hex_to_rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    """#RRGGBB 形式のカラーコードを (R, G, B, A) タプルへ変換する."""
    r, g, b = hex_to_rgb(hex_color)
    return (r, g, b, alpha)
