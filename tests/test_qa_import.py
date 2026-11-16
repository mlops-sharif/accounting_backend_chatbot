from shared.qa.import_bank import merge_documents, parse_qa_payload, question_hash


def test_parse_qa_payload_rejects_non_array() -> None:
    try:
        parse_qa_payload('{"document_name":"acc-1.md"}')
    except ValueError as exc:
        assert "array" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_merge_documents_dedupes_questions_and_duplicate_blocks() -> None:
    payload = [
        {
            "document_name": "acc-1.md",
            "qa_pairs": [
                {"question": "سوال یک", "answer": "پاسخ یک", "difficulty": 1},
                {"question": "سوال یک", "answer": "پاسخ تکراری", "difficulty": 2},
            ],
        },
        {
            "document_name": "acc-1.md",
            "qa_pairs": [{"question": "سوال دو", "answer": "پاسخ دو", "difficulty": 3}],
        },
    ]
    merged = merge_documents(payload)
    assert list(merged) == ["acc-1.md"]
    assert len(merged["acc-1.md"]) == 2
    assert merged["acc-1.md"][0]["reference_answer"] == "پاسخ یک"
    assert merged["acc-1.md"][1]["difficulty"] == 3
    assert question_hash("سوال یک") == question_hash(" سوال یک ")


def test_merge_documents_skips_empty_pairs() -> None:
    merged = merge_documents(
        [{"document_name": "acc-2.md", "qa_pairs": [{"question": "", "answer": "x"}, {"question": "q", "answer": ""}]}]
    )
    assert merged == {}
