"""Separate suggested next questions from the answer the reader sees."""

from __future__ import annotations

import re

# The answer prompt asks for this marker. A markdown heading is accepted when the model copies «### منابع».
_MARKER = re.compile(r"(?m)<<<\s*پرسش‌های بعدی\s*>>>|^#{1,3}[ \t]*پرسش‌های بعدی[ \t]*$")
_BULLET = re.compile(r"^(?:[-*•]+|[0-9۰-۹]+[.)])\s*")
_HEADING = re.compile(r"^#{0,3}\s*پرسش‌های بعدی\s*$|^<<<\s*پرسش‌های بعدی\s*>>>$")
_MAX_FOLLOWUPS = 3


def split_followups(text: str, *, limit: int = _MAX_FOLLOWUPS) -> tuple[str, list[str]]:
    """Return the visible answer and the next questions that followed the marker."""
    if not text:
        return "", []
    match = _MARKER.search(text)
    if match is None:
        return text.strip(), []
    answer = text[: match.start()].strip()
    questions: list[str] = []
    for raw in text[match.end() :].splitlines():
        line = raw.strip().strip("`")
        if not line or line.startswith("```") or _HEADING.fullmatch(line):
            continue
        line = _BULLET.sub("", line).strip().strip("«»\"'")
        if not line or line in questions:
            continue
        questions.append(line)
        if len(questions) >= limit:
            break
    return answer, questions
