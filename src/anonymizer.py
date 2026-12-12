"""AI CleanGate 匿名化エンジン（Presidio + spaCy 日本語 NER + 正規表現 + 地元辞書）."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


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


# 日本語向けルールベース正規表現定義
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


def load_local_dictionary(dict_path: Path) -> dict[str, list[str]]:
    """地元辞書 JSON を読み込む."""
    if not dict_path.exists():
        return {}
    data = json.loads(dict_path.read_text(encoding="utf-8"))
    categories = data.get("categories", {})
    cleaned: dict[str, list[str]] = {}
    for cat, terms in categories.items():
        if isinstance(terms, list):
            cleaned[cat] = [str(t).strip() for t in terms if str(t).strip()]
    return cleaned


def _resolve_overlaps(matches: list[SpanMatch]) -> list[SpanMatch]:
    """重複・包含するスパンを、長いスパン優先・高スコア優先で重複排除する."""
    # start 昇順、同一 start なら長さ降順、さらにスコア降順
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
        else:
            # 重複している場合：より長い、または同長でより高スコアなら差し替え
            last_len = last.end - last.start
            cur_len = m.end - m.start
            if cur_len > last_len or (cur_len == last_len and m.score > last.score):
                # 既存の直前要素とさらに前の要素との干渉がないか確認して置換
                if len(selected) == 1 or m.start >= selected[-2].end:
                    selected[-1] = m
    return selected


class JapaneseAnonymizer:
    """Presidio + spaCy(ja_core_news_md) + 日本語正規表現 + 地元辞書による匿名化エンジン."""

    def __init__(self, local_dict_path: Path, use_presidio: bool = True) -> None:
        self.local_dict_path = local_dict_path
        self.local_dict = load_local_dictionary(local_dict_path)
        self.use_presidio = use_presidio
        self._analyzer: Any = None
        self.engine_mode = "regex+dict_only"

        if use_presidio:
            self._init_presidio()

    def reload_dictionary(self) -> None:
        self.local_dict = load_local_dictionary(self.local_dict_path)
        if self.use_presidio:
            self._init_presidio()

    def _init_presidio(self) -> None:
        try:
            from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer, RecognizerRegistry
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
            spacy_rec = SpacyRecognizer(supported_language="ja")
            registry.add_recognizer(spacy_rec)

            # 日本語正規表現 Recognizer 群を登録
            for ent_name, regex_str, score in JP_REGEX_PATTERNS:
                rec = PatternRecognizer(
                    supported_entity=ent_name,
                    supported_language="ja",
                    patterns=[Pattern(name=ent_name.lower(), regex=regex_str, score=score)],
                )
                registry.add_recognizer(rec)

            # 地元辞書 Recognizer 群を登録（日本語はスペース区切りが無いため deny_list ではなく正規表現で確実に一致させる）
            for cat, terms in self.local_dict.items():
                if terms:
                    sorted_terms = sorted(terms, key=len, reverse=True)
                    joined_regex = "|".join(re.escape(t) for t in sorted_terms)
                    rec = PatternRecognizer(
                        supported_entity=cat,
                        supported_language="ja",
                        patterns=[
                            Pattern(
                                name=f"{cat.lower()}_regex",
                                regex=joined_regex,
                                score=0.95,
                            )
                        ],
                    )
                    registry.add_recognizer(rec)

            self._analyzer = AnalyzerEngine(
                nlp_engine=nlp_engine,
                registry=registry,
                supported_languages=["ja"],
            )
            self.engine_mode = "presidio+spacy(ja_core_news_md)"
        except Exception as exc:
            self._analyzer = None
            self.engine_mode = f"regex+dict_fallback({type(exc).__name__})"

    def _detect_with_regex_and_dict(self, text: str) -> list[SpanMatch]:
        matches: list[SpanMatch] = []
        for ent_name, regex_str, score in JP_REGEX_PATTERNS:
            for m in re.finditer(regex_str, text):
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

        for cat, terms in self.local_dict.items():
            # 長い語句から優先マッチさせる
            for term in sorted(terms, key=len, reverse=True):
                for m in re.finditer(re.escape(term), text):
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
                # 誤検出しやすい DATE_TIME 等の汎用低スコアを抑制したい場合はここで調整可能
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
        else:
            raw_matches.extend(self._detect_with_regex_and_dict(text))

        return _resolve_overlaps(raw_matches)

    def anonymize(self, text: str, score_threshold: float = 0.5) -> AnonymizeResult:
        matches = self.analyze(text, score_threshold=score_threshold)

        # 一貫した仮名化（同じ元文字列＋カテゴリには同じタグを割り当て）
        value_to_tag: dict[tuple[str, str], str] = {}
        tag_to_value: dict[str, str] = {}
        type_counters: dict[str, int] = {}
        entity_counts: dict[str, int] = {}

        # 前から順番にタグ番号を振る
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
