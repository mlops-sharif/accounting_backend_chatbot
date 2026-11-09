"""Character normalization for Persian standards text.

Legal wording is kept intact. This module does not lemmatize or stem: those
steps would change the binding text of a standard. The transforms match the
character-level part of Hazm's normalizer (Yeh, Kaf, digits, ZWNJ, spaces).
"""

from __future__ import annotations

import re

ARABIC_YEH = "\u064a"  # ي
ARABIC_ALEF_MAKSURA = "\u0649"  # ى
PERSIAN_YEH = "\u06cc"  # ی
ARABIC_KAF = "\u0643"  # ك
PERSIAN_KAF = "\u06a9"  # ک
ZWNJ = "\u200c"

ARABIC_INDIC_DIGITS = "٠١٢٣٤٥٦٧٨٩"
PERSIAN_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
ASCII_DIGITS = "0123456789"

_ARABIC_TO_PERSIAN_DIGITS = str.maketrans(ARABIC_INDIC_DIGITS, PERSIAN_DIGITS)
_PERSIAN_TO_ASCII_DIGITS = str.maketrans(PERSIAN_DIGITS + ARABIC_INDIC_DIGITS, ASCII_DIGITS * 2)
_ASCII_TO_PERSIAN_DIGITS = str.maketrans(ASCII_DIGITS, PERSIAN_DIGITS)

_MULTI_SPACE = re.compile(r"[ \t]{2,}")
_MULTI_ZWNJ = re.compile(rf"{ZWNJ}{{2,}}")
_SPACE_ZWNJ = re.compile(rf"[ \t]+{ZWNJ}|{ZWNJ}[ \t]+")
_NBSP = "\u00a0"


def normalize(text: str) -> str:
    """Return text with Persian Yeh/Kaf, Persian digits, and tidy ZWNJ/spaces."""
    if not text:
        return ""
    text = text.replace(_NBSP, " ")
    text = text.replace(ARABIC_YEH, PERSIAN_YEH).replace(ARABIC_ALEF_MAKSURA, PERSIAN_YEH)
    text = text.replace(ARABIC_KAF, PERSIAN_KAF)
    text = text.translate(_ARABIC_TO_PERSIAN_DIGITS)
    text = _MULTI_ZWNJ.sub(ZWNJ, text)
    text = _SPACE_ZWNJ.sub(ZWNJ, text)
    text = _MULTI_SPACE.sub(" ", text)
    return text.strip()


def digits_to_ascii(text: str) -> str:
    return text.translate(_PERSIAN_TO_ASCII_DIGITS)


def digits_to_persian(text: str) -> str:
    return digits_to_ascii(text).translate(_ASCII_TO_PERSIAN_DIGITS)


def canonical_heading(text: str) -> str:
    """Heading key: Persian letters, spaces instead of ZWNJ, collapsed whitespace.

    Tatweel (ـ) is removed so headings such as مقدمـه match مقدمه.
    """
    cleaned = normalize(text).replace(ZWNJ, " ").replace("\u0640", "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" \t:：.-–—")
    return cleaned
