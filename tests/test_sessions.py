import fakeredis

from shared.registry import discover_chatbots
from shared.sessions import SessionStore, build_turn


def test_registry_exposes_the_stable_standards_id() -> None:
    bots = discover_chatbots()
    assert len(bots) == 1
    manifest = bots[0].manifest
    assert manifest.id == "d78b0306-02d0-4439-a9f3-3dc2a465dc11"
    assert manifest.slug == "audit-standards"
    assert manifest.dataset_scope == "audit-standards-scope"
    assert manifest.dataset_full == "audit-standards-full"


def test_turn_totals_only_reported_tokens() -> None:
    turn = build_turn(
        question="سوال",
        final={
            "scope_chunks": [{}],
            "scope_usage": None,
            "retrieved_clauses": [{}, {}],
            "full_usage": None,
            "clauses": [{}],
            "rerank_model": "jina",
            "rerank_usage": None,
            "answer": "پاسخ",
            "answer_agent": "audit-standards-answer",
            "answer_usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
            "standard_ids": ["acc-10"],
            "full_retrieval_calls": 1,
        },
    )
    assert turn["usage"]["total_tokens"] == 7
    assert turn["dataset_a"]["tokens"] is None
    assert turn["dataset_a"]["count"] == 1
    assert turn["dataset_b"]["count"] == 2
    assert turn["answer"]["tokens"]["total_tokens"] == 7
    assert turn["rerank"]["clauses"]


def test_session_ttl_refreshes_and_expired_indexes_are_dropped() -> None:
    store = SessionStore(fakeredis.FakeRedis(decode_responses=True), ttl_seconds=100)
    doc = store.create(user_id="user-1", chatbot_id="bot-1")
    key = SessionStore._session_key(doc["id"])
    assert store.redis.ttl(key) > 50
    store.redis.expire(key, 10)
    store.set_state(doc["id"], "routing")
    assert store.redis.ttl(key) > 10

    turn = build_turn(
        question="سوال",
        final={"answer": "پاسخ", "answer_usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}},
    )
    store.save_turn(doc["id"], turn)
    saved = store.require(doc["id"])
    assert saved["usage"]["total_tokens"] == 2
    assert store.redis.ttl(SessionStore._turn_key(doc["id"], turn["id"])) > 50

    store.redis.delete(key)
    assert store.list_all() == []
    assert store.redis.zcard("admin:sessions") == 0
    assert store.list_for_user("user-1") == []
