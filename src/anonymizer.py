"""AI CleanGate 匿名化エンジン（Presidio + spaCy 日本語 NER + 正規表現 + 地元辞書）."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.config import LOCAL_DICT_PATH
from src.dictionary import LocalDictionary, load_local_dictionary  # noqa: F401


@dataclass
class SpanMatch:
    start: int
    end: int
    entity_type: str
    score: float
    text: str
    source: str = "presidio"


@dataclass
class AnonymizeResult:
    original_text: str
    anonymized_text: str
    matches: list[SpanMatch] = field(default_factory=list)
    mapping: dict[str, str] = field(default_factory=dict)  # {tag: original}
    entity_counts: dict[str, int] = field(default_factory=dict)
    engine_mode: str = "presidio+spacy"


# 日本語向けルールベース正規表現定義（モジュールロード時に事前コンパイル）
JP_REGEX_PATTERNS: list[tuple[str, str, float]] = [
    (
        "EMAIL_ADDRESS",
        r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}",
        0.95,
    ),
    (
        "JP_PHONE",
        r"(?:0\d{1,4}-\d{1,4}-\d{3,4}|0[789]0\d{8}|0120-\d{3}-\d{3}|0570-\d{3}-\d{3})",
        0.90,
    ),
    (
        "JP_POSTAL_CODE",
        r"(?:〒\s?\d{3}-\d{4}|(?<!\d)\d{3}-\d{4}(?!\d))",
        0.85,
    ),
    (
        "JP_MY_NUMBER",
        r"(?<!\d)\d{4}[-\s]?\d{4}[-\s]?\d{4}(?!\d)",
        0.80,
    ),
    (
        "JP_ADDRESS",
        r"(?:北海道|東京都|(?:京都|大阪)府|.{2,3}県)[^\s、。,.\n「」『』（）()]{1,12}(?:市|区|町|村)[^\s、。,.\n「」『』（）()]{1,25}(?:\d+[-ー−丁目番号\d]*)?",
        0.85,
    ),
    (
        "JP_DATE",
        r"(?:(?:昭和|平成|令和|大正)\s?\d{1,2}年\s?\d{1,2}月\s?\d{1,2}日|(?:19|20)\d{2}[年/\-]\d{1,2}[月/\-]\d{1,2}日?)",
        0.75,
    ),
]

_COMPILED_JP_PATTERNS: list[tuple[str, re.Pattern[str], float]] = [
    (ent_name, re.compile(regex_str), score)
    for ent_name, regex_str, score in JP_REGEX_PATTERNS
]


def _resolve_overlaps(matches: list[SpanMatch]) -> list[SpanMatch]:
    """重複・包含するスパンを、長いスパン優先・高スコア優先で重複排除する."""
    ordered = sorted(
        matches,
        key=lambda m: (m.start, -(m.end - m.start), -m.score),
    )
    selected: list[SpanMatch] = []
    for m in ordered:
        if m.end <= m.start:
            continue
        if not selected:
            selected.append(m)
            continue

        last = selected[-1]
        if m.start >= last.end:
            selected.append(m)
            continue

        # 重複している場合：より長い、または同長でより高スコアなら差し替え
        last_len = last.end - last.start
        cur_len = m.end - m.start
        if cur_len > last_len or (cur_len == last_len and m.score > last.score):
            if len(selected) == 1 or m.start >= selected[-2].end:
                selected[-1] = m
    return selected


class JapaneseAnonymizer:
    """Presidio + spaCy(ja_core_news_md) + 事前コンパイル正規表現 + 地元辞書による匿名化エンジン."""

    def __init__(
        self,
        local_dict_path: Path,
        use_presidio: bool = True,
        *,
        seed_json_path: Path | None = LOCAL_DICT_PATH,
    ) -> None:
        self.local_dict_path = local_dict_path
        self.dictionary = LocalDictionary(local_dict_path, seed_json_path=seed_json_path)
        self.use_presidio = use_presidio
        self._analyzer: Any = None
        self.engine_mode = "regex+dict_only"

        if use_presidio:
            self._init_presidio()

    @property
    def local_dict(self) -> dict[str, list[str]]:
        """後方互換プロパティ：カテゴリ別語句一覧を返す."""
        return self.dictionary.categories

    @property
    def dictionary_sha256(self) -> str:
        """現在有効な地元辞書の正規化 SHA-256 を返す."""
        return self.dictionary.dictionary_sha256

    def reload_dictionary(self) -> None:
        self.dictionary.reload()

    def _init_presidio(self) -> None:
        try:
            from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
            from presidio_analyzer.nlp_engine import NlpEngineProvider
            from presidio_analyzer.predefined_recognizers import SpacyRecognizer
        except ImportError:
            self._analyzer = None
            self.engine_mode = "regex+dict_fallback(no_presidio)"
            return

        try:
            nlp_config = {
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "ja", "model_name": "ja_core_news_md"}],
            }
            provider = NlpEngineProvider(nlp_configuration=nlp_config)
            nlp_engine = provider.create_engine()

            registry = RecognizerRegistry(supported_languages=["ja"])
            registry.add_recognizer(SpacyRecognizer(supported_language="ja"))

            self._analyzer = AnalyzerEngine(
                nlp_engine=nlp_engine,
                registry=registry,
                supported_languages=["ja"],
            )
            self.engine_mode = "presidio+spacy(ja_core_news_md)+regex+dict"
        except Exception as exc:
            self._analyzer = None
            self.engine_mode = f"regex+dict_fallback({type(exc).__name__})"

    def _detect_with_regex_and_dict(self, text: str) -> list[SpanMatch]:
        matches: list[SpanMatch] = []
        for ent_name, pattern, score in _COMPILED_JP_PATTERNS:
            for m in pattern.finditer(text):
                matches.append(
                    SpanMatch(
                        start=m.start(),
                        end=m.end(),
                        entity_type=ent_name,
                        score=score,
                        text=m.group(0),
                        source="regex",
                    )
                )

        for cat, pattern in self.dictionary.compiled_patterns().items():
            for m in pattern.finditer(text):
                matches.append(
                    SpanMatch(
                        start=m.start(),
                        end=m.end(),
                        entity_type=cat,
                        score=0.95,
                        text=m.group(0),
                        source="local_dict",
                    )
                )
        return matches

    def analyze(self, text: str, score_threshold: float = 0.5) -> list[SpanMatch]:
        if not text:
            return []

        raw_matches: list[SpanMatch] = []
        if self._analyzer is not None:
            results = self._analyzer.analyze(
                text=text,
                language="ja",
                score_threshold=score_threshold,
            )
            for r in results:
                raw_matches.append(
                    SpanMatch(
                        start=r.start,
                        end=r.end,
                        entity_type=r.entity_type,
                        score=round(float(r.score), 3),
                        text=text[r.start : r.end],
                        source="presidio",
                    )
                )

        # 日本語正規表現と地元辞書は境界制約を避けるため必ず直接検出して統合する
        raw_matches.extend(self._detect_with_regex_and_dict(text))
        return _resolve_overlaps(raw_matches)

    def anonymize(self, text: str, score_threshold: float = 0.5) -> AnonymizeResult:
        matches = self.analyze(text, score_threshold=score_threshold)

        value_to_tag: dict[tuple[str, str], str] = {}
        tag_to_value: dict[str, str] = {}
        type_counters: dict[str, int] = {}
        entity_counts: dict[str, int] = {}
        replacements: list[tuple[int, int, str]] = []

        for m in matches:
            key = (m.entity_type, m.text)
            if key not in value_to_tag:
                cnt = type_counters.get(m.entity_type, 0) + 1
                type_counters[m.entity_type] = cnt
                tag = f"[{m.entity_type}_{cnt:03d}]"
                value_to_tag[key] = tag
                tag_to_value[tag] = m.text
            else:
                tag = value_to_tag[key]

            entity_counts[m.entity_type] = entity_counts.get(m.entity_type, 0) + 1
            replacements.append((m.start, m.end, tag))

        # 後ろから置換してインデックスずれを防ぐ
        buf = text
        for start, end, tag in reversed(replacements):
            buf = buf[:start] + tag + buf[end:]

        return AnonymizeResult(
            original_text=text,
            anonymized_text=buf,
            matches=matches,
            mapping=tag_to_value,
            entity_counts=entity_counts,
            engine_mode=self.engine_mode,
        )
