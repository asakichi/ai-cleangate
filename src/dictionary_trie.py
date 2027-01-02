"""地元辞書の定数・正規化ハッシュ・検証ロジック・Trie 最適化正規表現コンパイラ."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Iterable

from src.common import RECHECK_HONORIFIC_TERM_PATTERN, parse_sha256_sidecar_text

SQLITE_SUFFIXES = {".db", ".sqlite", ".sqlite3"}
VALID_SOURCES = ("vendor_master", "option_pack", "user_custom")
VALID_PACK_TYPES = ("vendor_master", "option_pack", "custom_import")

# 標準辞書カテゴリ定義（SSOT：UI 表示ラベルおよび予約キー保護の基準）
STANDARD_DICTIONARY_CATEGORY_LABELS: dict[str, str] = {
    "LOCAL_FACILITY": "施設名（病院・役所・駅など）",
    "LOCAL_ORG": "団体・企業名",
    "LOCAL_AREA": "地域名（市区町村・町名など）",
    "PERSON": "人名（氏名・通称・職員名など）",
    "LOCAL_PRODUCT": "商品名・サービス名",
    "LOCAL_PROJECT": "プロジェクト・案件名",
    "LOCAL_DEPT": "部署・チーム名",
    "LOCAL_OTHER": "その他（社内用語・固有語句）",
}
STANDARD_DICTIONARY_CATEGORY_KEYS: tuple[str, ...] = tuple(STANDARD_DICTIONARY_CATEGORY_LABELS.keys())
RESERVED_ENTITY_KEYS: frozenset[str] = frozenset(
    {
        *STANDARD_DICTIONARY_CATEGORY_KEYS,
        "JP_PHONE",
        "EMAIL_ADDRESS",
        "JP_POSTAL_CODE",
        "JP_ADDRESS",
        "JP_MY_NUMBER",
        "JP_DATE",
        "DATE_TIME",
        "LOCATION",
        "ORG",
        "ORGANIZATION",
        "PII",
        "ALL",
    }
)
CUSTOM_CATEGORY_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,23}$")
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
# 敬称チェック（src/common.py SSOT を再エクスポート）
RECHECK_HONORIFIC_TERM_RE = re.compile(RECHECK_HONORIFIC_TERM_PATTERN)
RECHECK_EXCLUSION_MIN_LEN = 2
RECHECK_EXCLUSION_MAX_LEN = 30
_NUMERIC_SYMBOL_ONLY_RE = re.compile(r"^[\d０-９\-ー−\s〒・.,/+()（）]+$")

# WCAG AA コントラスト比を満たすカスタム種類用パステルパレット (背景色, 文字色)
CUSTOM_CATEGORY_COLOR_PALETTE: tuple[tuple[str, str], ...] = (
    ("#FFE4E6", "#9F1239"),
    ("#FEF3C7", "#92400E"),
    ("#E0F2FE", "#075985"),
    ("#F3E8FF", "#6B21A8"),
    ("#D1FAE5", "#065F46"),
    ("#FFEDD5", "#9A3412"),
    ("#FAE8FF", "#86198F"),
    ("#ECFEFF", "#155E75"),
)

_CHARCLASS_ESCAPE = str.maketrans(
    {
        "\\": r"\\",
        "-": r"\-",
        "]": r"\]",
        "[": r"\[",
        "^": r"\^",
    }
)


@dataclass(frozen=True)
class CustomDictionaryCategory:
    """管理者が隠し機能で追加したカスタム辞書カテゴリ定義."""

    category_key: str
    display_label: str
    short_label: str
    bg_color: str
    fg_color: str
    is_active: bool
    created_by: str
    created_at: str
    updated_at: str

    def to_metadata_dict(self) -> dict[str, Any]:
        return {
            "category_key": self.category_key,
            "display_label": self.display_label,
            "short_label": self.short_label,
            "bg_color": self.bg_color,
            "fg_color": self.fg_color,
            "is_active": 1 if self.is_active else 0,
        }


@dataclass(frozen=True)
class PackImportResult:
    """更新辞書パック／カスタム辞書マージ取込の実行結果."""

    pack_id: str
    pack_name: str
    pack_type: str
    version: str
    file_sha256: str
    added_count: int
    updated_count: int
    skipped_count: int
    dictionary_sha256: str


def is_sqlite_path(path: Path) -> bool:
    """拡張子から SQLite 辞書 DB パスかを判定する."""
    return path.suffix.lower() in SQLITE_SUFFIXES


def compute_normalized_dictionary_sha256(pairs: Iterable[tuple[str, str]]) -> str:
    """有効な (category, term) 集合から決定論的な正規化 SHA-256 を算出する（audit_and_auth_spec.md §8.3）."""
    ordered = sorted({(str(cat), str(term)) for cat, term in pairs if str(cat) and str(term)})
    canonical = json.dumps(ordered, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_normalized_recheck_exclusions_sha256(terms: Iterable[str]) -> str:
    """有効な誤検出除外語句集合から決定論的な正規化 SHA-256 を算出する."""
    ordered = sorted({str(t).strip() for t in terms if str(t).strip()})
    canonical = json.dumps(ordered, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_recheck_exclusion_term(term: str) -> str:
    """敬称チェック誤検出の除外語句を検証して正規化済み文字列を返す."""
    raw = str(term or "")
    cleaned = raw.strip()
    if not cleaned or len(cleaned) < RECHECK_EXCLUSION_MIN_LEN or len(cleaned) > RECHECK_EXCLUSION_MAX_LEN:
        raise ValueError(
            f"誤検出の除外語句は {RECHECK_EXCLUSION_MIN_LEN}〜{RECHECK_EXCLUSION_MAX_LEN} 文字で入力してください。"
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("誤検出の除外語句に改行や制御文字は含められません。")
    if "@" in cleaned:
        raise ValueError("メールアドレス形式の語句は安全のため除外リストへ登録できません。")
    if _NUMERIC_SYMBOL_ONLY_RE.fullmatch(cleaned):
        raise ValueError("数字・記号のみの語句は安全のため除外リストへ登録できません。")
    if RECHECK_HONORIFIC_TERM_RE.fullmatch(cleaned) is None:
        sub_match = RECHECK_HONORIFIC_TERM_RE.search(cleaned)
        if sub_match is not None:
            raise ValueError(
                f"「{cleaned}」のうち敬称チェックで赤枠になる部分は「{sub_match.group(0)}」です。"
                f"確認画面の赤枠に表示された「{sub_match.group(0)}」を登録してください。"
            )
        raise ValueError(
            "敬称チェック（〜様・〜さん・〜氏・〜くん・〜ちゃん）で検出される形式の語句を入力してください"
            "（例：同様 / 仕様 / 模様）。"
        )
    return cleaned


def build_flat_regex(terms: Iterable[str]) -> re.Pattern[str]:
    """従来方式：長い語句優先で単純連結した正規表現をコンパイルする（ベンチマーク比較用）."""
    unique_terms = list(dict.fromkeys(str(t).strip() for t in terms if str(t).strip()))
    if not unique_terms:
        raise ValueError("terms must not be empty")
    ordered = sorted(unique_terms, key=len, reverse=True)
    return re.compile("|".join(re.escape(t) for t in ordered))


def _trie_node_to_regex(node: dict[str, Any]) -> str:
    """文字 Trie ノードを最長一致優先のコンパクトな正規表現文字列へ変換する."""
    prefix_chars: list[str] = []
    cur = node
    while len(cur) == 1 and "" not in cur:
        ch, nxt = next(iter(cur.items()))
        prefix_chars.append(re.escape(ch))
        cur = nxt

    prefix = "".join(prefix_chars)
    is_end = "" in cur
    children = [(ch, child) for ch, child in cur.items() if ch != ""]

    if not children:
        return prefix

    single_char_leaves: list[str] = []
    complex_branches: list[str] = []
    for ch, child in sorted(children, key=lambda kv: kv[0]):
        if len(child) == 1 and "" in child:
            single_char_leaves.append(ch)
        else:
            complex_branches.append(re.escape(ch) + _trie_node_to_regex(child))

    parts: list[str] = list(complex_branches)
    if len(single_char_leaves) == 1:
        parts.append(re.escape(single_char_leaves[0]))
    elif len(single_char_leaves) > 1:
        escaped_chars = "".join(ch.translate(_CHARCLASS_ESCAPE) for ch in single_char_leaves)
        parts.append(f"[{escaped_chars}]")

    if len(parts) == 1:
        body = parts[0]
        if is_end:
            if len(body) == 1 or (body.startswith("[") and body.endswith("]")) or (
                body.startswith("\\") and len(body) == 2
            ):
                return f"{prefix}{body}?"
            return f"{prefix}(?:{body})?"
        return f"{prefix}{body}"

    joined = "|".join(parts)
    if is_end:
        return f"{prefix}(?:{joined})?"
    return f"{prefix}(?:{joined})"


def build_trie_regex(terms: Iterable[str]) -> re.Pattern[str]:
    """純 Python Trie 最適化正規表現をコンパイルする（数千語規模でも高速・re.Pattern 完全互換）."""
    unique_terms = list(dict.fromkeys(str(t).strip() for t in terms if str(t).strip()))
    if not unique_terms:
        raise ValueError("terms must not be empty")

    root: dict[str, Any] = {}
    for term in unique_terms:
        node = root
        for ch in term:
            node = node.setdefault(ch, {})
        node[""] = True

    pattern_str = _trie_node_to_regex(root)
    return re.compile(pattern_str)


def parse_sidecar_sha256(sha_path: Path) -> str:
    """サイドカー .sha256 ファイルから正規化 SHA-256 ダイジェストを読み取る."""
    content = sha_path.read_text(encoding="utf-8")
    return parse_sha256_sidecar_text(content, source_name=str(sha_path))


def rows_to_csv_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """辞書明細行一覧を棚卸し CSV 出力用 6 カラム辞書一覧へ投影する."""
    return [
        {
            "category": r["category"],
            "term": r["term"],
            "source": r["source"],
            "is_active": r["is_active"],
            "added_by": r["added_by"],
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]
