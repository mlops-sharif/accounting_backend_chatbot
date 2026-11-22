import os
from dataclasses import replace
from pathlib import Path

import httpx
import yaml

from chatbots.audit_standards.manifest import CONFIG_DIR
from chatbots.audit_standards.retrieval import (
    _with_page_size,
    ask,
    coerce_usage,
    limit_final_chunks,
    rerank_clauses,
    rerank_clauses_detailed,
    run_ask,
)
from shared.paths import load_project_env
from shared.ragflow_config import load_answer_agent, load_planner_agent, load_rerank, load_retrieval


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
        assert kwargs["include_knowledge_compilation"] is True
        assert kwargs["use_kg"] is True
        return {
            "chunks": [
                {"id": "b1", "document_id": "full-10", "content": "### بند ۳", "similarity": 0.5},
            ]
        }


def test_scope_ids_come_from_metadata_and_full_text_is_one_search(monkeypatch) -> None:
    monkeypatch.delenv("RERANK_BASE_URL", raising=False)
    monkeypatch.delenv("RERANK_API_KEY", raising=False)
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
    assert rerank.provider == "typesafe"
    assert rerank.model == "jev-reranker-latest"
    assert rerank.top_n == 16
    assert rerank.score_floor == 0.2
    assert rerank.final_chunks == 16
    assert rerank.enabled is True
    assert full.unique_documents == 0
    assert scope.unique_documents == 8
    assert scope.merged_documents == 16
    assert scope.merged_document_limit() == 16
    assert scope.final_documents() == 8
    scope_rerank = load_rerank("retrieval_scope", config_dir=CONFIG_DIR)
    assert scope_rerank is not None
    assert scope_rerank.provider == "typesafe"
    assert scope_rerank.model == "jev-reranker-latest"
    assert scope_rerank.top_n == 0
    assert scope_rerank.score_floor == 0
    assert scope_rerank.final_chunks == 0
    assert scope_rerank.enabled is False
    from chatbots.audit_standards.retrieval import with_standard_titles

    clauses = with_standard_titles([{"standard_id": "acc-10", "content": "### بند ۳"}])
    rendered = agent.render_user(question="سوال", standard_ids=["acc-10"], clauses=clauses)
    assert "استاندارد حسابداری شماره ۱۰ حسابداری کمکهای بلاعوض دولت (مصوب)" in rendered
    assert "[standard_title:" in rendered
    assert "acc-10" not in rendered
    assert "### بند ۳" in rendered
    assert "یادداشت داخلی" in rendered
    assert "standard_title" in agent.system_prompt
    planner = load_planner_agent(CONFIG_DIR)
    assert planner.name == "audit-standards-planner"
    assert planner.max_rounds == 2
    graph = yaml.safe_load((CONFIG_DIR / "compilation_graph.yaml").read_text(encoding="utf-8"))
    assert [field["type"] for field in graph["entity"]["fields"]] == ["Standard", "Clause", "DefinedTerm"]
    assert [field["type"] for field in graph["relation"]["fields"]] == ["REFERENCES_CLAUSE", "DEFINED_IN", "PART_OF"]
    assert graph["rechunk"] is False


def test_no_full_search_when_scope_has_no_metadata(monkeypatch) -> None:
    monkeypatch.delenv("RERANK_BASE_URL", raising=False)
    monkeypatch.delenv("RERANK_API_KEY", raising=False)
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
            json={
                "model": "jev-1.14.0",
                "answers": {
                    "d0": {"type": "noul", "noul": 0.1},
                    "d1": {"type": "noul", "noul": 0.88},
                },
            },
        )

    ranked, applied = rerank_clauses("کمک بلاعوض", clauses, config, post=post)
    assert applied is True
    assert seen["url"] == "https://api.metisai.ir/typesafe/v1/systemone"
    assert seen["headers"]["Authorization"] == "Bearer tpsg-test"
    assert seen["json"]["model"] == "jev-latest"
    assert seen["json"]["state"]["query"] == "کمک بلاعوض"
    assert seen["json"]["state"]["documents"] == [
        {"index": 0, "text": "کم ارتباط"},
        {"index": 1, "text": "خیلی مرتبط"},
    ]
    assert ranked == [
        {
            "content": "خیلی مرتبط",
            "score": 0.88,
            "mix_score": 0.1,
            "rerank_score": 0.88,
            "standard_id": "acc-41",
            "chunk_id": "b",
        }
    ]
    _ranked, applied_again, usage = rerank_clauses_detailed("کمک بلاعوض", clauses, config, post=post)
    assert applied_again is True
    assert usage["estimated"] is True
    assert usage["total_tokens"] == 6

    def reported(url, headers, json, timeout):
        return httpx.Response(
            200,
            json={
                "model": "jev-1.14.0",
                "answers": {
                    "d0": {"type": "noul", "noul": 0.1},
                    "d1": {"type": "noul", "noul": 0.5},
                },
                "usage": {"input_tokens": 30, "output_tokens": 11},
            },
        )

    _ranked, applied_reported, reported_usage = rerank_clauses_detailed("کمک بلاعوض", clauses, config, post=reported)
    assert applied_reported is True
    assert reported_usage == {"prompt_tokens": 30, "completion_tokens": 11, "total_tokens": 41}
    assert coerce_usage({"tokenUsage": {"input": 9, "output": 4}})["total_tokens"] == 13
    assert coerce_usage({"usage": {"prompt_tokens": 0, "total_tokens": 0}}) is None


def test_ask_sends_reranked_clauses_to_the_answer_model(monkeypatch) -> None:
    monkeypatch.setenv("RAGFLOW_API_KEY", "ragflow-test")

    class FakeClient:
        def close(self) -> None:
            return None

    class Finished:
        def invoke(self, initial):
            assert initial["question"] == "سوال"
            return {
                "question": "سوال",
                "standard_ids": ["acc-41", "acc-10"],
                "clauses": [{"content": "خیلی مرتبط", "score": 0.7, "standard_id": "acc-41", "need_ids": ["n1"]}],
                "rerank_model": "jina-reranker-v2-base-multilingual",
                "answer": "پاسخ",
                "full_retrieval_calls": 1,
            }

    monkeypatch.setattr("chatbots.audit_standards.retrieval.RagflowClient", lambda *args, **kwargs: FakeClient())
    monkeypatch.setattr("chatbots.audit_standards.retrieval.keyword_index_from_env", lambda: None)
    monkeypatch.setattr("chatbots.audit_standards.graph.build_graph", lambda **kwargs: Finished())
    result = ask("سوال")
    assert result["standard_ids"] == ["acc-41", "acc-10"]
    assert result["clauses"][0]["content"] == "خیلی مرتبط"
    assert result["clauses"][0]["score"] == 0.7
    assert result["rerank_model"] == "jina-reranker-v2-base-multilingual"
    assert result["answer"] == "پاسخ"


def test_rerank_score_floor_drops_low_relevance(monkeypatch) -> None:
    monkeypatch.setenv("RERANK_BASE_URL", "https://api.metisai.ir")
    monkeypatch.setenv("RERANK_API_KEY", "tpsg-test")
    config = load_rerank(config_dir=CONFIG_DIR)
    clauses = [
        {"content": "پایین", "score": 0.4, "standard_id": "acc-10", "chunk_id": "a"},
        {"content": "بالا", "score": 0.3, "standard_id": "acc-41", "chunk_id": "b"},
    ]

    def post(url, headers, json, timeout):
        return httpx.Response(
            200,
            json={
                "answers": {
                    "d0": {"type": "noul", "noul": 0.19},
                    "d1": {"type": "noul", "noul": 0.2},
                }
            },
        )

    ranked, applied = rerank_clauses("سوال", clauses, config, post=post)
    assert applied is True
    assert [item["chunk_id"] for item in ranked] == ["b"]
    assert ranked[0]["rerank_score"] == 0.2


def test_rerank_enabled_false_keeps_retrieval_order(monkeypatch) -> None:
    monkeypatch.setenv("RERANK_BASE_URL", "https://api.metisai.ir")
    monkeypatch.setenv("RERANK_API_KEY", "tpsg-test")
    config = load_rerank(config_dir=CONFIG_DIR)
    assert config is not None
    disabled = replace(config, enabled=False)
    clauses = [{"content": "اول", "score": 0.9, "chunk_id": str(index)} for index in range(10)]

    def post(url, headers, json, timeout):
        raise AssertionError("rerank must not be called when enabled is false")

    ranked, applied = rerank_clauses("سوال", clauses, disabled, post=post)
    assert applied is False
    assert ranked == clauses
    assert [item["chunk_id"] for item in limit_final_chunks(ranked, disabled)] == [str(index) for index in range(10)]


def test_final_chunks_keeps_the_leading_clauses() -> None:
    config = load_rerank(config_dir=CONFIG_DIR)
    clauses = [{"chunk_id": str(index)} for index in range(10)]
    assert [item["chunk_id"] for item in limit_final_chunks(clauses, config)] == [str(index) for index in range(10)]
    assert limit_final_chunks(clauses, None) == clauses


def test_scope_rerank_reports_unique_documents(monkeypatch) -> None:
    monkeypatch.setenv("RERANK_BASE_URL", "https://api.metisai.ir")
    monkeypatch.setenv("RERANK_API_KEY", "tpsg-test")
    seen = {}
    loaded = load_rerank

    def enabled_scope(name: str = "retrieval_full", *, config_dir):
        config = loaded(name, config_dir=config_dir)
        if name == "retrieval_scope" and config is not None:
            return replace(config, enabled=True)
        return config

    def post(url, headers, json, timeout):
        seen["count"] = len(json["state"]["documents"])
        seen["model"] = json["model"]
        return httpx.Response(
            200,
            json={
                "answers": {
                    "d2": {"type": "noul", "noul": 0.91},
                    "d3": {"type": "noul", "noul": 0.8},
                    "d0": {"type": "noul", "noul": 0.4},
                    "d4": {"type": "noul", "noul": 0.3},
                    "d1": {"type": "noul", "noul": 0.1},
                }
            },
        )

    class Api(FakeRagflow):
        def list_documents(self, dataset_id: str, *, metadata_condition: dict | None = None) -> list[dict]:
            if dataset_id == "scope-ds":
                return [
                    {"id": "doc-10", "name": "acc-10.md", "meta_fields": {"standard_id": "acc-10"}},
                    {"id": "doc-41", "name": "acc-41.md", "meta_fields": {"standard_id": "acc-41"}},
                    {"id": "doc-5", "name": "acc-5.md", "meta_fields": {"standard_id": "acc-5"}},
                    {"id": "doc-bare", "name": "bare.md", "meta_fields": {}},
                    ]
            return []

        def retrieve(self, **kwargs) -> dict:
            self.retrievals.append(kwargs)
            if kwargs["dataset_ids"] == ["scope-ds"]:
                return {
                    "chunks": [
                        {"id": "a", "document_id": "doc-10", "content": "ده", "similarity": 0.95},
                        {"id": "a2", "document_id": "doc-10", "content": "ده دوباره", "similarity": 0.9},
                        {"id": "b", "document_id": "doc-41", "content": "چهل و یک", "similarity": 0.4},
                        {"id": "c", "document_id": "doc-5", "content": "پنج", "similarity": 0.3},
                        {"id": "z", "document_id": "doc-bare", "content": "بدون", "similarity": 0.2},
                    ]
                }
            return {"chunks": []}

    monkeypatch.setattr("chatbots.audit_standards.retrieval.load_rerank", enabled_scope)
    monkeypatch.setattr("chatbots.audit_standards.retrieval.httpx.post", post)
    scope = _with_page_size(load_retrieval("retrieval_scope", config_dir=CONFIG_DIR), 5, unique_documents=2)
    result = run_ask(
        Api(),
        "سوال",
        scope_name="audit-standards-scope",
        full_name="audit-standards-full",
        scope=scope,
    )
    assert seen["count"] == 5
    assert seen["model"] == "jev-latest"
    assert [item["document_id"] for item in result["scope_chunks"]] == ["doc-41", "doc-5"]
    assert [item["chunk_id"] for item in result["scope_chunks"]] == ["b", "c"]
    assert result["standard_ids"] == ["acc-41", "acc-5"]
    assert result["unresolved_document_ids"] == ["doc-bare"]
    assert result["scope_chunks"][0]["rerank_score"] == 0.91
    assert result["scope_chunks"][0]["mix_score"] == 0.4
    assert result["full_retrieval_calls"] == 1
