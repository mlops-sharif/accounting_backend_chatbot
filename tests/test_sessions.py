import fakeredis

from shared.registry import discover_chatbots
from shared.sessions import SessionStore, build_turn, stage_view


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
            "scope_usage": {"prompt_tokens": 10, "completion_tokens": 0, "total_tokens": 10, "estimated": True},
            "scope_rerank_usage": {"prompt_tokens": 5, "completion_tokens": 0, "total_tokens": 5, "estimated": True},
            "retrieved_clauses": [{}, {}],
            "full_usage": {"prompt_tokens": 20, "completion_tokens": 0, "total_tokens": 20, "estimated": True},
            "clauses": [{}],
            "rerank_model": "jina",
            "rerank_usage": {"prompt_tokens": 8, "completion_tokens": 0, "total_tokens": 8, "estimated": True},
            "final_chunks": 8,
            "score_floor": 0.2,
            "plan_usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
            "answer": "پاسخ",
            "answer_agent": "audit-standards-answer",
            "answer_usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
            "standard_ids": ["acc-10"],
            "full_retrieval_calls": 1,
        },
    )
    assert turn["usage"]["total_tokens"] == 53
    assert turn["usage"]["stages"]["analyzing"]["total_tokens"] == 3
    assert turn["usage"]["stages"]["dataset_a"]["total_tokens"] == 10
    assert turn["usage"]["stages"]["rerank_scope"]["total_tokens"] == 5
    assert turn["usage"]["stages"]["dataset_b"]["total_tokens"] == 20
    assert turn["usage"]["stages"]["rerank"]["total_tokens"] == 8
    assert turn["usage"]["stages"]["answer"]["total_tokens"] == 7
    assert turn["usage"]["models"]["embedding"]["dataset_a"]["tokens"]["total_tokens"] == 10
    assert turn["usage"]["models"]["embedding"]["dataset_b"]["tokens"]["total_tokens"] == 20
    assert turn["usage"]["models"]["embedding"]["tokens"]["total_tokens"] == 30
    assert turn["usage"]["models"]["reranker"]["dataset_a"]["tokens"]["total_tokens"] == 5
    assert turn["usage"]["models"]["reranker"]["dataset_b"]["tokens"]["total_tokens"] == 8
    assert turn["usage"]["models"]["llm"]["tokens"]["total_tokens"] == 10
    assert turn["dataset_a"]["tokens"]["total_tokens"] == 10
    assert turn["dataset_a"]["count"] == 1
    assert turn["dataset_b"]["count"] == 2
    assert turn["dataset_b"]["tokens"]["total_tokens"] == 20
    assert turn["answer"]["tokens"]["total_tokens"] == 7
    assert turn["rerank"]["clauses"]
    assert turn["rerank"]["count"] == 1
    assert turn["rerank"]["final_chunks"] == 8
    assert turn["rerank"]["score_floor"] == 0.2


def test_failed_stage_view_marks_the_last_step() -> None:
    rows = stage_view(
        "failed",
        [
            {"state": "started", "at": "t1"},
            {"state": "analyzing", "at": "t1b"},
            {"state": "retrieving_scope", "at": "t2"},
            {"state": "failed", "at": "t3"},
        ],
    )
    assert [row["status"] for row in rows] == [
        "done",
        "done",
        "done",
        "pending",
        "pending",
        "pending",
        "pending",
        "pending",
        "pending",
        "failed",
    ]
    assert rows[-1]["at"] == "t3"
    assert rows[1]["label"] == "تحلیل نیازها"
    assert rows[2]["label"] == "مجموعه الف"


def test_build_turn_includes_plan_gather_check() -> None:
    turn = build_turn(
        question="سوال",
        final={
            "intent": "locate_rule",
            "needs": [{"id": "n1", "kind": "other", "query": "سوال", "status": "satisfied"}],
            "plan_usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            "gather_rounds": [
                {
                    "round": 1,
                    "tool_calls": [{"tool": "route_standards", "need_id": "n1", "hit_count": 1}],
                    "dataset_b_calls": 1,
                    "standard_ids": ["acc-10"],
                    "clause_count": 1,
                }
            ],
            "max_rounds": 2,
            "check_round": 1,
            "satisfied_need_ids": ["n1"],
            "open_need_ids": [],
            "scope_chunks": [{}],
            "retrieved_clauses": [{}],
            "clauses": [{}],
            "standard_ids": ["acc-10"],
            "full_retrieval_calls": 1,
            "answer": "پاسخ",
            "answer_agent": "audit-standards-answer",
            "answer_usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
        },
    )
    assert turn["plan"]["intent"] == "locate_rule"
    assert turn["plan"]["count"] == 1
    assert turn["gather"]["count"] == 1
    assert turn["gather"]["max_rounds"] == 2
    assert turn["check"]["satisfied_need_ids"] == ["n1"]
    assert turn["usage"]["stages"]["analyzing"]["total_tokens"] == 2
    assert turn["usage"]["stages"]["answer"]["total_tokens"] == 7
    assert turn["usage"]["stages"]["dataset_a"] is None
    assert turn["usage"]["stages"]["dataset_b"] is None
    assert turn["usage"]["models"]["llm"]["tokens"]["total_tokens"] == 9
    assert turn["usage"]["models"]["llm"]["analyzing"]["tokens"]["total_tokens"] == 2
    assert turn["usage"]["models"]["embedding"]["dataset_a"]["tokens"] is None
    assert turn["usage"]["models"]["embedding"]["dataset_b"]["tokens"] is None
    assert turn["usage"]["total_tokens"] == 9


def test_set_state_appends_progress_in_order() -> None:
    store = SessionStore(fakeredis.FakeRedis(decode_responses=True), ttl_seconds=100)
    doc = store.create(user_id="user-1", chatbot_id="bot-1")
    store.set_state(doc["id"], "started")
    store.set_state(doc["id"], "retrieving_scope")
    saved = store.require(doc["id"])
    assert [item["state"] for item in saved["progress"]] == ["started", "retrieving_scope"]
    assert saved["progress"][0]["at"] <= saved["progress"][1]["at"]

    store.append_message(doc["id"], "user", "سوال")
    assert store.require(doc["id"])["history"][0]["created_at"]

    turn = build_turn(
        question="سوال",
        final={"answer": "پاسخ", "answer_usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}},
    )
    store.set_state(doc["id"], "completed")
    store.save_turn(doc["id"], turn)
    assert store.require(doc["id"])["progress"] == []
    stored = store.turns(doc["id"])[0]
    assert [item["state"] for item in stored["progress"]] == ["started", "retrieving_scope", "completed"]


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

    idle = store.create(user_id="user-1", chatbot_id="bot-1")
    assert store.remaining_ttl(idle["id"]) is not None
    store.delete(idle["id"])
    assert store.get(idle["id"]) is None

    store.redis.delete(key)
    assert store.list_all() == []
    assert store.redis.zcard("admin:sessions") == 0
    assert store.list_for_user("user-1") == []
