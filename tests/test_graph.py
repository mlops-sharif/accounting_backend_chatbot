from chatbots.audit_standards.graph import build_graph
from chatbots.audit_standards.manifest import CONFIG_DIR, load_manifest
from shared.ragflow_config import load_answer_agent, load_rerank, load_retrieval


class FakeRagflow:
    def find_dataset(self, name: str) -> str:
        return {"audit-standards-scope": "scope-ds", "audit-standards-full": "full-ds"}[name]

    def list_documents(self, dataset_id: str, *, metadata_condition: dict | None = None) -> list[dict]:
        if dataset_id == "scope-ds":
            return [
                {"id": "doc-10", "meta_fields": {"standard_id": "acc-10"}},
                {"id": "doc-41", "meta_fields": {"standard_id": "acc-41"}},
            ]
        return [
            {"id": "full-41", "meta_fields": {"standard_id": "acc-41"}},
            {"id": "full-10", "meta_fields": {"standard_id": "acc-10"}},
        ]

    def retrieve(self, **kwargs) -> dict:
        if kwargs["dataset_ids"] == ["scope-ds"]:
            return {
                "chunks": [
                    {"id": "c1", "document_id": "doc-41", "content": "شماره ۴۱", "similarity": 0.9},
                    {"id": "c2", "document_id": "doc-10", "content": "شماره ۱۰", "similarity": 0.7},
                ]
            }
        return {"chunks": [{"id": "b1", "document_id": "full-10", "content": "### بند ۳", "similarity": 0.5}]}


def test_graph_emits_stages_and_routes_both_datasets(monkeypatch) -> None:
    monkeypatch.delenv("RERANK_BASE_URL", raising=False)
    monkeypatch.delenv("RERANK_API_KEY", raising=False)
    monkeypatch.delenv("ANSWER_BASE_URL", raising=False)
    manifest = load_manifest()
    stages: list[str] = []
    graph = build_graph(
        api=FakeRagflow(),
        scope=load_retrieval("retrieval_scope", config_dir=CONFIG_DIR),
        full=load_retrieval("retrieval_full", config_dir=CONFIG_DIR),
        agent=load_answer_agent(CONFIG_DIR),
        rerank=load_rerank(config_dir=CONFIG_DIR),
        scope_name=manifest.dataset_scope,
        full_name=manifest.dataset_full,
        on_stage=stages.append,
    )
    result = graph.invoke({"question": "کمک بلاعوض", "history": []})
    assert stages == ["retrieving_scope", "reranking_scope", "routing", "retrieving_full", "reranking", "answering"]
    assert result["standard_ids"] == ["acc-41", "acc-10"]
    assert result["clauses"][0]["standard_id"] == "acc-10"
    assert result["status"] == "completed"
    assert result["answer"] is None
    streamed = list(graph.stream({"question": "کمک بلاعوض", "history": []}, stream_mode="updates"))
    assert [next(iter(item)) for item in streamed] == [
        "retrieving_scope",
        "reranking_scope",
        "routing",
        "retrieving_full",
        "reranking",
        "answering",
    ]
