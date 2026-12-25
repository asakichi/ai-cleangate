"""地元固有表現・要注意語句辞書の一元管理（SQLite 2DB 分離対応・正規化ハッシュ・Trie 正規表現コンパイル）."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterable

from src.config import LOCAL_DICT_PATH
from src.loaders import write_utf8_lf

JST = timezone(timedelta(hours=9))

SQLITE_SUFFIXES = {".db", ".sqlite", ".sqlite3"}
VALID_SOURCES = ("vendor_master", "option_pack", "user_custom")
VALID_PACK_TYPES = ("vendor_master", "option_pack", "custom_import")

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


def _now_jst_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_sqlite_path(path: Path) -> bool:
    return path.suffix.lower() in SQLITE_SUFFIXES


def compute_normalized_dictionary_sha256(pairs: Iterable[tuple[str, str]]) -> str:
    """有効な (category, term) 集合から決定論的な正規化 SHA-256 を算出する（audit_and_auth_spec.md §8.3）."""
    ordered = sorted({(str(cat), str(term)) for cat, term in pairs if str(cat) and str(term)})
    canonical = json.dumps(ordered, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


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
    content = sha_path.read_text(encoding="utf-8").strip()
    if not content:
        raise ValueError(f"SHA-256 チェックサムファイルが空です: {sha_path}")
    first_token = content.splitlines()[0].strip().split()[0].lower()
    if len(first_token) != 64 or any(c not in "0123456789abcdef" for c in first_token):
        raise ValueError(f"SHA-256 チェックサム形式が不正です: {sha_path}")
    return first_token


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
        self._compiled: dict[str, re.Pattern[str]] = {}
        self._dictionary_sha256: str = compute_normalized_dictionary_sha256(())

        if self.is_sqlite:
            self._init_sqlite()
        self.reload()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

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

            cleaned: dict[str, list[str]] = {}
            for row in rows:
                cleaned.setdefault(str(row["category"]), []).append(str(row["term"]))
            if not self.description:
                self.description = "AI CleanGate 地元固有表現・要注意語句辞書（SQLite）"
            self._compile_categories(cleaned)
            return

        # 後方互換：レガシー JSON モード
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

        now = _now_jst_iso()
        added = 0
        updated = 0
        skipped = 0
        seen_in_pack: set[tuple[str, str]] = set()

        with closing(self._connect()) as conn:
            for cat, terms in raw_cats.items():
                cat_clean = str(cat).strip()
                if not cat_clean or not isinstance(terms, list):
                    continue
                for raw_term in terms:
                    term_clean = str(raw_term).strip()
                    if not term_clean:
                        continue
                    pair = (cat_clean, term_clean)
                    if pair in seen_in_pack:
                        continue
                    seen_in_pack.add(pair)

                    existing = conn.execute(
                        "SELECT id, source, is_active FROM dictionary_terms WHERE category = ? AND term = ?",
                        (cat_clean, term_clean),
                    ).fetchone()
                    if existing is None:
                        conn.execute(
                            """
                            INSERT INTO dictionary_terms (
                                category, term, source, pack_id, is_active, added_by, note, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, 1, ?, '', ?, ?)
                            """,
                            (cat_clean, term_clean, pack_type, pack_id, imported_by, now, now),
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
                (pack_id, pack_name, pack_type, version, actual_sha256, imported_by, now, added, updated, skipped),
            )
            conn.commit()

        self.reload()
        return PackImportResult(
            pack_id=pack_id,
            pack_name=pack_name,
            pack_type=pack_type,
            version=version,
            file_sha256=actual_sha256,
            added_count=added,
            updated_count=updated,
            skipped_count=skipped,
            dictionary_sha256=self.dictionary_sha256,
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

        now = _now_jst_iso()
        canonical = json.dumps(terms_by_category, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        actual_sha256 = file_sha256 or _sha256_bytes(canonical.encode("utf-8"))
        stamp = datetime.now(JST).strftime("%Y%m%d_%H%M%S")
        pack_id = f"custom_{stamp}_{actual_sha256[:8]}"

        added = 0
        skipped = 0
        seen: set[tuple[str, str]] = set()

        with closing(self._connect()) as conn:
            for cat, terms in terms_by_category.items():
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
                            ) VALUES (?, ?, 'user_custom', '', 1, ?, '', ?, ?)
                            """,
                            (cat_clean, term_clean, imported_by, now, now),
                        )
                        added += 1
                    else:
                        skipped += 1

            conn.execute(
                """
                INSERT OR REPLACE INTO dictionary_packs (
                    pack_id, pack_name, pack_type, version, file_sha256,
                    imported_by, imported_at, added_count, updated_count, skipped_count
                ) VALUES (?, ?, 'custom_import', '1.0', ?, ?, ?, ?, 0, ?)
                """,
                (pack_id, pack_name, actual_sha256, imported_by, now, added, skipped),
            )
            conn.commit()

        self.reload()
        return PackImportResult(
            pack_id=pack_id,
            pack_name=pack_name,
            pack_type="custom_import",
            version="1.0",
            file_sha256=actual_sha256,
            added_count=added,
            updated_count=0,
            skipped_count=skipped,
            dictionary_sha256=self.dictionary_sha256,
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

        return {
            "scope": scope,
            "exported_at": _now_jst_iso(),
            "dictionary_sha256": self.dictionary_sha256,
            "term_count": len(rows),
            "categories": categories,
            "terms": rows,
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
