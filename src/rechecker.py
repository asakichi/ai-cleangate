"""別方式（独立した厳格正規表現＋地元辞書＋敬称チェック）による出力前再検査."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from src.dictionary import RECHECK_HONORIFIC_TERM_PATTERN, LocalDictionary


@dataclass
class RecheckWarning:
    rule_name: str
    matched_text: str
    start: int
    end: int
    message: str


# 匿名化エンジンとは独立した厳格チェックパターン（事前コンパイル）
RECHECK_PATTERNS: list[tuple[str, str, str]] = [
    (
        "REMAINING_PHONE",
        r"(?<!\d)0\d{1,4}-\d{1,4}-\d{3,4}(?!\d)|(?<!\d)0[789]0\d{8}(?!\d)",
        "電話番号らしき数値が残存しています。",
    ),
    (
        "REMAINING_EMAIL",
        r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}",
        "メールアドレスが残存しています。",
    ),
    (
        "REMAINING_POSTAL",
        r"〒\s?\d{3}-\d{4}|(?<!\d)\d{3}-\d{4}(?!\d)",
        "郵便番号が残存しています。",
    ),
    (
        "REMAINING_12DIGITS",
        r"(?<!\d)\d{12}(?!\d)|(?<!\d)\d{4}[-\s]\d{4}[-\s]\d{4}(?!\d)",
        "マイナンバー（12桁）疑いの数値が残存しています。",
    ),
    (
        "REMAINING_HONORIFIC_NAME",
        rf"(?<!\]){RECHECK_HONORIFIC_TERM_PATTERN}",
        "敬称付きの未マスク人名疑いが残存しています。",
    ),
    (
        "REMAINING_PREFECTURE_CITY",
        r"(?:北海道|東京都|(?:京都|大阪)府|.{2,3}県)[^\s、。,.\n]{1,10}(?:市|区|町|村)",
        "都道府県・市区町村を含む住所表現が残存しています。",
    ),
]

_COMPILED_RECHECK_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (rule_name, re.compile(pattern), msg)
    for rule_name, pattern, msg in RECHECK_PATTERNS
]


def recheck_anonymized_text(
    text: str,
    local_dict_source: Path | LocalDictionary,
) -> list[RecheckWarning]:
    """匿名化済みテキストに対して独立方式の再検査を実施し、警告リストを返す."""
    if not text:
        return []

    dictionary = (
        local_dict_source
        if isinstance(local_dict_source, LocalDictionary)
        else LocalDictionary(local_dict_source)
    )
    honorific_exclusions = dictionary.recheck_exclusion_terms

    warnings: list[RecheckWarning] = []
    for rule_name, pattern, msg in _COMPILED_RECHECK_PATTERNS:
        for m in pattern.finditer(text):
            matched = m.group(0)
            if rule_name == "REMAINING_HONORIFIC_NAME" and matched in honorific_exclusions:
                continue
            warnings.append(
                RecheckWarning(
                    rule_name=rule_name,
                    matched_text=matched,
                    start=m.start(),
                    end=m.end(),
                    message=msg,
                )
            )

    for cat, pattern in dictionary.compiled_patterns().items():
        for m in pattern.finditer(text):
            warnings.append(
                RecheckWarning(
                    rule_name=f"REMAINING_LOCAL_DICT({cat})",
                    matched_text=m.group(0),
                    start=m.start(),
                    end=m.end(),
                    message=f"地元辞書の語句（{cat}）が残存しています。",
                )
            )

    warnings.sort(key=lambda w: w.start)
    return warnings
