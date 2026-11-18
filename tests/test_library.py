"""Library uploads stay out of dataset creation and remove a file from every store."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import fakeredis
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from shared.api.app import app
from shared.api.deps import get_db, get_store
from shared.auth import hash_password
from shared.db import Base
from shared.keyword_index import KeywordIndex
from shared.library import (
    LibraryError,
    delete_library_document,
    follow_parse,
    list_library_documents,
    upload_library_document,
)
from shared.models import User
from shared.ragflow_client import RagflowClient
from shared.sessions import SessionStore

CHATBOT_ID = "d78b0306-02d0-4439-a9f3-3dc2a465dc11"
DATASET_ID = "ds-full"
DATASET_NAME = "audit-standards-full"
VALID_MARKDOWN = """---
standard_id: aud-706
standard_number: '706'
category: استانداردهای حسابرسی
approval_status: مصوب
effective_date: ''
---

# استاندارد حسابرسی شماره ۷۰۶ (مصوب)

## هدف و دامنه کاربرد

**دامنه کاربرد**

این استاندارد مربوط به اطلاع‌رسانی بیشتر در گزارش حسابرس است.
"""


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-secret-key-with-32-bytes-min")
    monkeypatch.setenv("CHATBOT_AUTO_MIGRATE", "0")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = factory()
    db.add(
        User(
            id=uuid.uuid4(),
            username="admin",
            password_hash=hash_password("secret-pass"),
            full_name="Admin",
            role="admin",
            is_active=True,
        )
    )
    db.add(
        User(
            id=uuid.uuid4(),
            username="user",
            password_hash=hash_password("secret-pass"),
            full_name="User",
            role="user",
            is_active=True,
        )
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


def _ragflow(handler) -> RagflowClient:
    client = RagflowClient("http://ragflow", "token")
    client._http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://ragflow")
    return client


def _index(handler) -> KeywordIndex:
    index = KeywordIndex("http://elasticsearch:9200", "audit-bm25")
    index._http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://elasticsearch:9200")
    return index


def _library_dir(root: Path) -> Path:
    return root / "data" / "audit-standards" / "library" / DATASET_NAME


def test_rejected_markdown_writes_nothing(tmp_path: Path) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("rejected markdown must not call RAGFlow")

    client = _ragflow(handler)
    with pytest.raises(LibraryError, match="frontmatter"):
        upload_library_document(
            DATASET_ID,
            CHATBOT_ID,
            "# بدون فراداده\n",
            client=client,
            index=None,
            root=tmp_path,
        )
    assert list(tmp_path.rglob("*.md")) == []
    assert list(tmp_path.rglob("*.meta.json")) == []
    client.close()


def test_upload_writes_sidecar_and_does_not_create_a_dataset(tmp_path: Path) -> None:
    calls: list[tuple[str, str, bytes]] = []
    elastic: list[bytes] = []

    def ragflow(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, request.content))
        if request.method == "POST" and request.url.path == "/api/v1/datasets":
            raise AssertionError("library upload must not create a dataset")
        if request.method == "GET" and request.url.path == "/api/v1/datasets":
            return httpx.Response(
                200,
                json={"code": 0, "data": [{"id": DATASET_ID, "name": DATASET_NAME, "document_count": 1}]},
            )
        if request.method == "GET" and request.url.path == f"/api/v1/datasets/{DATASET_ID}/documents":
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "docs": [
                            {
                                "id": "old-doc",
                                "name": "aud-706.md",
                                "meta_fields": {"standard_id": "aud-706"},
                            }
                        ],
                        "total": 1,
                    },
                },
            )
        if request.method == "POST" and request.url.path == f"/api/v1/datasets/{DATASET_ID}/documents":
            return httpx.Response(200, json={"code": 0, "data": [{"id": "new-doc"}]})
        if request.method == "PATCH":
            return httpx.Response(200, json={"code": 0, "data": True})
        if request.method == "POST" and request.url.path == f"/api/v1/datasets/{DATASET_ID}/chunks":
            return httpx.Response(200, json={"code": 0, "data": True})
        if request.method == "DELETE" and request.url.path == f"/api/v1/datasets/{DATASET_ID}/documents":
            return httpx.Response(200, json={"code": 0, "data": True})
        raise AssertionError(f"unexpected {request.method} {request.url.path}")

    def elasticsearch(request: httpx.Request) -> httpx.Response:
        elastic.append(request.content)
        return httpx.Response(200, json={"deleted": 1})

    client = _ragflow(ragflow)
    index = _index(elasticsearch)
    try:
        result = upload_library_document(
            DATASET_ID,
            CHATBOT_ID,
            VALID_MARKDOWN,
            client=client,
            index=index,
            root=tmp_path,
        )
    finally:
        client.close()
        index.close()

    assert result["document_id"] == "new-doc"
    assert result["standard_id"] == "aud-706"
    assert result["parse_status"] == "parsing"
    assert not any(method == "POST" and path == "/api/v1/datasets" for method, path, _content in calls)
    directory = _library_dir(tmp_path)
    assert (directory / "aud-706.md").read_text(encoding="utf-8") == VALID_MARKDOWN
    sidecar = json.loads((directory / "aud-706.meta.json").read_text(encoding="utf-8"))
    assert sidecar["standard_id"] == "aud-706"
    assert "clauses" in sidecar
    assert "edges" in sidecar
    patched = next(content for method, _path, content in calls if method == "PATCH")
    assert json.loads(patched)["meta_fields"]["standard_id"] == "aud-706"
    assert json.loads(patched)["meta_fields"]["approval_status"] == "مصوب"
    removed = next(content for method, path, content in calls if method == "DELETE")
    assert json.loads(removed)["ids"] == ["old-doc"]
    assert b"old-doc" in elastic[0]
    assert DATASET_NAME.encode() in elastic[0]


def test_delete_removes_ragflow_elastic_and_local_files(tmp_path: Path) -> None:
    directory = _library_dir(tmp_path)
    directory.mkdir(parents=True)
    (directory / "aud-706.md").write_text(VALID_MARKDOWN, encoding="utf-8")
    (directory / "aud-706.meta.json").write_text("{}\n", encoding="utf-8")
    removed: list[bytes] = []
    elastic: list[bytes] = []

    def ragflow(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/v1/datasets":
            return httpx.Response(200, json={"code": 0, "data": [{"id": DATASET_ID, "name": DATASET_NAME}]})
        if request.method == "GET" and request.url.path.endswith("/documents"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "docs": [
                            {
                                "id": "new-doc",
                                "name": "aud-706.md",
                                "meta_fields": {"standard_id": "aud-706", "standard_title": "عنوان"},
                            }
                        ]
                    },
                },
            )
        if request.method == "DELETE":
            removed.append(request.content)
            return httpx.Response(200, json={"code": 0, "data": True})
        raise AssertionError(f"unexpected {request.method} {request.url.path}")

    def elasticsearch(request: httpx.Request) -> httpx.Response:
        elastic.append(request.content)
        return httpx.Response(200, json={"deleted": 1})

    client = _ragflow(ragflow)
    index = _index(elasticsearch)
    try:
        delete_library_document(DATASET_ID, "new-doc", client=client, index=index, root=tmp_path)
    finally:
        client.close()
        index.close()

    assert json.loads(removed[0])["ids"] == ["new-doc"]
    assert b"new-doc" in elastic[0]
    assert DATASET_NAME.encode() in elastic[0]
    assert not (directory / "aud-706.md").exists()
    assert not (directory / "aud-706.meta.json").exists()


def test_document_list_shows_parsed_and_indexed(tmp_path: Path) -> None:
    def ragflow(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/v1/datasets":
            return httpx.Response(200, json={"code": 0, "data": [{"id": DATASET_ID, "name": DATASET_NAME}]})
        if request.method == "GET" and request.url.path.endswith("/documents"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "docs": [
                            {"id": "parsed-doc", "name": "aud-706.md", "run": "DONE", "chunk_count": 4, "progress": 1},
                            {"id": "waiting-doc", "name": "aud-200.md", "run": "UNSTART", "chunk_count": 0, "progress": 0},
                        ]
                    },
                },
            )
        raise AssertionError(f"unexpected {request.method} {request.url.path}")

    def elasticsearch(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"aggregations": {"documents": {"buckets": [{"key": "parsed-doc", "doc_count": 4}]}}},
        )

    client = _ragflow(ragflow)
    index = _index(elasticsearch)
    try:
        payload = list_library_documents(DATASET_ID, client=client, index=index, root=tmp_path)
    finally:
        client.close()
        index.close()

    rows = {row["id"]: row for row in payload["documents"]}
    assert rows["parsed-doc"]["parsed"] is True
    assert rows["parsed-doc"]["indexed"] is True
    assert rows["parsed-doc"]["elastic_chunks"] == 4
    assert rows["waiting-doc"]["parsed"] is False
    assert rows["waiting-doc"]["indexed"] is False
    assert rows["waiting-doc"]["elastic_chunks"] == 0


def test_follow_parse_indexes_chunks_when_parsing_finishes(monkeypatch) -> None:
    seen = {"documents": 0}
    bulk: list[bytes] = []

    def ragflow(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path == "/api/v1/datasets":
            return httpx.Response(200, json={"code": 0, "data": [{"id": DATASET_ID, "name": DATASET_NAME}]})
        if request.method == "GET" and path == f"/api/v1/datasets/{DATASET_ID}/documents":
            seen["documents"] += 1
            run = "RUNNING" if seen["documents"] == 1 else "DONE"
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "docs": [
                            {
                                "id": "new-doc",
                                "name": "aud-706.md",
                                "run": run,
                                "progress": 0.4 if run == "RUNNING" else 1,
                                "chunk_count": 0 if run == "RUNNING" else 1,
                                "meta_fields": {
                                    "standard_id": "aud-706",
                                    "standard_title": "عنوان",
                                    "approval_status": "مصوب",
                                },
                            }
                        ]
                    },
                },
            )
        if request.method == "GET" and path.endswith("/chunks"):
            return httpx.Response(
                200,
                json={"code": 0, "data": {"chunks": [{"id": "c1", "content": "متن بند"}], "total": 1}},
            )
        raise AssertionError(f"unexpected {request.method} {path}")

    def elasticsearch(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD":
            return httpx.Response(200)
        if request.url.path.endswith("/_bulk"):
            bulk.append(request.content)
            return httpx.Response(200, json={"errors": False, "items": []})
        if request.url.path.endswith("/_delete_by_query"):
            return httpx.Response(200, json={"deleted": 0})
        raise AssertionError(f"unexpected {request.method} {request.url.path}")

    monkeypatch.setattr("shared.library.open_ragflow", lambda: _ragflow(ragflow))
    monkeypatch.setattr("shared.library.keyword_index_from_env", lambda: _index(elasticsearch))
    sleeps: list[float] = []
    follow_parse(DATASET_ID, "new-doc", timeout_seconds=30, interval_seconds=3, sleep=sleeps.append)
    assert sleeps == [3]
    assert bulk
    assert "متن بند".encode() in bulk[0]


def test_keyword_delete_and_counts_use_the_document_id() -> None:
    bodies: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content)
        if request.url.path.endswith("/_delete_by_query"):
            return httpx.Response(200, json={"deleted": 2})
        return httpx.Response(
            200,
            json={"aggregations": {"documents": {"buckets": [{"key": "new-doc", "doc_count": 2}]}}},
        )

    index = _index(handler)
    try:
        index.delete_document(DATASET_NAME, "new-doc")
        assert index.chunk_counts(DATASET_NAME) == {"new-doc": 2}
    finally:
        index.close()
    deleted = json.loads(bodies[0])
    filters = deleted["query"]["bool"]["filter"]
    assert {"term": {"dataset_name": DATASET_NAME}} in filters
    assert {"term": {"document_id": "new-doc"}} in filters


def test_api_rejects_bad_markdown_for_non_admins_and_accepts_a_valid_file(client: TestClient, tmp_path: Path, monkeypatch) -> None:
    user_headers = _login(client, "user")
    forbidden = client.get("/api/admin/library/datasets", headers=user_headers)
    assert forbidden.status_code == 403

    admin_headers = _login(client, "admin")
    standards = client.get("/api/admin/library/standards", headers=admin_headers)
    assert standards.status_code == 200
    assert standards.json()[0]["slug"] == "audit-standards"
    assert standards.json()[0]["checker"] is True

    monkeypatch.delenv("RAGFLOW_API_KEY", raising=False)
    rejected = client.post(
        f"/api/admin/library/datasets/{DATASET_ID}/documents",
        headers=admin_headers,
        data={"standard_id": CHATBOT_ID},
        files={"file": ("bad.md", "# بدون فراداده\n".encode(), "text/markdown")},
    )
    assert rejected.status_code == 400
    assert "frontmatter" in rejected.json()["detail"]

    calls: list[str] = []

    def ragflow(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if request.method == "POST" and request.url.path == "/api/v1/datasets":
            raise AssertionError("library upload must not create a dataset")
        if request.method == "GET" and request.url.path == "/api/v1/datasets":
            return httpx.Response(200, json={"code": 0, "data": [{"id": DATASET_ID, "name": DATASET_NAME}]})
        if request.method == "GET" and request.url.path.endswith("/documents"):
            return httpx.Response(200, json={"code": 0, "data": {"docs": [], "total": 0}})
        if request.method == "POST" and request.url.path.endswith("/documents"):
            return httpx.Response(200, json={"code": 0, "data": [{"id": "new-doc"}]})
        if request.method == "PATCH":
            return httpx.Response(200, json={"code": 0, "data": True})
        if request.method == "POST" and request.url.path.endswith("/chunks"):
            return httpx.Response(200, json={"code": 0, "data": True})
        raise AssertionError(calls[-1])

    monkeypatch.setattr("shared.api.routers.library.open_ragflow", lambda: _ragflow(ragflow))
    monkeypatch.setattr("shared.api.routers.library.keyword_index_from_env", lambda: None)
    monkeypatch.setattr("shared.api.routers.library.find_root", lambda: tmp_path)
    monkeypatch.setattr("shared.api.routers.library.follow_parse", lambda *_args, **_kwargs: None)
    accepted = client.post(
        f"/api/admin/library/datasets/{DATASET_ID}/documents",
        headers=admin_headers,
        data={"standard_id": CHATBOT_ID},
        files={"file": ("aud-706.md", VALID_MARKDOWN.encode(), "text/markdown")},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["document_id"] == "new-doc"
    assert "POST /api/v1/datasets" not in calls
    assert (_library_dir(tmp_path) / "aud-706.meta.json").is_file()
