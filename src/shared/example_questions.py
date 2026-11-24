"""Starter questions for a new chat. One JSON file per chatbot, next to its config."""

from __future__ import annotations

import json
from pathlib import Path

EXAMPLE_QUESTIONS_FILE = "example_questions.json"


def load_example_questions(config_dir: Path) -> list[str]:
    """Read ``example_questions.json``. A missing file means this bot has no starters.

    The file is either ``{"questions": ["..."]}`` or a list of those strings.
    An object item may use ``question`` instead of a bare string.
    """
    path = config_dir / EXAMPLE_QUESTIONS_FILE
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path.name} is not valid JSON") from exc
    if isinstance(payload, dict):
        raw = payload.get("questions")
    elif isinstance(payload, list):
        raw = payload
    else:
        raise ValueError(f"{path.name} must be a list of questions or an object with questions")
    if not isinstance(raw, list):
        raise ValueError(f"{path.name} questions must be a list")
    questions: list[str] = []
    for item in raw:
        if isinstance(item, str):
            text = item.strip()
        elif isinstance(item, dict):
            text = str(item.get("question") or "").strip()
        else:
            continue
        if text and text not in questions:
            questions.append(text)
    return questions
