"""Persian BM25 mix: wider candidate lists, then a weighted score."""

import json

import httpx
import pytest

from chatbots.audit_standards.retrieval import mix_chunks, run_ask
from shared.keyword_index import KeywordIndex, metadata_filters
from shared.keyword_sync import _rows
from shared.ragflow_client import RagflowClient, RagflowError


def test_mix_uses_the_configured_weights_and_scales_bm25() -> None:
    mixed = mix_chunks(
        embedding=[
            {"chunk_id": "emb", "content": "بردار", "document_id": "d1", "score": 0.9, "standard_id": "acc-41"},
            {"chunk_id": "both", "content": "هر دو", "document_id": "d2", "score": 0.4, "standard_id": "acc-10"},
        ],
        keyword=[
            {"chunk_id": "both", "content": "هر دو", "document_id": "d2", "score": 10, "standard_id": "acc-10"},
            {"chunk_id": "word", "content": "کلید", "document_id": "d3", "score": 5, "standard_id": "acc-8"},
        ],
        keyword_weight=0.7,
        embedding_weight=0.3,
        limit=5,
        similarity_threshold=0.2,
    )
    by_id = {item["chunk_id"]: item for item in mixed}
    assert [item["chunk_id"] for item in mixed] == ["both", "word", "emb"]
    assert by_id["both"]["score"] == pytest.approx(0.7 * 1.0 + 0.3 * 0.4)
    assert by_id["emb"]["score"] == pytest.approx(0.3 * 0.9)
    assert by_id["word"]["score"] == pytest.approx(0.7 * 0.5)
    assert by_id["both"]["keyword_score"] == pytest.approx(1)
    assert by_id["both"]["embedding_score"] == pytest.approx(0.4)


def test_mix_drops_scores_under_the_threshold() -> None:
    mixed = mix_chunks(
        embedding=[{"chunk_id": "low", "content": "کم", "document_id": "d", "score": 0.4, "standard_id": "acc-1"}],
        keyword=[],
        keyword_weight=0.7,
        embedding_weight=0.3,
        limit=5,
        similarity_threshold=0.2,
    )
    assert mixed == []


def test_metadata_filters_follow_the_stage_conditions() -> None:
    scope = metadata_filters(
        "audit-standards-scope",
        {"logic": "and", "conditions": [{"name": "approval_status", "comparison_operator": "=", "value": "مصوب"}]},
    )
    assert scope == [
        {"term": {"dataset_name": "audit-standards-scope"}},
        {"term": {"approval_status": "مصوب"}},
    ]
    full = metadata_filters(
        "audit-standards-full",
        {
            "logic": "or",
            "conditions": [
                {"name": "standard_id", "comparison_operator": "=", "value": "acc-10"},
                {"name": "standard_id", "comparison_operator": "=", "value": "acc-41"},
            ],
        },
    )
    assert full[1]["bool"]["should"] == [
        {"term": {"standard_id": "acc-10"}},
        {"term": {"standard_id": "acc-41"}},
    ]
    empty = metadata_filters("audit-standards-full", {"logic": "or", "conditions": []})
    assert {"match_none": {}} in empty


def test_rows_keep_ragflow_chunk_text_and_skip_disabled_chunks() -> None:
    document = {
        "id": "doc-10",
        "name": "acc-10.md",
        "meta_fields": {"standard_id": "acc-10", "standard_title": "کمک", "approval_status": "مصوب"},
    }
    rows = _rows(
        [
            {"id": "c1", "content": "### بند ۳", "available": True},
            {"id": "c2", "content": "پنهان", "available": False},
            {"id": "", "content": "بدون شناسه"},
        ],
        document,
        "audit-standards-full",
    )
    assert rows == [
        {
            "chunk_id": "c1",
            "document_id": "doc-10",
            "dataset_name": "audit-standards-full",
            "standard_id": "acc-10",
            "standard_title": "کمک",
            "document_name": "acc-10.md",
            "approval_status": "مصوب",
            "content": "### بند ۳",
        }
    ]


class _Api:
    def __init__(self) -> None:
        self.retrievals: list[dict] = []

    def find_dataset(self, name: str) -> str:
        return {"audit-standards-scope": "scope-ds", "audit-standards-full": "full-ds"}[name]

    def list_documents(self, dataset_id: str, *, metadata_condition: dict | None = None) -> list[dict]:
        if dataset_id == "scope-ds":
            return [
                {"id": "doc-10", "name": "acc-10.md", "meta_fields": {"standard_id": "acc-10"}},
                {"id": "doc-41", "name": "acc-41.md", "meta_fields": {"standard_id": "acc-41"}},
            ]
        return [
            {"id": "full-10", "meta_fields": {"standard_id": "acc-10"}},
            {"id": "full-41", "meta_fields": {"standard_id": "acc-41"}},
        ]

    def retrieve(self, **kwargs) -> dict:
        self.retrievals.append(kwargs)
        if kwargs["dataset_ids"] == ["scope-ds"]:
            return {
                "chunks": [
                    {
                        "id": "c1",
                        "document_id": "doc-41",
                        "content": "شماره ۴۱",
                        "similarity": 0.2,
                        "vector_similarity": 0.9,
                    },
                    {
                        "id": "c3",
                        "document_id": "doc-10",
                        "content": "شماره ۱۰",
                        "similarity": 0.1,
                        "vector_similarity": 0.4,
                    },
                ]
            }
        return {
            "chunks": [
                {
                    "id": "b1",
                    "document_id": "full-10",
                    "content": "### بند ۳",
                    "similarity": 0.2,
                    "vector_similarity": 0.5,
                }
            ]
        }


class _Keywords:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def search(self, **kwargs) -> list[dict]:
        self.calls.append(kwargs)
        if kwargs["dataset_name"] == "audit-standards-scope":
            return [
                {
                    "chunk_id": "c3",
                    "document_id": "doc-10",
                    "content": "شماره ۱۰",
                    "score": 10,
                    "standard_id": "acc-10",
                    "standard_title": "",
                },
                {
                    "chunk_id": "c1",
                    "document_id": "doc-41",
                    "content": "شماره ۴۱",
                    "score": 1,
                    "standard_id": "acc-41",
                    "standard_title": "",
                },
            ]
        return [
            {
                "chunk_id": "b1",
                "document_id": "full-10",
                "content": "### بند ۳",
                "score": 4,
                "standard_id": "acc-10",
                "standard_title": "",
            }
        ]


def test_both_stages_mix_a_wider_pool_and_keyword_can_win(monkeypatch) -> None:
    monkeypatch.delenv("RERANK_BASE_URL", raising=False)
    monkeypatch.delenv("RERANK_API_KEY", raising=False)
    api = _Api()
    keywords = _Keywords()
    result = run_ask(
        api,
        "کمک بلاعوض",
        scope_name="audit-standards-scope",
        full_name="audit-standards-full",
        keywords=keywords,
    )
    assert result["standard_ids"] == ["acc-10", "acc-41"]
    assert result["scope_chunks"][0]["document_name"] == "acc-10.md"
    assert result["scope_chunks"][0]["chunk_id"] == "c3"
    assert result["scope_chunks"][0]["embedding_score"] == pytest.approx(0.4)
    assert result["scope_chunks"][0]["score"] == pytest.approx(0.7 * 1 + 0.3 * 0.4)
    assert api.retrievals[0]["page_size"] == 20
    assert api.retrievals[0]["similarity_threshold"] == 0
    assert api.retrievals[0]["keywords_similarity_weight"] == 0
    assert api.retrievals[0]["keyword"] is False
    assert keywords.calls[0]["size"] == 20
    assert keywords.calls[0]["metadata_condition"]["conditions"][0]["value"] == "مصوب"
    assert api.retrievals[1]["page_size"] == 64
    assert keywords.calls[1]["size"] == 80
    assert [item["value"] for item in keywords.calls[1]["metadata_condition"]["conditions"]] == ["acc-10", "acc-41"]
    assert result["clauses"][0]["chunk_id"] == "b1"
    assert result["clauses"][0]["embedding_score"] == pytest.approx(0.5)


def test_search_reads_bm25_score_and_refuses_an_empty_dataset() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/_search"):
            body = json.loads(request.content.decode())
            assert body["query"]["bool"]["must"][0]["match"]["content"]["query"] == "کمک"
            assert {"term": {"dataset_name": "audit-standards-scope"}} in body["query"]["bool"]["filter"]
            return httpx.Response(
                200,
                json={
                    "hits": {
                        "hits": [
                            {
                                "_score": 3.5,
                                "_source": {
                                    "chunk_id": "c",
                                    "document_id": "d",
                                    "content": "بند",
                                    "standard_id": "acc-10",
                                    "standard_title": "ده",
                                },
                            }
                        ]
                    }
                },
            )
        return httpx.Response(404, json={"error": "missing"})

    index = KeywordIndex("http://elasticsearch:9200", "audit-bm25")
    index._http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://elasticsearch:9200")
    hits = index.search(
        question="کمک",
        dataset_name="audit-standards-scope",
        size=20,
        metadata_condition={
            "logic": "and",
            "conditions": [{"name": "approval_status", "comparison_operator": "=", "value": "مصوب"}],
        },
    )
    assert hits[0]["score"] == 3.5
    assert hits[0]["chunk_id"] == "c"
    index.close()

    def empty(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/_count"):
            return httpx.Response(200, json={"count": 0})
        return httpx.Response(200, json={"hits": {"hits": []}})

    bare = KeywordIndex("http://elasticsearch:9200", "audit-bm25")
    bare._http = httpx.Client(transport=httpx.MockTransport(empty), base_url="http://elasticsearch:9200")
    with pytest.raises(RagflowError, match="sync-keywords"):
        bare.search(question="کمک", dataset_name="audit-standards-scope", size=5, metadata_condition=None)
    bare.close()


def test_list_chunks_walks_every_page() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        if page == 1:
            chunks = [{"id": f"c{i}", "content": "بند"} for i in range(100)]
            return httpx.Response(200, json={"code": 0, "data": {"chunks": chunks, "total": 101}})
        return httpx.Response(200, json={"code": 0, "data": {"chunks": [{"id": "last", "content": "آخر"}], "total": 101}})

    client = RagflowClient("http://ragflow", "token")
    client._http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://ragflow")
    chunks = client.list_chunks("dataset", "document")
    assert len(chunks) == 101
    assert chunks[-1]["id"] == "last"
    client.close()
