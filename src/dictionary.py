"""地元固有表現・要注意語句辞書の一元管理（読込・追加保存・正規表現事前コンパイル）."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from src.loaders import write_utf8_lf


class LocalDictionary:
    """地元辞書 JSON の読み書きおよび検索用正規表現を管理する."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.description: str = ""
        self.categories: dict[str, list[str]] = {}
        self._compiled: dict[str, re.Pattern[str]] = {}
        self.reload()

    def reload(self) -> None:
        """辞書 JSON を読み込み、カテゴリごとの正規表現を事前コンパイルする."""
        if not self.path.exists():
            self.description = ""
            self.categories = {}
            self._compiled = {}
            return

        data: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))
        self.description = str(data.get("description", ""))
        raw_cats = data.get("categories", {})

        cleaned: dict[str, list[str]] = {}
        compiled: dict[str, re.Pattern[str]] = {}
        for cat, terms in raw_cats.items():
            if not isinstance(terms, list):
                continue
            unique_terms = list(dict.fromkeys(str(t).strip() for t in terms if str(t).strip()))
            cleaned[cat] = unique_terms
            if unique_terms:
                ordered = sorted(unique_terms, key=len, reverse=True)
                compiled[cat] = re.compile("|".join(re.escape(t) for t in ordered))

        self.categories = cleaned
        self._compiled = compiled

    def compiled_patterns(self) -> dict[str, re.Pattern[str]]:
        return self._compiled

    def add_term(self, category: str, term: str) -> bool:
        """語句を追加して JSON（UTF-8 BOMなし・LF）へ保存する。追加された場合 True."""
        cleaned = term.strip()
        if not cleaned:
            return False

        self.categories.setdefault(category, [])
        if cleaned in self.categories[category]:
            return False

        self.categories[category].append(cleaned)
        payload = {
            "description": self.description or "AI CleanGate 地元固有表現・要注意語句辞書",
            "categories": self.categories,
        }
        write_utf8_lf(self.path, json.dumps(payload, ensure_ascii=False, indent=2))
        self.reload()
        return True


def load_local_dictionary(dict_path: Path) -> dict[str, list[str]]:
    """後方互換ヘルパー：辞書パスからカテゴリ別語句リストを返す."""
    return LocalDictionary(dict_path).categories
