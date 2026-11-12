"""Detect intra-document Persian clause references and expand ranges."""

from __future__ import annotations

import re
from dataclasses import dataclass

from chatbots.audit_standards.preprocess.persian_normalizer import digits_to_ascii, digits_to_persian, normalize

LETTER_TOKEN = r"(?:الف|ا|ب|پ|ت|ث|ج|چ|ح|خ|د|ذ|ر|ز|ژ|س|ش|ص|ض|ط|ظ|ع|غ|ف|ق|ک|گ|ل|م|ن|و|ه|ی)"
_RANGE_WORD = r"(?:الی|تا|لغایت)"
_MAX_RANGE = 25
_T_GAP = r"[\s\u200c\-ـ–—]*"

# Longer spans are registered first so a range wins over the single clause inside it.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "appendix_range",
        re.compile(
            rf"بندهای\s*({LETTER_TOKEN}){_T_GAP}(\d+)\s*{_RANGE_WORD}\s*\1{_T_GAP}(\d+)"
        ),
    ),
    (
        "range_to_band",
        re.compile(rf"بند(?:های)?\s*(\d+)\s*{_RANGE_WORD}\s*بند\s*(\d+)"),
    ),
    (
        "range",
        re.compile(rf"بندهای\s*(\d+)\s*{_RANGE_WORD}\s*(\d+)"),
    ),
    (
        "pair",
        re.compile(r"بندهای\s*(\d+)\s*و\s*(\d+)"),
    ),
    (
        "list",
        re.compile(r"بندهای\s*(\d+(?:\s*[،,]\s*\d+)+(?:\s*و\s*\d+)?)"),
    ),
    (
        "lettered",
        re.compile(rf"بند\s*(\d+)\s*[-ـ]\s*({LETTER_TOKEN})"),
    ),
    (
        "lettered_paren",
        re.compile(rf"بند\s*(\d+)\s*\(\s*({LETTER_TOKEN})\s*\)"),
    ),
    (
        "application_range",
        re.compile(rf"(?<![آ-ی])ت{_T_GAP}(\d+)\s*{_RANGE_WORD}\s*ت{_T_GAP}(\d+)"),
    ),
    (
        "appendix",
        re.compile(rf"بند\s*({LETTER_TOKEN}){_T_GAP}(\d+)"),
    ),
    (
        "application",
        re.compile(rf"(?<![آ-ی])ت{_T_GAP}(\d+)"),
    ),
    (
        "single",
        re.compile(r"بند(?:های)?\s*(\d+)"),
    ),
)


@dataclass(frozen=True)
class ClauseRef:
    label: str


def format_clause_label(
    number: int,
    letter: str | None = None,
    appendix: str | None = None,
) -> str:
    digits = digits_to_persian(str(number))
    if appendix == "ت":
        return f"ت {digits}"
    if appendix:
        return f"بند {appendix}{digits}"
    if letter:
        return f"بند {digits} ({letter})"
    return f"بند {digits}"


def render_cross_ref_tag(labels: list[str]) -> str:
    body = "، ".join(f"[{label}]" for label in labels)
    return f"> **ارجاعات درون‌متنی:** {body}"


def _expand_range(start: int, end: int) -> list[int]:
    if end < start:
        start, end = end, start
    if end - start > _MAX_RANGE:
        return [start, end]
    return list(range(start, end + 1))


def _labels_from_match(kind: str, match: re.Match[str]) -> list[str]:
    if kind in {"appendix_range", "application_range"}:
        if kind == "application_range":
            letter, start_s, end_s = "ت", match.group(1), match.group(2)
        else:
            letter, start_s, end_s = match.group(1), match.group(2), match.group(3)
        return [format_clause_label(n, appendix=letter) for n in _expand_range(int(start_s), int(end_s))]
    if kind in {"range", "range_to_band"}:
        return [format_clause_label(n) for n in _expand_range(int(match.group(1)), int(match.group(2)))]
    if kind == "pair":
        return [format_clause_label(int(match.group(1))), format_clause_label(int(match.group(2)))]
    if kind == "list":
        numbers = [int(item) for item in re.findall(r"\d+", match.group(1))]
        return [format_clause_label(n) for n in numbers]
    if kind in {"lettered", "lettered_paren"}:
        return [format_clause_label(int(match.group(1)), letter=match.group(2))]
    if kind == "appendix":
        return [format_clause_label(int(match.group(2)), appendix=match.group(1))]
    if kind == "application":
        return [format_clause_label(int(match.group(1)), appendix="ت")]
    return [format_clause_label(int(match.group(1)))]


def extract_cross_refs(text: str) -> list[str]:
    """Return clause labels referenced by ``text``, in reading order, without duplicates."""
    if not text:
        return []
    ascii_text = digits_to_ascii(normalize(text))
    found: list[tuple[int, int, list[str]]] = []
    for kind, pattern in _PATTERNS:
        for match in pattern.finditer(ascii_text):
            found.append((match.start(), match.end(), _labels_from_match(kind, match)))
    found.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    occupied: list[tuple[int, int]] = []
    labels: list[str] = []
    seen: set[str] = set()
    for start, end, group in found:
        if any(not (end <= prev_start or start >= prev_end) for prev_start, prev_end in occupied):
            continue
        occupied.append((start, end))
        for label in group:
            if label not in seen:
                seen.add(label)
                labels.append(label)
    return labels
