"""地元固有表現・要注意語句辞書の一元管理（SQLite 2DB 分離対応・正規化ハッシュ・Trie 正規表現コンパイル）."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
import hashlib
import hmac
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterable, Sequence

from src.common import (
    JST,
    compute_bytes_sha256 as _sha256_bytes,
    connect_sqlite,
    now_jst_iso as _now_jst_iso,
    parse_sha256_sidecar_text,
    write_utf8_lf,
)
from src.config import CUSTOM_DICT_CATEGORIES_DEFAULT_MAX, LOCAL_DICT_PATH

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
_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
# 敬称チェック（src/rechecker.py の REMAINING_HONORIFIC_NAME）と同一の語句パターン（SSOT）
RECHECK_HONORIFIC_TERM_PATTERN = (
    r"[一-龥々]{1,5}(?:[ \u3000][一-龥々]{1,4})?[ \u3000]?(?:様|さん|氏|くん|ちゃん)"
)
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


def _is_sqlite_path(path: Path) -> bool:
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
    # 単一子ノードが連続し途中に終端がない場合は反復的に圧縮して再帰深さを抑える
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

    # 終端のみの単一文字子ノードは文字クラス [...] に集約して高速化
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
            # 貪欲 ? により長い子枝を先に試行し、一致しなければ prefix で確定する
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
        node[""] = True  # 終端マーカー

    pattern_str = _trie_node_to_regex(root)
    return re.compile(pattern_str)


def _parse_sidecar_sha256(sha_path: Path) -> str:
    content = sha_path.read_text(encoding="utf-8")
    return parse_sha256_sidecar_text(content, source_name=str(sha_path))


class LocalDictionary:
    """地元辞書（SQLite 永続 DB または後方互換 JSON）の読み書き・非破壊マージ・事前コンパイルを管理する."""

    def __init__(
        self,
        path: Path,
        *,
        seed_json_path: Path | None = LOCAL_DICT_PATH,
    ) -> None:
        self.path = Path(path)
        self.seed_json_path = Path(seed_json_path) if seed_json_path is not None else None
        self.is_sqlite: bool = _is_sqlite_path(self.path)
        self.description: str = ""
        self.categories: dict[str, list[str]] = {}
        self.custom_categories: dict[str, CustomDictionaryCategory] = {}
        self._compiled: dict[str, re.Pattern[str]] = {}
        self._dictionary_sha256: str = compute_normalized_dictionary_sha256(())
        self._recheck_exclusions: frozenset[str] = frozenset()
        self._recheck_exclusions_sha256: str = compute_normalized_recheck_exclusions_sha256(())

        if self.is_sqlite:
            self._init_sqlite()
        self.reload()

    def _connect(self) -> sqlite3.Connection:
        return connect_sqlite(self.path, timeout=5.0)

    def _init_sqlite(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS dictionary_terms (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL,
                    term TEXT NOT NULL,
                    source TEXT NOT NULL CHECK (source IN ('vendor_master', 'option_pack', 'user_custom')),
                    pack_id TEXT NOT NULL DEFAULT '',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    added_by TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(category, term)
                );

                CREATE INDEX IF NOT EXISTS idx_dict_active_cat ON dictionary_terms(is_active, category);
                CREATE INDEX IF NOT EXISTS idx_dict_source ON dictionary_terms(source);

                CREATE TABLE IF NOT EXISTS dictionary_packs (
                    pack_id TEXT PRIMARY KEY,
                    pack_name TEXT NOT NULL,
                    pack_type TEXT NOT NULL CHECK (pack_type IN ('vendor_master', 'option_pack', 'custom_import')),
                    version TEXT NOT NULL,
                    file_sha256 TEXT NOT NULL,
                    imported_by TEXT NOT NULL,
                    imported_at TEXT NOT NULL,
                    added_count INTEGER NOT NULL DEFAULT 0,
                    updated_count INTEGER NOT NULL DEFAULT 0,
                    skipped_count INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS dictionary_categories (
                    category_key TEXT PRIMARY KEY,
                    display_label TEXT NOT NULL,
                    short_label TEXT NOT NULL,
                    bg_color TEXT NOT NULL,
                    fg_color TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS recheck_exclusions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    term TEXT NOT NULL UNIQUE,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    added_by TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_recheck_excl_active ON recheck_exclusions(is_active);
                """
            )
            term_count = int(conn.execute("SELECT COUNT(*) FROM dictionary_terms").fetchone()[0])
            pack_count = int(conn.execute("SELECT COUNT(*) FROM dictionary_packs").fetchone()[0])
            if (
                term_count == 0
                and pack_count == 0
                and self.seed_json_path is not None
                and self.seed_json_path.is_file()
            ):
                self._migrate_from_seed_json(conn, self.seed_json_path)
            conn.commit()

    def _migrate_from_seed_json(self, conn: sqlite3.Connection, seed_path: Path) -> None:
        """初回起動時に既存 local_dictionary.json から initial_seed を非破壊マイグレーションする."""
        raw_bytes = seed_path.read_bytes()
        file_sha256 = _sha256_bytes(raw_bytes)
        data: dict[str, Any] = json.loads(raw_bytes.decode("utf-8"))
        self.description = str(data.get("description", ""))
        raw_cats = data.get("categories", {})

        now = _now_jst_iso()
        added = 0
        skipped = 0
        for cat, terms in raw_cats.items():
            cat_clean = str(cat).strip()
            if not cat_clean or not isinstance(terms, list):
                continue
            for raw_term in terms:
                term_clean = str(raw_term).strip()
                if not term_clean:
                    continue
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO dictionary_terms (
                        category, term, source, pack_id, is_active, added_by, note, created_at, updated_at
                    ) VALUES (?, ?, 'vendor_master', 'initial_seed', 1, 'SYSTEM', '', ?, ?)
                    """,
                    (cat_clean, term_clean, now, now),
                )
                if cur.rowcount > 0:
                    added += 1
                else:
                    skipped += 1

        conn.execute(
            """
            INSERT INTO dictionary_packs (
                pack_id, pack_name, pack_type, version, file_sha256,
                imported_by, imported_at, added_count, updated_count, skipped_count
            ) VALUES ('initial_seed', '初期地元辞書シード', 'vendor_master', 'initial', ?, 'SYSTEM', ?, ?, 0, ?)
            """,
            (file_sha256, now, added, skipped),
        )

    def _compile_categories(self, cleaned: dict[str, list[str]]) -> None:
        compiled: dict[str, re.Pattern[str]] = {}
        pairs: list[tuple[str, str]] = []
        for cat, terms in cleaned.items():
            if terms:
                compiled[cat] = build_trie_regex(terms)
                for t in terms:
                    pairs.append((cat, t))
        self.categories = cleaned
        self._compiled = compiled
        self._dictionary_sha256 = compute_normalized_dictionary_sha256(pairs)

    def reload(self) -> None:
        """有効辞書を読み込み、カテゴリ別 Trie 正規表現と正規化 SHA-256 をメモリへ事前構築する."""
        if self.is_sqlite:
            with closing(self._connect()) as conn:
                rows = conn.execute(
                    """
                    SELECT category, term
                    FROM dictionary_terms
                    WHERE is_active = 1
                    ORDER BY category ASC, id ASC
                    """
                ).fetchall()
                cat_rows = conn.execute(
                    """
                    SELECT category_key, display_label, short_label, bg_color, fg_color,
                           is_active, created_by, created_at, updated_at
                    FROM dictionary_categories
                    ORDER BY created_at ASC, category_key ASC
                    """
                ).fetchall()
                excl_rows = conn.execute(
                    """
                    SELECT term
                    FROM recheck_exclusions
                    WHERE is_active = 1
                    ORDER BY id ASC
                    """
                ).fetchall()

            cleaned: dict[str, list[str]] = {}
            for row in rows:
                cleaned.setdefault(str(row["category"]), []).append(str(row["term"]))
            self.custom_categories = {
                str(r["category_key"]): CustomDictionaryCategory(
                    category_key=str(r["category_key"]),
                    display_label=str(r["display_label"]),
                    short_label=str(r["short_label"]),
                    bg_color=str(r["bg_color"]),
                    fg_color=str(r["fg_color"]),
                    is_active=bool(int(r["is_active"])),
                    created_by=str(r["created_by"]),
                    created_at=str(r["created_at"]),
                    updated_at=str(r["updated_at"]),
                )
                for r in cat_rows
            }
            self._recheck_exclusions = frozenset(str(r["term"]) for r in excl_rows if str(r["term"]).strip())
            self._recheck_exclusions_sha256 = compute_normalized_recheck_exclusions_sha256(self._recheck_exclusions)
            if not self.description:
                self.description = "AI CleanGate 地元固有表現・要注意語句辞書（SQLite）"
            self._compile_categories(cleaned)
            return

        # 後方互換：レガシー JSON モード
        self.custom_categories = {}
        self._recheck_exclusions = frozenset()
        self._recheck_exclusions_sha256 = compute_normalized_recheck_exclusions_sha256(())
        if not self.path.exists():
            self.description = ""
            self._compile_categories({})
            return

        data: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))
        self.description = str(data.get("description", ""))
        raw_cats = data.get("categories", {})

        cleaned_json: dict[str, list[str]] = {}
        for cat, terms in raw_cats.items():
            if not isinstance(terms, list):
                continue
            unique_terms = list(dict.fromkeys(str(t).strip() for t in terms if str(t).strip()))
            cleaned_json[str(cat)] = unique_terms
        self._compile_categories(cleaned_json)

    @property
    def dictionary_sha256(self) -> str:
        """有効辞書集合の正規化 SHA-256 を返す."""
        return self._dictionary_sha256

    def compute_dictionary_sha256(self) -> str:
        """現在の有効辞書集合の正規化 SHA-256 を返す（reload と一貫）."""
        return self._dictionary_sha256

    def compiled_patterns(self) -> dict[str, re.Pattern[str]]:
        return self._compiled

    @property
    def recheck_exclusion_terms(self) -> frozenset[str]:
        """有効な敬称チェック誤検出の除外語句集合（完全一致判定用）を返す."""
        return self._recheck_exclusions

    @property
    def recheck_exclusions_sha256(self) -> str:
        """有効な誤検出除外語句集合の正規化 SHA-256 を返す."""
        return self._recheck_exclusions_sha256

    def add_recheck_exclusion(
        self,
        term: str,
        *,
        added_by: str = "SYSTEM",
        note: str = "",
    ) -> bool:
        """敬称チェックの誤検出除外語句を追加（または無効化済み語句を再有効化）して永続化する."""
        if not self.is_sqlite:
            raise RuntimeError("誤検出の除外リストは SQLite モードでのみ利用可能です。")

        cleaned = validate_recheck_exclusion_term(term)
        now = _now_jst_iso()
        with closing(self._connect()) as conn:
            existing = conn.execute(
                "SELECT id, is_active FROM recheck_exclusions WHERE term = ?",
                (cleaned,),
            ).fetchone()
            if existing is not None:
                if int(existing["is_active"]) == 1:
                    return False
                conn.execute(
                    """
                    UPDATE recheck_exclusions
                    SET is_active = 1,
                        added_by = ?,
                        note = CASE WHEN ? != '' THEN ? ELSE note END,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (added_by, note, note, now, int(existing["id"])),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO recheck_exclusions (
                        term, is_active, added_by, note, created_at, updated_at
                    ) VALUES (?, 1, ?, ?, ?, ?)
                    """,
                    (cleaned, added_by, note, now, now),
                )
            conn.commit()

        self.reload()
        return True

    def disable_recheck_exclusion(self, term: str, *, operator_id: str = "SYSTEM") -> bool:
        """敬称チェックの誤検出除外語句を論理無効化（is_active=0）する."""
        _ = operator_id
        if not self.is_sqlite:
            raise RuntimeError("誤検出の除外リストは SQLite モードでのみ利用可能です。")
        cleaned = str(term or "").strip()
        if not cleaned:
            return False

        now = _now_jst_iso()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                """
                UPDATE recheck_exclusions
                SET is_active = 0, updated_at = ?
                WHERE term = ? AND is_active = 1
                """,
                (now, cleaned),
            )
            changed = cur.rowcount > 0
            conn.commit()

        if changed:
            self.reload()
        return changed

    def enable_recheck_exclusion(self, term: str, *, operator_id: str = "SYSTEM") -> bool:
        """論理無効化された敬称チェックの誤検出除外語句を再有効化（is_active=1）する."""
        _ = operator_id
        if not self.is_sqlite:
            raise RuntimeError("誤検出の除外リストは SQLite モードでのみ利用可能です。")
        cleaned = str(term or "").strip()
        if not cleaned:
            return False

        now = _now_jst_iso()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                """
                UPDATE recheck_exclusions
                SET is_active = 1, updated_at = ?
                WHERE term = ? AND is_active = 0
                """,
                (now, cleaned),
            )
            changed = cur.rowcount > 0
            conn.commit()

        if changed:
            self.reload()
        return changed

    def list_recheck_exclusions(self, *, include_inactive: bool = False) -> list[dict[str, Any]]:
        """登録済みの誤検出除外語句明細一覧を返す."""
        if not self.is_sqlite:
            return []
        where_sql = "" if include_inactive else "WHERE is_active = 1"
        sql = f"""
            SELECT id, term, is_active, added_by, note, created_at, updated_at
            FROM recheck_exclusions
            {where_sql}
            ORDER BY term ASC
        """
        with closing(self._connect()) as conn:
            return [dict(r) for r in conn.execute(sql).fetchall()]

    def list_custom_categories(self, *, include_inactive: bool = False) -> list[CustomDictionaryCategory]:
        """登録済みカスタム辞書カテゴリ一覧を返す."""
        items = list(self.custom_categories.values())
        if include_inactive:
            return items
        return [c for c in items if c.is_active]

    def entity_style_map(self) -> dict[str, tuple[str, str, str]]:
        """カスタム辞書カテゴリ用のハイライト配色マップ {category_key: (bg, fg, short_label)} を返す."""
        return {
            key: (cat.bg_color, cat.fg_color, cat.short_label)
            for key, cat in self.custom_categories.items()
        }

    def next_custom_category_key(self) -> str:
        """未使用の自動採番カテゴリキー（CUSTOM_01, CUSTOM_02, ...）を返す."""
        used = set(self.custom_categories.keys()) | set(self.categories.keys()) | set(RESERVED_ENTITY_KEYS)
        idx = 1
        while True:
            cand = f"CUSTOM_{idx:02d}"
            if cand not in used:
                return cand
            idx += 1

    def add_custom_category(
        self,
        display_label: str,
        *,
        category_key: str = "",
        short_label: str = "",
        created_by: str = "SYSTEM",
        max_categories: int = CUSTOM_DICT_CATEGORIES_DEFAULT_MAX,
    ) -> CustomDictionaryCategory:
        """カスタム辞書カテゴリを追加して SQLite へ永続化する."""
        if not self.is_sqlite:
            raise RuntimeError("カスタム種類の追加は SQLite モードでのみ利用可能です。")

        label_clean = str(display_label or "").strip()
        if not label_clean or len(label_clean) > 30:
            raise ValueError("種類の名前は 1〜30 文字で入力してください。")

        existing_labels = {v.strip() for v in STANDARD_DICTIONARY_CATEGORY_LABELS.values()} | {
            c.display_label.strip() for c in self.custom_categories.values()
        }
        if label_clean in existing_labels:
            raise ValueError(f"種類の名前「{label_clean}」はすでに登録されています。")

        key_clean = str(category_key or "").strip().upper()
        if not key_clean:
            key_clean = self.next_custom_category_key()
        elif not CUSTOM_CATEGORY_KEY_RE.match(key_clean):
            raise ValueError("匿名化タグ名は英大文字で始まり、英大文字・数字・アンダースコア 2〜24 文字で入力してください。")

        if key_clean in RESERVED_ENTITY_KEYS:
            raise ValueError(f"匿名化タグ名「{key_clean}」は標準予約名のため使用できません。")

        if key_clean in self.custom_categories:
            existing_cat = self.custom_categories[key_clean]
            if existing_cat.is_active:
                raise ValueError(f"匿名化タグ名「{key_clean}」はすでに登録されています。")
            raise ValueError(
                f"匿名化タグ名「{key_clean}」は無効化済みとして存在します。「無効化済みの種類を元に戻す」から再有効化してください。"
            )

        active_count = sum(1 for c in self.custom_categories.values() if c.is_active)
        if active_count >= max(1, int(max_categories)):
            raise ValueError(f"追加できるカスタム種類の上限（{max_categories}種類）に達しています。")

        short_clean = str(short_label or "").strip()
        if not short_clean:
            short_clean = label_clean[:4]
        elif len(short_clean) > 6:
            raise ValueError("ハイライト短ラベルは 6 文字以内で入力してください。")

        bg_color, fg_color = CUSTOM_CATEGORY_COLOR_PALETTE[
            len(self.custom_categories) % len(CUSTOM_CATEGORY_COLOR_PALETTE)
        ]
        now = _now_jst_iso()
        with closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO dictionary_categories (
                    category_key, display_label, short_label, bg_color, fg_color,
                    is_active, created_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)
                """,
                (key_clean, label_clean, short_clean, bg_color, fg_color, created_by, now, now),
            )
            conn.commit()
        self.reload()
        return self.custom_categories[key_clean]

    def disable_custom_category(self, category_key: str) -> bool:
        """カスタム辞書カテゴリを論理無効化（is_active=0）する。標準カテゴリは拒否する."""
        if not self.is_sqlite:
            raise RuntimeError("カスタム種類の無効化は SQLite モードでのみ利用可能です。")
        key_clean = str(category_key or "").strip().upper()
        if key_clean in RESERVED_ENTITY_KEYS:
            raise ValueError("標準の種類は無効化できません。")
        now = _now_jst_iso()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                """
                UPDATE dictionary_categories
                SET is_active = 0, updated_at = ?
                WHERE category_key = ? AND is_active = 1
                """,
                (now, key_clean),
            )
            changed = cur.rowcount > 0
            conn.commit()
        if changed:
            self.reload()
        return changed

    def enable_custom_category(
        self,
        category_key: str,
        *,
        max_categories: int = CUSTOM_DICT_CATEGORIES_DEFAULT_MAX,
    ) -> bool:
        """論理無効化されたカスタム辞書カテゴリを再有効化（is_active=1）する."""
        if not self.is_sqlite:
            raise RuntimeError("カスタム種類の再有効化は SQLite モードでのみ利用可能です。")
        key_clean = str(category_key or "").strip().upper()
        existing = self.custom_categories.get(key_clean)
        if existing is None or existing.is_active:
            return False
        active_count = sum(1 for c in self.custom_categories.values() if c.is_active)
        if active_count >= max(1, int(max_categories)):
            raise ValueError(f"有効なカスタム種類の上限（{max_categories}種類）に達しています。")
        now = _now_jst_iso()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                """
                UPDATE dictionary_categories
                SET is_active = 1, updated_at = ?
                WHERE category_key = ? AND is_active = 0
                """,
                (now, key_clean),
            )
            changed = cur.rowcount > 0
            conn.commit()
        if changed:
            self.reload()
        return changed

    def import_custom_category_metadata(
        self,
        metadata_rows: Sequence[dict[str, Any]],
        *,
        imported_by: str = "SYSTEM",
    ) -> int:
        """他拠点エクスポート JSON の category_metadata から未登録カスタム種類定義を非破壊復元する."""
        if not self.is_sqlite or not metadata_rows:
            return 0
        now = _now_jst_iso()
        added = 0
        existing_labels = {v.strip() for v in STANDARD_DICTIONARY_CATEGORY_LABELS.values()} | {
            c.display_label.strip() for c in self.custom_categories.values()
        }
        palette_offset = len(self.custom_categories)

        with closing(self._connect()) as conn:
            for row in metadata_rows:
                if not isinstance(row, dict):
                    continue
                key_clean = str(row.get("category_key", "")).strip().upper()
                label_clean = str(row.get("display_label", "")).strip()
                if (
                    not key_clean
                    or not CUSTOM_CATEGORY_KEY_RE.match(key_clean)
                    or key_clean in RESERVED_ENTITY_KEYS
                    or key_clean in self.custom_categories
                    or not label_clean
                    or len(label_clean) > 30
                    or label_clean in existing_labels
                ):
                    continue
                short_clean = str(row.get("short_label", "")).strip()[:6] or label_clean[:4]
                bg_raw = str(row.get("bg_color", "")).strip()
                fg_raw = str(row.get("fg_color", "")).strip()
                if not (_HEX_COLOR_RE.match(bg_raw) and _HEX_COLOR_RE.match(fg_raw)):
                    bg_raw, fg_raw = CUSTOM_CATEGORY_COLOR_PALETTE[
                        (palette_offset + added) % len(CUSTOM_CATEGORY_COLOR_PALETTE)
                    ]
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO dictionary_categories (
                        category_key, display_label, short_label, bg_color, fg_color,
                        is_active, created_by, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)
                    """,
                    (key_clean, label_clean, short_clean, bg_raw, fg_raw, imported_by, now, now),
                )
                if cur.rowcount > 0:
                    added += 1
                    existing_labels.add(label_clean)
            conn.commit()
        if added > 0:
            self.reload()
        return added

    def add_term(
        self,
        category: str,
        term: str,
        *,
        added_by: str = "SYSTEM",
        note: str = "",
    ) -> bool:
        """語句を追加（または無効化済み語句を再有効化）して永続化する。変更があった場合 True."""
        cat_clean = category.strip()
        cleaned = term.strip()
        if not cat_clean or not cleaned:
            return False

        if not self.is_sqlite:
            self.categories.setdefault(cat_clean, [])
            if cleaned in self.categories[cat_clean]:
                return False
            self.categories[cat_clean].append(cleaned)
            payload = {
                "description": self.description or "AI CleanGate 地元固有表現・要注意語句辞書",
                "categories": self.categories,
            }
            write_utf8_lf(self.path, json.dumps(payload, ensure_ascii=False, indent=2))
            self.reload()
            return True

        now = _now_jst_iso()
        with closing(self._connect()) as conn:
            existing = conn.execute(
                "SELECT id, is_active FROM dictionary_terms WHERE category = ? AND term = ?",
                (cat_clean, cleaned),
            ).fetchone()
            if existing is not None:
                if int(existing["is_active"]) == 1:
                    return False
                # 無効化済み語句の再有効化：元の source / pack_id を保持して復帰させる
                conn.execute(
                    """
                    UPDATE dictionary_terms
                    SET is_active = 1, added_by = ?, note = CASE WHEN ? != '' THEN ? ELSE note END, updated_at = ?
                    WHERE id = ?
                    """,
                    (added_by, note, note, now, int(existing["id"])),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO dictionary_terms (
                        category, term, source, pack_id, is_active, added_by, note, created_at, updated_at
                    ) VALUES (?, ?, 'user_custom', '', 1, ?, ?, ?, ?)
                    """,
                    (cat_clean, cleaned, added_by, note, now, now),
                )
            conn.commit()

        self.reload()
        return True

    def disable_term(self, category: str, term: str, *, operator_id: str = "SYSTEM") -> bool:
        """語句を論理無効化（is_active=0）する。物理削除せず除外設定を永続保持する."""
        cat_clean = category.strip()
        cleaned = term.strip()
        if not cat_clean or not cleaned:
            return False

        if not self.is_sqlite:
            terms = self.categories.get(cat_clean, [])
            if cleaned not in terms:
                return False
            terms.remove(cleaned)
            payload = {
                "description": self.description or "AI CleanGate 地元固有表現・要注意語句辞書",
                "categories": self.categories,
            }
            write_utf8_lf(self.path, json.dumps(payload, ensure_ascii=False, indent=2))
            self.reload()
            return True

        now = _now_jst_iso()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                """
                UPDATE dictionary_terms
                SET is_active = 0, updated_at = ?
                WHERE category = ? AND term = ? AND is_active = 1
                """,
                (now, cat_clean, cleaned),
            )
            changed = cur.rowcount > 0
            conn.commit()

        if changed:
            self.reload()
        return changed

    def enable_term(self, category: str, term: str, *, operator_id: str = "SYSTEM") -> bool:
        """論理無効化された語句を再有効化（is_active=1）する."""
        cat_clean = category.strip()
        cleaned = term.strip()
        if not cat_clean or not cleaned:
            return False
        if not self.is_sqlite:
            return self.add_term(cat_clean, cleaned, added_by=operator_id)

        now = _now_jst_iso()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                """
                UPDATE dictionary_terms
                SET is_active = 1, updated_at = ?
                WHERE category = ? AND term = ? AND is_active = 0
                """,
                (now, cat_clean, cleaned),
            )
            changed = cur.rowcount > 0
            conn.commit()

        if changed:
            self.reload()
        return changed

    def list_terms(
        self,
        *,
        include_inactive: bool = False,
        source: str | None = None,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        """登録語句の明細一覧を返す（棚卸し・管理 UI・エクスポート用）."""
        if not self.is_sqlite:
            rows: list[dict[str, Any]] = []
            for cat, terms in self.categories.items():
                if category is not None and cat != category:
                    continue
                if source is not None and source != "user_custom":
                    continue
                for idx, term in enumerate(terms, start=1):
                    rows.append(
                        {
                            "id": idx,
                            "category": cat,
                            "term": term,
                            "source": "user_custom",
                            "pack_id": "",
                            "is_active": 1,
                            "added_by": "SYSTEM",
                            "note": "",
                            "created_at": "",
                            "updated_at": "",
                        }
                    )
            return rows

        clauses: list[str] = []
        params: list[Any] = []
        if not include_inactive:
            clauses.append("is_active = 1")
        if source is not None:
            clauses.append("source = ?")
            params.append(source)
        if category is not None:
            clauses.append("category = ?")
            params.append(category)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT id, category, term, source, pack_id, is_active, added_by, note, created_at, updated_at
            FROM dictionary_terms
            {where_sql}
            ORDER BY category ASC, term ASC
        """
        with closing(self._connect()) as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def list_packs(self) -> list[dict[str, Any]]:
        """取込済み辞書パックの履歴一覧を新しい順で返す."""
        if not self.is_sqlite:
            return []
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM dictionary_packs ORDER BY imported_at DESC, pack_id DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def _merge_terms_and_record_pack(
        self,
        raw_categories: dict[str, Any],
        *,
        term_source: str,
        term_pack_id: str,
        pack_id: str,
        pack_name: str,
        pack_type: str,
        version: str,
        file_sha256: str,
        imported_by: str,
    ) -> PackImportResult:
        """カテゴリ別語句辞書を顧客育成資産・論理無効化設定 100% 非破壊でマージしパック履歴へ記録する."""
        now = _now_jst_iso()
        added = 0
        updated = 0
        skipped = 0
        seen: set[tuple[str, str]] = set()

        with closing(self._connect()) as conn:
            for cat, terms in raw_categories.items():
                cat_clean = str(cat).strip()
                if not cat_clean or not isinstance(terms, list):
                    continue
                for raw_term in terms:
                    term_clean = str(raw_term).strip()
                    if not term_clean:
                        continue
                    pair = (cat_clean, term_clean)
                    if pair in seen:
                        continue
                    seen.add(pair)

                    existing = conn.execute(
                        "SELECT id FROM dictionary_terms WHERE category = ? AND term = ?",
                        (cat_clean, term_clean),
                    ).fetchone()
                    if existing is None:
                        conn.execute(
                            """
                            INSERT INTO dictionary_terms (
                                category, term, source, pack_id, is_active, added_by, note, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, 1, ?, '', ?, ?)
                            """,
                            (cat_clean, term_clean, term_source, term_pack_id, imported_by, now, now),
                        )
                        added += 1
                    else:
                        # 顧客育成語句 (user_custom)・論理無効化済み (is_active=0)・既存登録語句はいずれも非破壊スキップ
                        skipped += 1

            conn.execute(
                """
                INSERT OR REPLACE INTO dictionary_packs (
                    pack_id, pack_name, pack_type, version, file_sha256,
                    imported_by, imported_at, added_count, updated_count, skipped_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (pack_id, pack_name, pack_type, version, file_sha256, imported_by, now, added, updated, skipped),
            )
            conn.commit()

        self.reload()
        return PackImportResult(
            pack_id=pack_id,
            pack_name=pack_name,
            pack_type=pack_type,
            version=version,
            file_sha256=file_sha256,
            added_count=added,
            updated_count=updated,
            skipped_count=skipped,
            dictionary_sha256=self.dictionary_sha256,
        )

    def import_dictionary_pack(
        self,
        pack_source: Path | dict[str, Any],
        *,
        imported_by: str = "SYSTEM",
        expected_sha256: str | None = None,
        verify_sidecar_sha256: bool = True,
        require_sha256: bool = False,
    ) -> PackImportResult:
        """署名付き更新辞書パック（vendor_master / option_pack）を顧客育成資産 100% 非破壊でマージする."""
        if not self.is_sqlite:
            raise RuntimeError("辞書パック取込は SQLite モードでのみ利用可能です。")

        if isinstance(pack_source, Path):
            raw_bytes = pack_source.read_bytes()
            actual_sha256 = _sha256_bytes(raw_bytes)
            if expected_sha256 is not None:
                if not hmac.compare_digest(actual_sha256.lower(), expected_sha256.strip().lower()):
                    raise ValueError("辞書パックの SHA-256 が期待値と一致しません（破損または改ざんの疑い）。")
            elif verify_sidecar_sha256 or require_sha256:
                sidecar = Path(f"{pack_source}.sha256")
                if sidecar.is_file():
                    sidecar_hash = _parse_sidecar_sha256(sidecar)
                    if not hmac.compare_digest(actual_sha256.lower(), sidecar_hash):
                        raise ValueError("辞書パックの SHA-256 が .sha256 ファイルと一致しません。")
                elif require_sha256:
                    raise ValueError(
                        f"署名検証用の .sha256 ファイルが見つかりません（{sidecar.name} を同じフォルダに配置してください）。"
                    )
            payload: dict[str, Any] = json.loads(raw_bytes.decode("utf-8"))
        else:
            payload = pack_source
            canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            actual_sha256 = _sha256_bytes(canonical.encode("utf-8"))
            if expected_sha256 is not None:
                if not hmac.compare_digest(actual_sha256.lower(), expected_sha256.strip().lower()):
                    raise ValueError("辞書パックの SHA-256 が期待値と一致しません。")
            elif require_sha256:
                raise ValueError("署名付き辞書パック取込には expected_sha256 の指定が必須です。")

        pack_id = str(payload.get("pack_id", "")).strip()
        pack_name = str(payload.get("pack_name", pack_id)).strip() or pack_id
        pack_type = str(payload.get("pack_type", "vendor_master")).strip()
        version = str(payload.get("version", "1.0")).strip() or "1.0"
        raw_cats = payload.get("categories")

        if not pack_id:
            raise ValueError("pack_id が指定されていません。")
        if pack_type not in ("vendor_master", "option_pack"):
            raise ValueError(f"不正な pack_type です: {pack_type}")
        if not isinstance(raw_cats, dict):
            raise ValueError("categories は辞書形式である必要があります。")

        return self._merge_terms_and_record_pack(
            raw_cats,
            term_source=pack_type,
            term_pack_id=pack_id,
            pack_id=pack_id,
            pack_name=pack_name,
            pack_type=pack_type,
            version=version,
            file_sha256=actual_sha256,
            imported_by=imported_by,
        )

    def import_custom_terms(
        self,
        terms_by_category: dict[str, list[str]],
        *,
        imported_by: str = "SYSTEM",
        pack_name: str = "カスタム辞書インポート",
        file_sha256: str = "",
    ) -> PackImportResult:
        """他拠点展開 JSON / CSV から未登録語句のみを user_custom として非破壊マージする."""
        if not self.is_sqlite:
            raise RuntimeError("カスタム辞書マージ取込は SQLite モードでのみ利用可能です。")

        canonical = json.dumps(terms_by_category, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        actual_sha256 = file_sha256 or _sha256_bytes(canonical.encode("utf-8"))
        stamp = datetime.now(JST).strftime("%Y%m%d_%H%M%S")
        pack_id = f"custom_{stamp}_{actual_sha256[:8]}"

        return self._merge_terms_and_record_pack(
            terms_by_category,
            term_source="user_custom",
            term_pack_id="",
            pack_id=pack_id,
            pack_name=pack_name,
            pack_type="custom_import",
            version="1.0",
            file_sha256=actual_sha256,
            imported_by=imported_by,
        )

    def export_terms_payload(self, *, scope: str = "all_active") -> dict[str, Any]:
        """他拠点展開・棚卸し用 JSON ペイロードを構築する（scope: 'user_custom' | 'all_active' | 'all'）."""
        if scope == "user_custom":
            rows = self.list_terms(include_inactive=False, source="user_custom")
        elif scope == "all_active":
            rows = self.list_terms(include_inactive=False)
        elif scope == "all":
            rows = self.list_terms(include_inactive=True)
        else:
            raise ValueError(f"不正な scope です: {scope}")

        categories: dict[str, list[str]] = {}
        for row in rows:
            if int(row["is_active"]) == 1 or scope == "all":
                categories.setdefault(str(row["category"]), []).append(str(row["term"]))

        exported_cat_keys = set(categories.keys())
        category_metadata = [
            cat.to_metadata_dict()
            for key, cat in self.custom_categories.items()
            if (scope == "all") or (key in exported_cat_keys) or cat.is_active
        ]

        return {
            "scope": scope,
            "exported_at": _now_jst_iso(),
            "dictionary_sha256": self.dictionary_sha256,
            "term_count": len(rows),
            "categories": categories,
            "terms": rows,
            "category_metadata": category_metadata,
        }

    def export_terms_csv_rows(self, *, scope: str = "all_active") -> list[dict[str, Any]]:
        """棚卸し確認用 CSV 行一覧を構築する（audit_and_auth_spec.md §8.4）."""
        payload = self.export_terms_payload(scope=scope)
        return [
            {
                "category": r["category"],
                "term": r["term"],
                "source": r["source"],
                "is_active": r["is_active"],
                "added_by": r["added_by"],
                "updated_at": r["updated_at"],
            }
            for r in payload["terms"]
        ]


def load_local_dictionary(dict_path: Path) -> dict[str, list[str]]:
    """後方互換ヘルパー：辞書パス（SQLite DB または JSON）からカテゴリ別語句リストを返す."""
    return LocalDictionary(dict_path).categories
