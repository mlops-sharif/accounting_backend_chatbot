import os
from pathlib import Path

import httpx
import yaml

from chatbots.audit_standards.manifest import CONFIG_DIR
from chatbots.audit_standards.retrieval import ask, coerce_usage, rerank_clauses, rerank_clauses_detailed, run_ask
from shared.paths import load_project_env
from shared.ragflow_config import load_answer_agent, load_rerank, load_retrieval


class FakeRagflow:
    def __init__(self) -> None:
        self.retrievals: list[dict] = []

    def find_dataset(self, name: str) -> str:
        return {"audit-standards-scope": "scope-ds", "audit-standards-full": "full-ds"}[name]

    def list_documents(self, dataset_id: str, *, metadata_condition: dict | None = None) -> list[dict]:
        if dataset_id == "scope-ds":
            return [
                {"id": "doc-10", "meta_fields": {"standard_id": "acc-10"}},
                {"id": "doc-41", "meta_fields": {"standard_id": "acc-41"}},
                {"id": "doc-4a", "meta_fields": {"standard_id": "acc-4-a7d8bf"}},
                {"id": "doc-bare", "name": "acc-4.md"},
            ]
        assert metadata_condition["logic"] == "or"
        values = [item["value"] for item in metadata_condition["conditions"]]
        assert values == ["acc-41", "acc-10"]
        return [
            {"id": "full-41", "meta_fields": {"standard_id": "acc-41"}},
            {"id": "full-10", "meta_fields": {"standard_id": "acc-10"}},
        ]

    def retrieve(self, **kwargs) -> dict:
        self.retrievals.append(kwargs)
        if kwargs["dataset_ids"] == ["scope-ds"]:
            return {
                "chunks": [
                    {"id": "c1", "document_id": "doc-41", "content": "شماره ۴۱", "similarity": 0.9},
                    {"id": "c2", "document_id": "doc-41", "content": "تعاریف", "similarity": 0.8},
                    {"id": "c3", "document_id": "doc-10", "content": "شماره ۱۰", "similarity": 0.7},
                    {"id": "c4", "document_id": "doc-bare", "content": "بدون فراداده", "similarity": 0.6},
                ]
            }
        assert kwargs["metadata_condition"]["logic"] == "or"
        assert kwargs["include_knowledge_compilation"] is False
        return {
            "chunks": [
                {"id": "b1", "document_id": "full-10", "content": "### بند ۳", "similarity": 0.5},
            ]
        }


def test_scope_ids_come_from_metadata_and_full_text_is_one_search() -> None:
    api = FakeRagflow()
    result = run_ask(api, "کمک بلاعوض", scope_name="audit-standards-scope", full_name="audit-standards-full")
    assert result["standard_ids"] == ["acc-41", "acc-10"]
    assert result["unresolved_document_ids"] == ["doc-bare"]
    assert result["full_retrieval_calls"] == 1
    assert len(api.retrievals) == 2
    assert result["clauses"][0]["standard_id"] == "acc-10"
    assert result["clauses"][0]["content"] == "### بند ۳"


def test_project_env_does_not_override_the_shell(tmp_path: Path, monkeypatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("ANSWER_MODEL=from-file\nRAGFLOW_API_KEY=from-file\n", encoding="utf-8")
    monkeypatch.setenv("ANSWER_MODEL", "from-shell")
    monkeypatch.delenv("RAGFLOW_API_KEY", raising=False)
    load_project_env(env_file)
    assert os.environ["ANSWER_MODEL"] == "from-shell"
    assert os.environ["RAGFLOW_API_KEY"] == "from-file"


def test_yaml_configs_set_filters_and_the_answer_prompt() -> None:
    scope = load_retrieval("retrieval_scope", config_dir=CONFIG_DIR)
    full = load_retrieval("retrieval_full", config_dir=CONFIG_DIR)
    agent = load_answer_agent(CONFIG_DIR)
    assert scope.metadata_condition()["conditions"] == [
        {"name": "approval_status", "comparison_operator": "=", "value": "مصوب"}
    ]
    assert scope.keyword_weight == 0.7
    assert scope.embedding_weight == 0.3
    assert scope.candidate_pool(scope.page_size) == 20
    assert full.metadata_condition(["acc-41", "acc-10"])["logic"] == "or"
    assert full.page_size_for(2) == 16
    assert full.keyword_weight == 0.7
    assert full.embedding_weight == 0.3
    assert full.candidate_pool(full.page_size_for(2)) == 80
    rerank = load_rerank(config_dir=CONFIG_DIR)
    assert rerank is not None
    assert rerank.provider == "jina"
    assert rerank.model == "jina-reranker-v2-base-multilingual"
    assert rerank.top_n == 8
    assert load_rerank("retrieval_scope", config_dir=CONFIG_DIR) is None
    from chatbots.audit_standards.retrieval import with_standard_titles

    clauses = with_standard_titles([{"standard_id": "acc-10", "content": "### بند ۳"}])
    rendered = agent.render_user(question="سوال", standard_ids=["acc-10"], clauses=clauses)
    assert "استاندارد حسابداری شماره ۱۰ حسابداری کمکهای بلاعوض دولت (مصوب)" in rendered
    assert "[standard_title:" in rendered
    assert "acc-10" not in rendered
    assert "### بند ۳" in rendered
    assert "standard_title" in agent.system_prompt
    graph = yaml.safe_load((CONFIG_DIR / "compilation_graph.yaml").read_text(encoding="utf-8"))
    assert [field["type"] for field in graph["entity"]["fields"]] == ["Standard", "Clause", "DefinedTerm"]
    assert [field["type"] for field in graph["relation"]["fields"]] == ["REFERENCES_CLAUSE", "DEFINED_IN", "PART_OF"]
    assert graph["rechunk"] is False


def test_no_full_search_when_scope_has_no_metadata() -> None:
    api = FakeRagflow()
    api.retrieve = lambda **kwargs: {"chunks": [{"id": "c", "document_id": "doc-bare", "content": "عنوان", "similarity": 0.4}]}  # type: ignore[method-assign]
    result = run_ask(api, "سوال", scope_name="audit-standards-scope", full_name="audit-standards-full")
    assert result["standard_ids"] == []
    assert result["clauses"] == []
    assert result["full_retrieval_calls"] == 0


def test_rerank_keeps_metis_order_and_score(monkeypatch) -> None:
    monkeypatch.setenv("RERANK_BASE_URL", "https://api.metisai.ir")
    monkeypatch.setenv("RERANK_API_KEY", "tpsg-test")
    config = load_rerank(config_dir=CONFIG_DIR)
    clauses = [
        {"content": "کم ارتباط", "score": 0.9, "standard_id": "acc-10", "chunk_id": "a"},
        {"content": "خیلی مرتبط", "score": 0.1, "standard_id": "acc-41", "chunk_id": "b"},
    ]
    seen = {}

    def post(url, headers, json, timeout):
        seen["url"] = url
        seen["headers"] = headers
        seen["json"] = json
        return httpx.Response(
            200,
            json={"results": [{"index": 1, "document": "خیلی مرتبط", "relevanceScore": 0.88}]},
        )

    ranked, applied = rerank_clauses("کمک بلاعوض", clauses, config, post=post)
    assert applied is True
    assert seen["url"] == "https://api.metisai.ir/api/v1/reranking"
    assert seen["headers"]["Authorization"] == "Bearer tpsg-test"
    assert seen["json"]["model"] == {"name": "jina", "model": "jina-reranker-v2-base-multilingual"}
    assert seen["json"]["query"] == "کمک بلاعوض"
    assert seen["json"]["documents"] == ["کم ارتباط", "خیلی مرتبط"]
    assert seen["json"]["topN"] == 2
    assert ranked == [
        {"content": "خیلی مرتبط", "score": 0.88, "standard_id": "acc-41", "chunk_id": "b"}
    ]
    _ranked, applied_again, usage = rerank_clauses_detailed("کمک بلاعوض", clauses, config, post=post)
    assert applied_again is True
    assert usage["estimated"] is True
    assert usage["total_tokens"] == 6

    def reported(url, headers, json, timeout):
        return httpx.Response(
            200,
            json={
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                "rawResponse": {"usage": {"total_tokens": 41}},
                "results": [{"index": 1, "relevanceScore": 0.5}],
            },
        )

    _ranked, applied_reported, reported_usage = rerank_clauses_detailed("کمک بلاعوض", clauses, config, post=reported)
    assert applied_reported is True
    assert reported_usage == {"prompt_tokens": None, "completion_tokens": None, "total_tokens": 41}
    assert coerce_usage({"tokenUsage": {"input": 9, "output": 4}})["total_tokens"] == 13
    assert coerce_usage({"usage": {"prompt_tokens": 0, "total_tokens": 0}}) is None


def test_ask_sends_reranked_clauses_to_the_answer_model(monkeypatch) -> None:
    monkeypatch.setenv("RAGFLOW_API_KEY", "ragflow-test")
    monkeypatch.setenv("RERANK_BASE_URL", "https://api.metisai.ir")
    monkeypatch.setenv("RERANK_API_KEY", "tpsg-test")
    clauses = [
        {"content": "کم ارتباط", "score": 0.9, "standard_id": "acc-10"},
        {"content": "خیلی مرتبط", "score": 0.1, "standard_id": "acc-41"},
    ]
    fed = {}

    def fake_run_ask(*args, **kwargs):
        return {
            "question": "سوال",
            "standard_ids": ["acc-41", "acc-10"],
            "unresolved_document_ids": [],
            "scope_chunks": [],
            "clauses": clauses,
            "full_retrieval_calls": 1,
        }

    def post(url, headers, json, timeout):
        return httpx.Response(
            200,
            json={"results": [{"index": 1, "document": "خیلی مرتبط", "relevanceScore": 0.7}]},
        )

    def fake_complete(agent, *, question, standard_ids, clauses):
        fed["clauses"] = clauses
        fed["standard_ids"] = standard_ids
        return "پاسخ"

    monkeypatch.setattr("chatbots.audit_standards.retrieval.run_ask", fake_run_ask)
    monkeypatch.setattr("chatbots.audit_standards.retrieval.httpx.post", post)
    monkeypatch.setattr("chatbots.audit_standards.retrieval.complete_answer", fake_complete)
    result = ask("سوال")
    assert fed["standard_ids"] == ["acc-41", "acc-10"]
    assert fed["clauses"][0]["content"] == "خیلی مرتبط"
    assert fed["clauses"][0]["score"] == 0.7
    assert result["rerank_model"] == "jina-reranker-v2-base-multilingual"
    assert result["answer"] == "پاسخ"
