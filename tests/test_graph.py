from chatbots.audit_standards.agent.evidence import limit_merged_scope
from chatbots.audit_standards.agent.plan import InformationNeed, Plan
from chatbots.audit_standards.graph import build_graph
from chatbots.audit_standards.manifest import CONFIG_DIR, load_manifest
from shared.ragflow_config import load_answer_agent, load_planner_agent, load_rerank, load_retrieval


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


def _build(monkeypatch, **extra):
    monkeypatch.delenv("RERANK_BASE_URL", raising=False)
    monkeypatch.delenv("RERANK_API_KEY", raising=False)
    monkeypatch.delenv("ANSWER_BASE_URL", raising=False)
    monkeypatch.delenv("ANSWER_API_KEY", raising=False)
    monkeypatch.delenv("ANSWER_MODEL", raising=False)
    manifest = load_manifest()
    stages: list[str] = []
    graph = build_graph(
        api=FakeRagflow(),
        scope=load_retrieval("retrieval_scope", config_dir=CONFIG_DIR),
        full=load_retrieval("retrieval_full", config_dir=CONFIG_DIR),
        agent=load_answer_agent(CONFIG_DIR),
        planner=load_planner_agent(CONFIG_DIR),
        rerank=load_rerank(config_dir=CONFIG_DIR),
        scope_name=manifest.dataset_scope,
        full_name=manifest.dataset_full,
        on_stage=stages.append,
        **extra,
    )
    return graph, stages


def test_graph_emits_stages_and_routes_both_datasets(monkeypatch) -> None:
    graph, stages = _build(monkeypatch)
    result = graph.invoke({"question": "کمک بلاعوض", "history": []})
    assert stages == [
        "analyzing",
        "retrieving_scope",
        "reranking_scope",
        "routing",
        "retrieving_full",
        "reranking",
        "checking",
        "answering",
    ]
    assert result["standard_ids"] == ["acc-41", "acc-10"]
    assert result["clauses"][0]["standard_id"] == "acc-10"
    assert result["clauses"][0]["need_ids"] == ["n1"]
    assert result["status"] == "completed"
    assert result["answer"] is None
    assert result["followups"] == []
    assert result["needs"][0]["status"] == "satisfied"
    assert result["full_retrieval_calls"] == 1
    streamed = list(graph.stream({"question": "کمک بلاعوض", "history": []}, stream_mode="updates"))
    assert [next(iter(item)) for item in streamed] == [
        "analyzing",
        "gather_round",
        "checking",
        "answering",
    ]


def test_graph_skips_dataset_b_without_standard_ids(monkeypatch) -> None:
    class EmptyScope(FakeRagflow):
        def retrieve(self, **kwargs) -> dict:
            if kwargs["dataset_ids"] == ["scope-ds"]:
                return {"chunks": []}
            raise AssertionError("dataset B must not run without standard_ids")

    monkeypatch.delenv("RERANK_BASE_URL", raising=False)
    monkeypatch.delenv("RERANK_API_KEY", raising=False)
    monkeypatch.delenv("ANSWER_BASE_URL", raising=False)
    monkeypatch.delenv("ANSWER_API_KEY", raising=False)
    monkeypatch.delenv("ANSWER_MODEL", raising=False)
    manifest = load_manifest()
    stages: list[str] = []
    graph = build_graph(
        api=EmptyScope(),
        scope=load_retrieval("retrieval_scope", config_dir=CONFIG_DIR),
        full=load_retrieval("retrieval_full", config_dir=CONFIG_DIR),
        agent=load_answer_agent(CONFIG_DIR),
        planner=load_planner_agent(CONFIG_DIR),
        rerank=load_rerank(config_dir=CONFIG_DIR),
        scope_name=manifest.dataset_scope,
        full_name=manifest.dataset_full,
        on_stage=stages.append,
        max_rounds=1,
    )
    result = graph.invoke({"question": "بدون نتیجه", "history": []})
    assert result["standard_ids"] == []
    assert result["full_retrieval_calls"] == 0
    assert result["open_need_ids"] == ["n1"]
    assert "retrieving_full" in stages
    assert stages[-1] == "answering"


def test_limit_merged_scope_keeps_the_leading_documents() -> None:
    chunks = [{"standard_id": f"acc-{index}", "document_id": f"doc-{index}"} for index in range(20)]
    kept, standard_ids = limit_merged_scope(chunks, limit=16)
    assert [item["standard_id"] for item in kept] == [f"acc-{index}" for index in range(16)]
    assert standard_ids == [f"acc-{index}" for index in range(16)]
    same, same_ids = limit_merged_scope(chunks, limit=0)
    assert same == chunks
    assert same_ids == [f"acc-{index}" for index in range(20)]


def test_gather_caps_merged_scope_documents(monkeypatch) -> None:
    seen: dict[str, list[str]] = {}

    def planner(agent, *, question):
        return (
            Plan(
                intent="compare",
                needs=[
                    InformationNeed(id="n1", kind="other", query="یک"),
                    InformationNeed(id="n2", kind="other", query="دو"),
                ],
            ),
            None,
        )

    def route(api, query, scope, scope_name, keywords=None):
        start = 0 if query == "یک" else 10
        chunks = [
            {"standard_id": f"acc-{index}", "document_id": f"doc-{index}", "content": str(index)}
            for index in range(start, start + 10)
        ]
        return {
            "scope_chunks": chunks,
            "standard_ids": [item["standard_id"] for item in chunks],
            "unresolved_document_ids": [],
            "usage": None,
            "rerank_usage": None,
            "rerank_model": None,
        }

    def search(api, query, full, full_name, standard_ids, keywords=None):
        seen["standard_ids"] = list(standard_ids)
        return {"clauses": [{"content": "بند", "chunk_id": "b1", "standard_id": standard_ids[0]}], "usage": None}

    monkeypatch.setattr("chatbots.audit_standards.graph.run_planner", planner)
    monkeypatch.setattr("chatbots.audit_standards.graph.route_standards", route)
    monkeypatch.setattr("chatbots.audit_standards.graph.search_clauses", search)
    graph, _stages = _build(monkeypatch, max_rounds=1)
    result = graph.invoke({"question": "مقایسه", "history": []})
    expected = [f"acc-{index}" for index in range(16)]
    assert [item["standard_id"] for item in result["scope_chunks"]] == expected
    assert result["standard_ids"] == expected
    assert seen["standard_ids"] == expected


def test_graph_retries_when_need_stays_open(monkeypatch) -> None:
    calls = {"b": 0}

    class FlakyFull(FakeRagflow):
        def retrieve(self, **kwargs) -> dict:
            if kwargs["dataset_ids"] == ["scope-ds"]:
                return super().retrieve(**kwargs)
            calls["b"] += 1
            if calls["b"] == 1:
                return {"chunks": []}
            return super().retrieve(**kwargs)

    monkeypatch.delenv("RERANK_BASE_URL", raising=False)
    monkeypatch.delenv("RERANK_API_KEY", raising=False)
    monkeypatch.delenv("ANSWER_BASE_URL", raising=False)
    monkeypatch.delenv("ANSWER_API_KEY", raising=False)
    monkeypatch.delenv("ANSWER_MODEL", raising=False)
    manifest = load_manifest()
    stages: list[str] = []
    graph = build_graph(
        api=FlakyFull(),
        scope=load_retrieval("retrieval_scope", config_dir=CONFIG_DIR),
        full=load_retrieval("retrieval_full", config_dir=CONFIG_DIR),
        agent=load_answer_agent(CONFIG_DIR),
        planner=load_planner_agent(CONFIG_DIR),
        rerank=load_rerank(config_dir=CONFIG_DIR),
        scope_name=manifest.dataset_scope,
        full_name=manifest.dataset_full,
        on_stage=stages.append,
        max_rounds=2,
    )
    result = graph.invoke({"question": "کمک بلاعوض", "history": []})
    assert calls["b"] == 2
    assert len(result["gather_rounds"]) == 2
    assert result["needs"][0]["status"] == "satisfied"
    assert stages.count("analyzing") == 2
    assert stages.count("checking") == 2
    assert stages[-1] == "answering"
