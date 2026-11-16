import uuid

import fakeredis
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from shared.api.app import app
from shared.api.deps import get_db, get_store
from shared.auth import hash_password
from shared.db import Base
from shared.models import User
from shared.sessions import SessionStore, build_turn

CHATBOT_ID = "d78b0306-02d0-4439-a9f3-3dc2a465dc11"


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-secret-key-with-32-bytes-min")
    monkeypatch.setenv("CHATBOT_AUTO_MIGRATE", "0")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = factory()
    admin = User(
        id=uuid.uuid4(),
        username="admin",
        password_hash=hash_password("secret-pass"),
        full_name="Admin",
        role="admin",
        is_active=True,
    )
    member = User(
        id=uuid.uuid4(),
        username="user",
        password_hash=hash_password("secret-pass"),
        full_name="User",
        role="user",
        is_active=True,
    )
    db.add(admin)
    db.add(member)
    db.commit()
    db.close()
    store = SessionStore(fakeredis.FakeRedis(decode_responses=True), ttl_seconds=100)

    def override_db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_store] = lambda: store
    with TestClient(app) as test_client:
        test_client.store = store
        yield test_client
    app.dependency_overrides.clear()


def _login(client: TestClient, username: str) -> dict[str, str]:
    response = client.post("/api/auth/login", json={"username": username, "password": "secret-pass"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_login_lists_chatbots_and_admin_reads_traces(client: TestClient) -> None:
    admin_headers = _login(client, "admin")
    listed = client.get("/api/chatbots", headers=admin_headers)
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == CHATBOT_ID
    assert listed.json()[0]["slug"] == "audit-standards"

    me = client.get("/api/auth/me", headers=admin_headers)
    assert me.status_code == 200
    assert me.json()["role"] == "admin"

    created = client.post(
        "/api/auth/users",
        headers=admin_headers,
        json={"username": "second", "password": "secret-pass", "full_name": "Second", "role": "user"},
    )
    assert created.status_code == 201

    user_headers = _login(client, "user")
    forbidden = client.get("/api/admin/sessions", headers=user_headers)
    assert forbidden.status_code == 403

    session = client.store.create(user_id="user-9", chatbot_id=CHATBOT_ID)
    turn = build_turn(
        question="سوال",
        final={
            "scope_chunks": [{"content": "دامنه", "standard_id": "acc-10"}],
            "standard_ids": ["acc-10"],
            "retrieved_clauses": [{"content": "### بند ۳", "standard_id": "acc-10"}],
            "full_retrieval_calls": 1,
            "answer": "پاسخ",
            "answer_agent": "audit-standards-answer",
            "answer_usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
        },
    )
    client.store.save_turn(session["id"], turn)

    admin_list = client.get("/api/admin/sessions", headers=admin_headers)
    assert admin_list.status_code == 200
    assert admin_list.json()[0]["id"] == session["id"]
    assert admin_list.json()[0]["usage"]["total_tokens"] == 7

    detail = client.get(f"/api/admin/sessions/{session['id']}", headers=admin_headers)
    assert detail.status_code == 200
    body = detail.json()
    assert body["turns"][0]["dataset_a"]["standard_ids"] == ["acc-10"]
    assert body["turns"][0]["dataset_b"]["clauses"][0]["content"] == "### بند ۳"
    assert body["turns"][0]["answer"]["text"] == "پاسخ"
    assert body["turns"][0]["usage"]["stages"]["answer"]["total_tokens"] == 7
    assert body["usage"]["total_tokens"] == 7
    assert body["usage"]["llm"]["total_tokens"] == 7
    assert body["ttl_seconds"] is not None

    idle = client.post(f"/api/chatbots/{CHATBOT_ID}/sessions", headers=admin_headers)
    assert idle.status_code == 201
    listed_after = client.get("/api/admin/sessions", headers=admin_headers)
    assert idle.json()["id"] not in [item["id"] for item in listed_after.json()]
    removed = client.delete(f"/api/admin/sessions/{session['id']}", headers=admin_headers)
    assert removed.status_code == 204
    gone = client.get(f"/api/admin/sessions/{session['id']}", headers=admin_headers)
    assert gone.status_code == 404


def test_message_stream_publishes_stages_and_stores_the_turn(client: TestClient, monkeypatch) -> None:
    from shared.settings import AppSettings, get_settings

    current = get_settings()
    monkeypatch.setattr(
        "shared.api.routers.sessions.get_settings",
        lambda: AppSettings(
            database_url=current.database_url,
            redis_url=current.redis_url,
            jwt_secret=current.jwt_secret,
            jwt_expire_seconds=current.jwt_expire_seconds,
            chat_session_ttl_seconds=current.chat_session_ttl_seconds,
            chat_history_turns=current.chat_history_turns,
            cors_origins=current.cors_origins,
            ragflow_base_url="http://localhost:9380",
            ragflow_api_key="test-token",
            elasticsearch_url="",
            elasticsearch_index="audit-bm25",
        ),
    )

    class Finished:
        def stream(self, initial, stream_mode="updates"):
            assert initial["question"] == "سوال"
            assert initial["history"] == []
            yield {
                "answering": {
                    "answer": "پاسخ",
                    "answer_agent": "audit-standards-answer",
                    "answer_usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5},
                    "status": "completed",
                    "scope_chunks": [{"content": "دامنه"}],
                    "standard_ids": ["acc-10"],
                    "retrieved_clauses": [{"content": "### بند ۳"}],
                    "clauses": [{"content": "### بند ۳"}],
                    "full_retrieval_calls": 1,
                }
            }

    def fake_build_graph(**kwargs):
        kwargs["on_stage"]("retrieving_scope")
        kwargs["on_stage"]("answering")
        return Finished()

    monkeypatch.setattr("chatbots.audit_standards.graph.build_graph", fake_build_graph)
    headers = _login(client, "user")
    created = client.post(f"/api/chatbots/{CHATBOT_ID}/sessions", headers=headers)
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]
    response = client.post(
        f"/api/sessions/{session_id}/messages",
        headers=headers,
        json={"question": "سوال"},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    assert '"state": "retrieving_scope"' in response.text
    assert '"state": "completed"' in response.text
    assert '"at":' in response.text
    assert "پاسخ" in response.text

    detail = client.get(f"/api/sessions/{session_id}", headers=headers)
    assert detail.status_code == 200
    body = detail.json()
    assert body["state"] == "completed"
    assert [item["role"] for item in body["history"]] == ["user", "assistant"]
    assert [item["content"] for item in body["history"]] == ["سوال", "پاسخ"]
    assert body["history"][0]["created_at"]
    assert [item["status"] for item in body["stages"]] == ["done"] * 10
    assert [item["id"] for item in body["stages"]] == [
        "started",
        "analyzing",
        "retrieving_scope",
        "reranking_scope",
        "routing",
        "retrieving_full",
        "reranking",
        "checking",
        "answering",
        "completed",
    ]
    assert body["usage"]["total_tokens"] == 5
    assert body["turns"][0]["dataset_a"]["standard_ids"] == ["acc-10"]
    assert [item["state"] for item in body["turns"][0]["progress"]] == [
        "started",
        "retrieving_scope",
        "answering",
        "completed",
    ]

    other = _login(client, "admin")
    hidden = client.get(f"/api/sessions/{session_id}", headers=other)
    assert hidden.status_code == 404
