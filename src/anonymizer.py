"""AI CleanGate 匿名化エンジン（Presidio + spaCy 日本語 NER + 正規表現 + 地元辞書）."""

from __future__ import annotations

import bisect
import logging
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.common import (
    HSPACE_CHAR_CLASS,
    HYPHEN_CHAR_CLASS,
    JP_PREFECTURE_PATTERN,
    ZERO_DIGIT_CLASS,
    format_anonymized_tag,
)
from src.config import LOCAL_DICT_PATH
from src.dictionary import LocalDictionary

_LOG = logging.getLogger(__name__)
_SHARED_PRESIDIO_LOCK = threading.Lock()
_SHARED_PRESIDIO_CACHE: tuple[Any, str] | None = None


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


_H = HYPHEN_CHAR_CLASS
_HSPACE = HSPACE_CHAR_CLASS
_Z0 = ZERO_DIGIT_CLASS

# 日本語向けルールベース正規表現定義（モジュールロード時に事前コンパイル）
JP_REGEX_PATTERNS: list[tuple[str, str, float]] = [
    (
        "EMAIL_ADDRESS",
        r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}",
        0.95,
    ),
    (
        "JP_PHONE",
        rf"(?<!\d)(?:{_Z0}\d{{1,4}}{_H}\d{{1,4}}{_H}\d{{3,4}}|{_Z0}\d{{1,4}}{_HSPACE}?[(（]\d{{1,4}}[)）]{_HSPACE}?\d{{3,4}}|(?:\+|＋)[8８][1１]{_H}?\d{{1,4}}{_H}\d{{1,4}}{_H}\d{{3,4}}|{_Z0}[789７８９]{_Z0}\d{{8}})(?!\d)",
        0.90,
    ),
    (
        "JP_POSTAL_CODE",
        rf"(?:〒{_HSPACE}?\d{{3}}{_H}\d{{4}}|(?<!\d)\d{{3}}{_H}\d{{4}}(?!\d))",
        0.85,
    ),
    (
        "JP_MY_NUMBER",
        rf"(?<!\d)\d{{4}}(?:{_H}|{_HSPACE})?\d{{4}}(?:{_H}|{_HSPACE})?\d{{4}}(?!\d)",
        0.80,
    ),
    (
        "JP_ADDRESS",
        rf"{JP_PREFECTURE_PATTERN}[^\s、。,.\n「」『』（）()/／]{{1,12}}(?:市|区|町|村)[^\s、。,.\n「」『』（）()/／]{{1,25}}(?:\d+[-ー−丁目番号\d]*)?",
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

# 定型フォーマット一致で高精度な正規表現エンティティ（Presidio の誤結合スパンより優先）
# ※ JP_ADDRESS（空白終端）および 〒 なしの裸の 3桁-4桁（JP_POSTAL_CODE）は、
#    建物名・部屋番号まで含む長い Presidio LOCATION や地番付き住所を分断しないよう通常優先層へ置く
_STRUCTURED_REGEX_ENTITIES: frozenset[str] = frozenset(
    {
        "EMAIL_ADDRESS",
        "JP_PHONE",
        "JP_MY_NUMBER",
    }
)


def _is_high_priority_structured(match: SpanMatch) -> bool:
    if match.source != "regex":
        return False
    if match.entity_type in _STRUCTURED_REGEX_ENTITIES:
        return True
    return match.entity_type == "JP_POSTAL_CODE" and match.text.startswith("〒")


class _DisjointSpanIndex:
    """非重複区間集合に対する O(log M) 重複判定・挿入インデックス."""

    def __init__(self, initial: list[SpanMatch] | None = None) -> None:
        self._starts: list[int] = []
        self._ends: list[int] = []
        self.items: list[SpanMatch] = []
        if initial:
            for item in sorted(initial, key=lambda s: s.start):
                self._starts.append(item.start)
                self._ends.append(item.end)
                self.items.append(item)

    def overlaps(self, start: int, end: int) -> bool:
        idx = bisect.bisect_left(self._starts, start)
        if idx > 0 and self._ends[idx - 1] > start:
            return True
        if idx < len(self._starts) and self._starts[idx] < end:
            return True
        return False

    def try_add(self, match: SpanMatch) -> bool:
        idx = bisect.bisect_left(self._starts, match.start)
        if idx > 0 and self._ends[idx - 1] > match.start:
            return False
        if idx < len(self._starts) and self._starts[idx] < match.end:
            return False
        self._starts.insert(idx, match.start)
        self._ends.insert(idx, match.end)
        self.items.insert(idx, match)
        return True


def _adjust_presidio_location_with_jp_addresses(valid: list[SpanMatch]) -> list[SpanMatch]:
    """JP_ADDRESS (regex) と重複する Presidio LOCATION の誤結合除外・先頭都道府県補完を行う."""
    jp_addresses = sorted(
        (m for m in valid if m.source == "regex" and m.entity_type == "JP_ADDRESS"),
        key=lambda a: a.start,
    )
    if not jp_addresses:
        return valid

    # 開始昇順の配列上で prefix_max_end を単調非減少化することで、
    # bisect_right(prefix_max_end, m.start) により常に最左の重複 JP_ADDRESS を O(log K) で厳密特定する
    prefix_max_end: list[int] = []
    running_max = -1
    for addr in jp_addresses:
        if addr.end > running_max:
            running_max = addr.end
        prefix_max_end.append(running_max)

    adjusted: list[SpanMatch] = []
    for m in valid:
        if m.source == "presidio" and m.entity_type == "LOCATION":
            cand_i = bisect.bisect_right(prefix_max_end, m.start)
            overlap_addr: SpanMatch | None = None
            if cand_i < len(jp_addresses):
                cand = jp_addresses[cand_i]
                if m.start < cand.end and m.end > cand.start:
                    overlap_addr = cand
            if overlap_addr is not None:
                if m.end > overlap_addr.end:
                    tail = m.text[overlap_addr.end - m.start :]
                    if tail.startswith(("（", "(", "【", "[", "/", "／", "\n", "\r", ",", "、", "。")):
                        continue
                if not (m.start <= overlap_addr.start and m.end >= overlap_addr.end):
                    if m.start > overlap_addr.start and m.end > overlap_addr.end:
                        prefix = overlap_addr.text[: m.start - overlap_addr.start]
                        adjusted.append(
                            SpanMatch(
                                start=overlap_addr.start,
                                end=m.end,
                                entity_type=m.entity_type,
                                score=m.score,
                                text=prefix + m.text,
                                source=m.source,
                            )
                        )
                    continue
        adjusted.append(m)
    return adjusted


def _resolve_overlaps(matches: list[SpanMatch]) -> list[SpanMatch]:
    """重複・包含するスパンを、定型構造化正規表現優先・長いスパン優先・高スコア優先で非重複採用する."""
    valid = [m for m in matches if m.end > m.start]
    if len(valid) <= 1:
        return valid

    valid = _adjust_presidio_location_with_jp_addresses(valid)

    ordered = sorted(
        valid,
        key=lambda m: (
            0 if _is_high_priority_structured(m) else 1,
            -(m.end - m.start),
            -m.score,
            0 if m.source in ("regex", "local_dict") else 1,
            m.start,
        ),
    )
    index = _DisjointSpanIndex()
    for m in ordered:
        index.try_add(m)
    return index.items


# 同一文書内の既出 PERSON（およびフルネーム先頭姓）の敬称付き未検出箇所への伝播定義（SSOT）
_HONORIFIC_SUFFIXES: tuple[str, ...] = ("様", "さん", "氏", "くん", "ちゃん")
_PERSON_ROLE_SUFFIXES: tuple[str, ...] = (
    "代表取締役", "専務取締役", "常務取締役", "本部長", "支店長",
    "副社長", "副部長", "副課長", "副所長", "副院長", "副店長",
    "課長", "部長", "係長", "社長", "専務", "常務", "取締役",
    "室長", "所長", "店長", "院長", "園長", "校長", "先生",
    "担当者", "担当", "代表", "主任", "次長",
)
_PROPAGATION_HONORIFICS = "(?:" + "|".join(_HONORIFIC_SUFFIXES) + ")"
# 空白区切り役職、または直前に2文字以上ある複合役職（本部長）を先に安全剥離し、
# 「山本部長」「藤本部長」のような「〜本＋部長」の姓破壊や「森支店長」の分断を防ぐ
_TRAILING_SPACED_SUFFIX_RE = re.compile(
    r"[ \u3000]+(?:" + "|".join(_HONORIFIC_SUFFIXES + _PERSON_ROLE_SUFFIXES) + r")$"
)
_TRAILING_HONBUCHO_RE = re.compile(r"(?<=.{2})本部長$")
_TRAILING_PERSON_SUFFIX_RE = re.compile(
    r"(?:" + "|".join(_HONORIFIC_SUFFIXES + tuple(r for r in _PERSON_ROLE_SUFFIXES if r != "本部長")) + r")$"
)
_KANJI_INITIAL_RE = re.compile(r"^[一-龥々]")
_SINGLE_KANJI_RE = re.compile(r"^[一-龥]$")
_SINGLE_KANJI_HIRAGANA_NAME_RE = re.compile(r"^([一-龥])[ぁ-ん]{2,4}$")
_FULLNAME_1KANJI_SURNAME_RE = re.compile(r"^([一-龥])[一-龥々ぁ-んァ-ヴー]{1,4}$")
_FULLNAME_2KANJI_RE = re.compile(r"^([一-龥々]{2})[一-龥々ぁ-んァ-ヴー]{1,4}$")
_FULLNAME_3KANJI_RE = re.compile(r"^([一-龥々]{3})[一-龥々ぁ-んァ-ヴー]{1,4}$")
# 敬称を付けても一般語と衝突しない代表的な1文字漢字姓（フルネーム先頭1文字からの安全な姓抽出用）
_COMMON_1CHAR_SURNAMES: frozenset[str] = frozenset(
    {
        "森", "林", "原", "関", "辻", "堀", "菅", "岸",
        "泉", "星", "谷", "岡", "浜", "濱", "堤", "湊",
        "橘", "桂", "秦", "境", "乾", "巽", "柳", "榊",
        "椿", "堺", "轟",
    }
)
_NON_NAME_1CHAR_STEMS: frozenset[str] = frozenset(
    {
        "月", "火", "水", "木", "金", "土", "日",
        "同", "仕", "模", "多", "一", "異", "皆", "客",
        "神", "王", "奥", "殿", "御", "様", "氏", "本",
        "上", "下", "前", "後", "大", "小", "新", "旧",
        "貴", "当", "各", "全", "他", "別", "先", "次",
        "支", "副", "総", "元", "現",
    }
)
_NON_NAME_MULTI_STEMS: frozenset[str] = frozenset(
    {
        "お客", "お客様", "皆様", "関係", "関係者", "申込者",
        "利用者", "保護者", "相談者", "対象者", "相手", "先方",
        "上長", "本人", "家族", "職員", "社員",
    }
) | frozenset(_PERSON_ROLE_SUFFIXES)


def _extract_doc_person_stems(matches: list[SpanMatch]) -> list[str]:
    """確定済み PERSON スパンから同文書内で敬称付き再出現を補完するための安全な語幹一覧を抽出する."""
    stems: set[str] = set()
    for m in matches:
        if m.entity_type != "PERSON":
            continue
        cleaned = m.text.strip()
        if not cleaned or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
            continue
        if cleaned in _NON_NAME_MULTI_STEMS:
            continue
        while True:
            nxt = _TRAILING_SPACED_SUFFIX_RE.sub("", cleaned).strip()
            if nxt == cleaned:
                nxt = _TRAILING_HONBUCHO_RE.sub("", cleaned).strip()
            if nxt == cleaned:
                nxt = _TRAILING_PERSON_SUFFIX_RE.sub("", cleaned).strip()
            if nxt == cleaned:
                break
            cleaned = nxt
            if cleaned in _NON_NAME_MULTI_STEMS:
                cleaned = ""
                break
        if not cleaned or len(cleaned) > 12:
            continue
        # 左境界（非漢字・非カタカナ・非英字）でひらがな途中切断が起きないよう漢字始まり語幹のみ対象
        if not _KANJI_INITIAL_RE.match(cleaned):
            continue
        if len(cleaned) == 1:
            if _SINGLE_KANJI_RE.match(cleaned) and cleaned not in _NON_NAME_1CHAR_STEMS:
                stems.add(cleaned)
            continue
        if cleaned in _NON_NAME_MULTI_STEMS:
            continue
        stems.add(cleaned)

        parts = re.split(r"[ \u3000]+", cleaned)
        if len(parts) >= 2:
            first = parts[0]
            if len(first) >= 2 and first not in _NON_NAME_MULTI_STEMS:
                stems.add(first)
            elif len(first) == 1 and _SINGLE_KANJI_RE.match(first) and first not in _NON_NAME_1CHAR_STEMS:
                stems.add(first)
            continue

        m1h = _SINGLE_KANJI_HIRAGANA_NAME_RE.match(cleaned)
        if m1h:
            prefix1 = m1h.group(1)
            if prefix1 not in _NON_NAME_1CHAR_STEMS:
                stems.add(prefix1)
            continue

        m1s = _FULLNAME_1KANJI_SURNAME_RE.match(cleaned)
        if m1s and m1s.group(1) in _COMMON_1CHAR_SURNAMES:
            stems.add(m1s.group(1))

        m2 = _FULLNAME_2KANJI_RE.match(cleaned)
        if m2:
            prefix2 = m2.group(1)
            if "々" not in prefix2 and prefix2 not in _NON_NAME_MULTI_STEMS:
                stems.add(prefix2)
        if len(cleaned) >= 4:
            m3 = _FULLNAME_3KANJI_RE.match(cleaned)
            if m3:
                prefix3 = m3.group(1)
                if prefix3 not in _NON_NAME_MULTI_STEMS:
                    stems.add(prefix3)

    return sorted(stems, key=lambda s: (-len(s), s))


def _propagate_doc_persons(text: str, resolved_matches: list[SpanMatch]) -> list[SpanMatch]:
    """同一文書内の既出 PERSON（およびフルネーム先頭姓）を、未検出の敬称付き出現箇所へ非破壊補完する.

    既存の確定スパンと一切重複しない箇所のみ追加するため、他の検出結果（電話・メール・住所等）を
    縮小・上書きする副作用は構造上発生しない。
    """
    stems = _extract_doc_person_stems(resolved_matches)
    if not stems:
        return resolved_matches

    stem_alt = "|".join(re.escape(s) for s in stems)
    pattern = re.compile(
        rf"(?<![一-龥々ァ-ヴーA-Za-z])({stem_alt})(?=[ \u3000]?{_PROPAGATION_HONORIFICS})"
    )
    index = _DisjointSpanIndex(resolved_matches)
    for m in pattern.finditer(text):
        start, end = m.start(1), m.end(1)
        index.try_add(
            SpanMatch(
                start=start,
                end=end,
                entity_type="PERSON",
                score=0.85,
                text=m.group(1),
                source="doc_person_propagation",
            )
        )
    return index.items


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
        global _SHARED_PRESIDIO_CACHE
        with _SHARED_PRESIDIO_LOCK:
            if _SHARED_PRESIDIO_CACHE is not None:
                self._analyzer, self.engine_mode = _SHARED_PRESIDIO_CACHE
                return

            try:
                from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
                from presidio_analyzer.nlp_engine import NlpEngineProvider
                from presidio_analyzer.predefined_recognizers import SpacyRecognizer
            except ImportError as exc:
                _LOG.warning("Presidio import failed; falling back to regex+dict mode: %s", exc)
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

                analyzer = AnalyzerEngine(
                    nlp_engine=nlp_engine,
                    registry=registry,
                    supported_languages=["ja"],
                )
                mode = "presidio+spacy(ja_core_news_md)+regex+dict"
                _SHARED_PRESIDIO_CACHE = (analyzer, mode)
                self._analyzer = analyzer
                self.engine_mode = mode
            except Exception as exc:
                _LOG.warning("Presidio/spaCy initialization failed; falling back to regex+dict mode: %s", exc)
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
        resolved = _resolve_overlaps(raw_matches)
        return _propagate_doc_persons(text, resolved)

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
                tag = format_anonymized_tag(m.entity_type, cnt)
                value_to_tag[key] = tag
                tag_to_value[tag] = m.text
            else:
                tag = value_to_tag[key]

            entity_counts[m.entity_type] = entity_counts.get(m.entity_type, 0) + 1
            replacements.append((m.start, m.end, tag))

        # 前方チャンク結合により O(N + K) で置換済み文字列を構築
        chunks: list[str] = []
        cursor = 0
        for start, end, tag in replacements:
            if start > cursor:
                chunks.append(text[cursor:start])
            chunks.append(tag)
            cursor = end
        if cursor < len(text):
            chunks.append(text[cursor:])
        buf = "".join(chunks)

        return AnonymizeResult(
            original_text=text,
            anonymized_text=buf,
            matches=matches,
            mapping=tag_to_value,
            entity_counts=entity_counts,
            engine_mode=self.engine_mode,
        )
