"""地元固有表現・要注意語句辞書の一元管理（SQLite 2DB 分離対応・正規化ハッシュ・Trie 正規表現コンパイル）."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime
import hmac
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Sequence

from src.common import (
    JST,
    compute_bytes_sha256 as _sha256_bytes,
    connect_sqlite,
    now_jst_iso as _now_jst_iso,
    sqlite_immediate_tx,
    write_utf8_lf,
)
from src.config import CUSTOM_DICT_CATEGORIES_DEFAULT_MAX, LOCAL_DICT_PATH
from src.dictionary_trie import (
    CUSTOM_CATEGORY_COLOR_PALETTE,
    CUSTOM_CATEGORY_KEY_RE,
    HEX_COLOR_RE as _HEX_COLOR_RE,
    RECHECK_EXCLUSION_MAX_LEN,
    RECHECK_EXCLUSION_MIN_LEN,
    RECHECK_HONORIFIC_TERM_RE,
    RESERVED_ENTITY_KEYS,
    SQLITE_SUFFIXES,
    STANDARD_DICTIONARY_CATEGORY_KEYS,
    STANDARD_DICTIONARY_CATEGORY_LABELS,
    VALID_PACK_TYPES,
    VALID_SOURCES,
    CustomDictionaryCategory,
    PackImportResult,
    build_flat_regex,
    build_trie_regex,
    compute_normalized_dictionary_sha256,
    compute_normalized_recheck_exclusions_sha256,
    is_sqlite_path as _is_sqlite_path,
    parse_sidecar_sha256 as _parse_sidecar_sha256,
    rows_to_csv_rows,
    validate_recheck_exclusion_term,
)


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

    def _connect(self, *, manual_tx: bool = False) -> sqlite3.Connection:
        return connect_sqlite(self.path, timeout=5.0, manual_tx=manual_tx)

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

    def _reload_categories_from_conn(self, conn: sqlite3.Connection) -> None:
        cat_rows = conn.execute(
            """
            SELECT category_key, display_label, short_label, bg_color, fg_color,
                   is_active, created_by, created_at, updated_at
            FROM dictionary_categories
            ORDER BY created_at ASC, category_key ASC
            """
        ).fetchall()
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

    def _reload_exclusions_from_conn(self, conn: sqlite3.Connection) -> None:
        excl_rows = conn.execute(
            """
            SELECT term
            FROM recheck_exclusions
            WHERE is_active = 1
            ORDER BY id ASC
            """
        ).fetchall()
        self._recheck_exclusions = frozenset(str(r["term"]) for r in excl_rows if str(r["term"]).strip())
        self._recheck_exclusions_sha256 = compute_normalized_recheck_exclusions_sha256(self._recheck_exclusions)

    def _reload_custom_categories(self) -> None:
        """カスタム種類テーブルのみを再読込する（Trie 正規表現の再コンパイルを回避）."""
        if not self.is_sqlite:
            return
        with closing(self._connect()) as conn:
            self._reload_categories_from_conn(conn)

    def _reload_exclusions(self) -> None:
        """誤検出除外テーブルのみを再読込する（Trie 正規表現の再コンパイルを回避）."""
        if not self.is_sqlite:
            return
        with closing(self._connect()) as conn:
            self._reload_exclusions_from_conn(conn)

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
                self._reload_categories_from_conn(conn)
                self._reload_exclusions_from_conn(conn)

            cleaned: dict[str, list[str]] = {}
            for row in rows:
                cleaned.setdefault(str(row["category"]), []).append(str(row["term"]))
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
        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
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

        self._reload_exclusions()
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
        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
                cur = conn.execute(
                    """
                    UPDATE recheck_exclusions
                    SET is_active = 0, updated_at = ?
                    WHERE term = ? AND is_active = 1
                    """,
                    (now, cleaned),
                )
                changed = cur.rowcount > 0

        if changed:
            self._reload_exclusions()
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
        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
                cur = conn.execute(
                    """
                    UPDATE recheck_exclusions
                    SET is_active = 1, updated_at = ?
                    WHERE term = ? AND is_active = 0
                    """,
                    (now, cleaned),
                )
                changed = cur.rowcount > 0

        if changed:
            self._reload_exclusions()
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
        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
                conn.execute(
                    """
                    INSERT INTO dictionary_categories (
                        category_key, display_label, short_label, bg_color, fg_color,
                        is_active, created_by, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)
                    """,
                    (key_clean, label_clean, short_clean, bg_color, fg_color, created_by, now, now),
                )
        self._reload_custom_categories()
        return self.custom_categories[key_clean]

    def disable_custom_category(self, category_key: str) -> bool:
        """カスタム辞書カテゴリを論理無効化（is_active=0）する。標準カテゴリは拒否する."""
        if not self.is_sqlite:
            raise RuntimeError("カスタム種類の無効化は SQLite モードでのみ利用可能です。")
        key_clean = str(category_key or "").strip().upper()
        if key_clean in RESERVED_ENTITY_KEYS:
            raise ValueError("標準の種類は無効化できません。")
        now = _now_jst_iso()
        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
                cur = conn.execute(
                    """
                    UPDATE dictionary_categories
                    SET is_active = 0, updated_at = ?
                    WHERE category_key = ? AND is_active = 1
                    """,
                    (now, key_clean),
                )
                changed = cur.rowcount > 0
        if changed:
            self._reload_custom_categories()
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
        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
                cur = conn.execute(
                    """
                    UPDATE dictionary_categories
                    SET is_active = 1, updated_at = ?
                    WHERE category_key = ? AND is_active = 0
                    """,
                    (now, key_clean),
                )
                changed = cur.rowcount > 0
        if changed:
            self._reload_custom_categories()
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

        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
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
        if added > 0:
            self._reload_custom_categories()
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
        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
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
        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
                cur = conn.execute(
                    """
                    UPDATE dictionary_terms
                    SET is_active = 0, updated_at = ?
                    WHERE category = ? AND term = ? AND is_active = 1
                    """,
                    (now, cat_clean, cleaned),
                )
                changed = cur.rowcount > 0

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
        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
                cur = conn.execute(
                    """
                    UPDATE dictionary_terms
                    SET is_active = 1, updated_at = ?
                    WHERE category = ? AND term = ? AND is_active = 0
                    """,
                    (now, cat_clean, cleaned),
                )
                changed = cur.rowcount > 0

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

        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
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

                        # INSERT OR IGNORE により N+1 SELECT を廃し、既存語句・無効化設定を 100% 非破壊保護
                        cur = conn.execute(
                            """
                            INSERT OR IGNORE INTO dictionary_terms (
                                category, term, source, pack_id, is_active, added_by, note, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, 1, ?, '', ?, ?)
                            """,
                            (cat_clean, term_clean, term_source, term_pack_id, imported_by, now, now),
                        )
                        if cur.rowcount > 0:
                            added += 1
                        else:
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

    def export_terms_csv_rows(
        self,
        *,
        scope: str = "all_active",
        payload: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """棚卸し確認用 CSV 行一覧を構築する（payload 指定時は二重 DB クエリを回避）."""
        resolved = payload if payload is not None else self.export_terms_payload(scope=scope)
        return rows_to_csv_rows(resolved["terms"])


def load_local_dictionary(dict_path: Path) -> dict[str, list[str]]:
    """後方互換ヘルパー：辞書パス（SQLite DB または JSON）からカテゴリ別語句リストを返す."""
    return LocalDictionary(dict_path).categories
