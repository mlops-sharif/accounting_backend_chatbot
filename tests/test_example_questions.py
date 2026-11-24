import json

import pytest

from shared.example_questions import load_example_questions


def test_loader_reads_question_strings_and_skips_blanks(tmp_path) -> None:
    path = tmp_path / "example_questions.json"
    path.write_text(
        json.dumps(
            {
                "questions": [
                    "  سوال اول؟  ",
                    "",
                    {"question": "سوال دوم؟"},
                    "سوال اول؟",
                    3,
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    assert load_example_questions(tmp_path) == ["سوال اول؟", "سوال دوم؟"]


def test_loader_accepts_a_bare_list(tmp_path) -> None:
    (tmp_path / "example_questions.json").write_text('["یکی؟"]', encoding="utf-8")
    assert load_example_questions(tmp_path) == ["یکی؟"]


def test_loader_returns_empty_when_the_file_is_missing(tmp_path) -> None:
    assert load_example_questions(tmp_path) == []


def test_loader_rejects_invalid_json(tmp_path) -> None:
    (tmp_path / "example_questions.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid JSON"):
        load_example_questions(tmp_path)
