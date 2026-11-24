import httpx

from chatbots.audit_standards.followups import split_followups
from chatbots.audit_standards.manifest import CONFIG_DIR
from chatbots.audit_standards.retrieval import answer_model
from shared.ragflow_config import load_answer_agent
from shared.sessions import build_turn


def test_split_followups_keeps_the_answer_and_the_next_questions() -> None:
    prose = "پاسخ کوتاه.\n\n### منابع\n\n- **بند ۳** — استاندارد\n"
    raw = prose + "<<<پرسش‌های بعدی>>>\n- پرسش اول؟\n- پرسش دوم؟\n- پرسش سوم؟\n- پرسش چهارم؟\n"
    answer, followups = split_followups(raw)
    assert answer == prose.strip()
    assert followups == ["پرسش اول؟", "پرسش دوم؟", "پرسش سوم؟"]
    assert "پرسش" not in answer


def test_split_followups_accepts_a_markdown_heading() -> None:
    answer, followups = split_followups("متن\n\n### پرسش‌های بعدی\n۱. سوال الف؟\n")
    assert answer == "متن"
    assert followups == ["سوال الف؟"]


def test_split_followups_leaves_an_answer_without_a_marker() -> None:
    answer, followups = split_followups("فقط پاسخ")
    assert answer == "فقط پاسخ"
    assert followups == []


def test_answer_prompt_asks_for_a_separate_followup_block() -> None:
    agent = load_answer_agent(CONFIG_DIR)
    assert "<<<پرسش‌های بعدی>>>" in agent.system_prompt


def test_answer_model_returns_followups_apart_from_the_prose(monkeypatch) -> None:
    monkeypatch.setenv("ANSWER_BASE_URL", "https://example.test")
    monkeypatch.setenv("ANSWER_API_KEY", "key")
    monkeypatch.setenv("ANSWER_MODEL", "answer-test")

    def post(url, headers, json, timeout):
        assert url == "https://example.test/chat/completions"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "پاسخ نهایی\n\n<<<پرسش‌های بعدی>>>\n- شناسایی کمک بلاعوض چگونه است؟\n"
                        }
                    }
                ],
                "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6},
            },
        )

    monkeypatch.setattr(httpx, "post", post)
    text, usage, followups = answer_model(
        load_answer_agent(CONFIG_DIR),
        question="سوال",
        standard_ids=[],
        clauses=[],
    )
    assert text == "پاسخ نهایی"
    assert followups == ["شناسایی کمک بلاعوض چگونه است؟"]
    assert usage["total_tokens"] == 6


def test_build_turn_stores_followups_on_the_answer() -> None:
    turn = build_turn(
        question="سوال",
        final={"answer": "پاسخ", "followups": ["  یکی؟ ", "یکی؟", "دو؟", "", "سه؟", "چهار؟"]},
    )
    assert turn["answer"]["followups"] == ["یکی؟", "دو؟", "سه؟"]
