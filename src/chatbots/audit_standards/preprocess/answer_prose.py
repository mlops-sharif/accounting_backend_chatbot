"""Spacing cleanup for Persian answers. Not used on standards text.

Models split one word with a space or a نیم‌فاصله, and they glue the verb
prefix می to the stem. This pass repairs those patterns. It does not rewrite
wording.
"""

from __future__ import annotations

import re

from chatbots.audit_standards.preprocess.persian_normalizer import ZWNJ, normalize

_LETTER = "ءآأؤئابةتثجحخدذرزژسشصضطظعغفقکگلمنوهی"
_VERB_SUFFIXES = ("ند", "ید", "یم", "د", "ت", "م", "ی", "ه")
_TAVAN_TAILS = frozenset({"", "م", "ی", "د", "ه", "ند", "ید", "یم"})
_NOT_VERBS = frozenset(
    {
        "میلاد",
        "میزان",
        "میوه",
        "میدان",
        "میانه",
        "میراث",
        "مینو",
        "مینا",
        "میز",
        "میل",
        "میله",
        "میکروب",
        "میکرون",
        "میخ",
        "میگو",
        "میمون",
        "میهن",
        "میقات",
        "میثاق",
        "میعاد",
        "میسر",
        "میسور",
        "میکده",
        "میخانه",
        "میهمان",
        "میهمانی",
        "میزبان",
        "میزبانی",
        "میان",
        "مین",
        "میمه",
    }
)
_SILENT_HE = ("بیمه", "هزینه", "سرمایه", "ذخیره")
# Longer suffixes first. The suffix must end the word, so «بیمه این» stays two words.
_HE_SUFFIX = "شدگانی|شدگان|شدهای|شده|شد|هایی|های|ها|گذاری|گذار|گزاران|گزار|گران|گر|ای"

_MI_SPACE = re.compile(rf"(?<![{_LETTER}{ZWNJ}])(ن?می)[ \t]+(?=[{_LETTER}])")
_MI_GLUED = re.compile(
    rf"(?<![{_LETTER}{ZWNJ}])"
    rf"(?P<pre>فرو|فرا|باز|پیش|بر|در|وا)?"
    rf"(?P<mi>ن?می)"
    rf"(?P<rest>[{_LETTER}]{{2,}})"
    rf"(?![{_LETTER}{ZWNJ}])"
)
_NE_SPLIT = re.compile(
    rf"(?<![{_LETTER}])ن[ \t{ZWNJ}]+"
    rf"(?=شد|کرد|داد|بود|گشت|گفت|نوشت|دید|رفت|آمد|ساخت|یافت|گذاشت|گرفت|داشت|خواست|"
    rf"ماند|خواند|شناخت|پرداخت|رسید|گردید|پذیرفت|شمرد|بست|شکست|خورد|برد|آورد|باشد|باش)"
)
_NE_AST = re.compile(rf"(?<![{_LETTER}])ن[ \t]+است(?![{_LETTER}])")
_HAYI = re.compile(rf"(?<![{_LETTER}{ZWNJ}])([{_LETTER}]{{2,}})هایی(?![{_LETTER}{ZWNJ}])")
_TANHA = re.compile(rf"(?<![{_LETTER}])تن{ZWNJ}ها(?![{_LETTER}])")
_TANHAYI = re.compile(rf"(?<![{_LETTER}])تن{ZWNJ}هایی(?![{_LETTER}])")
_SPACE_BEFORE_PUNCT = re.compile(r"[ \t]+(?=[،.:؛؟!\)\]\}»])")
_ZWNJ_BEFORE_PUNCT = re.compile(rf"{ZWNJ}+(?=[،.:؛؟!\)\]\}}»])")


def tidy_answer_prose(text: str) -> str:
    """Join broken prefixes and drop a نیم‌فاصله that splits one word."""
    if not text:
        return ""
    cleaned = text.replace("\u200b", "").replace("\u200d", "").replace("\ufeff", "")
    cleaned = normalize(cleaned)
    cleaned = _NE_AST.sub("نیست", cleaned)
    cleaned = _NE_SPLIT.sub("ن", cleaned)
    cleaned = _MI_SPACE.sub(lambda match: match.group(1) + ZWNJ, cleaned)
    cleaned = _MI_GLUED.sub(_join_mi, cleaned)
    cleaned = _TANHAYI.sub("تنهایی", cleaned)
    cleaned = _TANHA.sub("تنها", cleaned)
    cleaned = _HAYI.sub(_join_hayi, cleaned)
    cleaned = _fix_silent_he(cleaned)
    cleaned = _ZWNJ_BEFORE_PUNCT.sub("", cleaned)
    cleaned = _SPACE_BEFORE_PUNCT.sub("", cleaned)
    return normalize(cleaned)


def _has_verb_suffix(rest: str) -> bool:
    if len(rest) < 2:
        return False
    return any(rest.endswith(suffix) and len(rest) > len(suffix) for suffix in _VERB_SUFFIXES)


def _is_verb_rest(rest: str) -> bool:
    if rest.startswith("لی"):
        return False
    if rest.startswith("توان"):
        tail = rest[4:]
        return tail in _TAVAN_TAILS or _has_verb_suffix(tail)
    return _has_verb_suffix(rest)


def _join_mi(match: re.Match[str]) -> str:
    pre = match.group("pre") or ""
    mi = match.group("mi")
    rest = match.group("rest")
    token = mi + rest
    if token in _NOT_VERBS or (pre + token) in _NOT_VERBS or not _is_verb_rest(rest):
        return match.group(0)
    return pre + mi + ZWNJ + rest


def _join_hayi(match: re.Match[str]) -> str:
    stem = match.group(1)
    if len(stem) < 3:
        return match.group(0)
    return stem + ZWNJ + "هایی"


def _fix_silent_he(text: str) -> str:
    for word in _SILENT_HE:
        stem = word[:-1]
        text = text.replace(stem + ZWNJ + "های", word + ZWNJ + "ای")
        text = re.sub(rf"{word}[ \t{ZWNJ}]+(?=(?:{_HE_SUFFIX})(?![{_LETTER}]))", word + ZWNJ, text)
        text = re.sub(rf"{word}(?=(?:{_HE_SUFFIX})(?![{_LETTER}]))", word + ZWNJ, text)
    return text
