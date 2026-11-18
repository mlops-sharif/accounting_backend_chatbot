"""QA document filters and match-score analytics."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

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
from shared.models import QaItem, QaResult, QaRun, User
from shared.qa.analytics import score_stats
from shared.sessions import SessionStore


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
    now = datetime.now(timezone.utc)
    db.add_all(
        [
            QaItem(
                id=uuid.uuid4(),
                document_name="acc-1.md",
                question_hash="h1",
                question="q1",
                reference_answer="a1",
                difficulty=1,
                created_at=now,
                updated_at=now,
            ),
            QaItem(
                id=uuid.uuid4(),
                document_name="acc-1.md",
                question_hash="h2",
                question="q2",
                reference_answer="a2",
                difficulty=1,
                created_at=now,
                updated_at=now,
            ),
            QaItem(
                id=uuid.uuid4(),
                document_name="acc-2.md",
                question_hash="h3",
                question="q3",
                reference_answer="a3",
                difficulty=1,
                created_at=now,
                updated_at=now,
            ),
        ]
    )
    run = QaRun(
        id=uuid.uuid4(),
        document_name="acc-1.md",
        chatbot_id="bot-1",
        status="completed",
        item_count=2,
        completed_count=2,
        failed_count=0,
        avg_match_score=1.5,
        created_at=now,
        started_at=now,
        finished_at=now,
    )
    db.add(run)
    db.flush()
    db.add_all(
        [
            QaResult(
                id=uuid.uuid4(),
                run_id=run.id,
                document_name="acc-1.md",
                question="q1",
                reference_answer="a1",
                difficulty=1,
                bot_answer="b1",
                status="completed",
                match_score=1.0,
                match_confidence=0.9,
                created_at=now,
                answered_at=now,
                scored_at=now,
            ),
            QaResult(
                id=uuid.uuid4(),
                run_id=run.id,
                document_name="acc-1.md",
                question="q2",
                reference_answer="a2",
                difficulty=1,
                bot_answer="b2",
                status="completed",
                match_score=2.0,
                match_confidence=0.95,
                created_at=now,
                answered_at=now,
                scored_at=now,
            ),
        ]
    )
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
        yield test_client
    app.dependency_overrides.clear()


def _login(client: TestClient, username: str) -> dict[str, str]:
    response = client.post("/api/auth/login", json={"username": username, "password": "secret-pass"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_score_stats_empty_and_values() -> None:
    assert score_stats([]) == {"count": 0, "mean": None, "median": None, "std": None}
    stats = score_stats([1.0, 2.0])
    assert stats["count"] == 2
    assert stats["mean"] == 1.5
    assert stats["median"] == 1.5
    assert stats["std"] == 0.5


def test_documents_filter_and_analytics(client: TestClient) -> None:
    headers = _login(client, "admin")

    all_docs = client.get("/api/admin/qa/documents", headers=headers)
    assert all_docs.status_code == 200
    assert [row["document_name"] for row in all_docs.json()] == ["acc-1.md", "acc-2.md"]
    by_name = {row["document_name"]: row for row in all_docs.json()}
    assert by_name["acc-1.md"]["tested"] is True
    assert by_name["acc-1.md"]["run_count"] == 1
    assert by_name["acc-1.md"]["questions_answered"] == 2
    assert by_name["acc-1.md"]["match_score"]["mean"] == 1.5
    assert by_name["acc-1.md"]["match_score"]["median"] == 1.5
    assert by_name["acc-1.md"]["match_score"]["std"] == 0.5
    assert by_name["acc-2.md"]["tested"] is False
    assert by_name["acc-2.md"]["run_count"] == 0
    assert by_name["acc-2.md"]["match_score"]["count"] == 0

    tested = client.get("/api/admin/qa/documents?tested=tested", headers=headers)
    assert tested.status_code == 200
    assert [row["document_name"] for row in tested.json()] == ["acc-1.md"]

    untested = client.get("/api/admin/qa/documents?tested=untested", headers=headers)
    assert untested.status_code == 200
    assert [row["document_name"] for row in untested.json()] == ["acc-2.md"]

    bad = client.get("/api/admin/qa/documents?tested=maybe", headers=headers)
    assert bad.status_code == 422

    analytics = client.get("/api/admin/qa/analytics", headers=headers)
    assert analytics.status_code == 200
    payload = analytics.json()
    total = payload["total"]
    assert total["documents_in_bank"] == 2
    assert total["documents_tested"] == 1
    assert total["documents_untested"] == 1
    assert total["questions_in_bank"] == 3
    assert total["questions_answered"] == 2
    assert total["runs"] == 1
    assert total["match_score"]["mean"] == 1.5
    assert total["match_score"]["median"] == 1.5
    assert total["match_score"]["std"] == 0.5
    assert len(payload["documents"]) == 2

    forbidden = client.get("/api/admin/qa/analytics", headers=_login(client, "user"))
    assert forbidden.status_code == 403


def test_delete_document_removes_items_and_runs(client: TestClient) -> None:
    headers = _login(client, "admin")
    items = client.get("/api/admin/qa/documents/acc-1.md/items", headers=headers)
    assert items.status_code == 200
    assert items.json()["count"] == 2

    deleted = client.delete("/api/admin/qa/documents/acc-1.md", headers=headers)
    assert deleted.status_code == 200
    payload = deleted.json()
    assert payload["document_name"] == "acc-1.md"
    assert payload["items_deleted"] == 2
    assert payload["runs_deleted"] == 1
    assert payload["results_deleted"] == 2

    missing = client.get("/api/admin/qa/documents/acc-1.md/items", headers=headers)
    assert missing.status_code == 404

    docs = client.get("/api/admin/qa/documents", headers=headers)
    assert [row["document_name"] for row in docs.json()] == ["acc-2.md"]

    analytics = client.get("/api/admin/qa/analytics", headers=headers)
    assert analytics.status_code == 200
    total = analytics.json()["total"]
    assert total["documents_in_bank"] == 1
    assert total["questions_answered"] == 0
    assert total["runs"] == 0

    again = client.delete("/api/admin/qa/documents/acc-1.md", headers=headers)
    assert again.status_code == 404


def test_start_run_single_item_creates_one_result(client: TestClient, monkeypatch) -> None:
    headers = _login(client, "admin")
    items = client.get("/api/admin/qa/documents/acc-1.md/items", headers=headers)
    assert items.status_code == 200
    item_id = items.json()["items"][0]["id"]

    started = []

    def fake_start(run_id):
        started.append(run_id)

    monkeypatch.setattr("shared.api.routers.qa.start_run_async", fake_start)
    monkeypatch.setattr(
        "shared.api.routers.qa.discover_chatbots",
        lambda: [type("Bot", (), {"manifest": type("M", (), {"id": "bot-1"})()})()],
    )

    response = client.post(
        "/api/admin/qa/runs",
        headers=headers,
        json={"document_name": "acc-1.md", "chatbot_id": "bot-1", "qa_item_id": item_id},
    )
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["item_count"] == 1
    assert run["document_name"] == "acc-1.md"
    assert started and str(started[0]) == run["id"]

    detail = client.get(f"/api/admin/qa/runs/{run['id']}", headers=headers)
    assert detail.status_code == 200
    results = detail.json()["results"]
    assert len(results) == 1
    assert results[0]["qa_item_id"] == item_id

    bad = client.post(
        "/api/admin/qa/runs",
        headers=headers,
        json={
            "document_name": "acc-1.md",
            "chatbot_id": "bot-1",
            "qa_item_id": "00000000-0000-0000-0000-000000000099",
        },
    )
    assert bad.status_code == 404
