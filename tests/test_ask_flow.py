import os
from pathlib import Path

from audit_prep.config import load_project_env
import yaml

from audit_prep.config import find_root
from audit_prep.ragflow_config import load_answer_agent, load_retrieval
from audit_prep.ask_flow import run_ask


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
    scope = load_retrieval("retrieval_scope")
    full = load_retrieval("retrieval_full")
    agent = load_answer_agent()
    assert scope.metadata_condition()["conditions"] == [
        {"name": "approval_status", "comparison_operator": "=", "value": "مصوب"}
    ]
    assert full.metadata_condition(["acc-41", "acc-10"])["logic"] == "or"
    assert full.page_size_for(2) == 16
    rendered = agent.render_user(question="سوال", standard_ids=["acc-10"], clauses=[{"standard_id": "acc-10", "content": "### بند ۳"}])
    assert "acc-10" in rendered
    assert "### بند ۳" in rendered
    assert "Persian" in agent.system_prompt
    graph = yaml.safe_load((find_root() / "config" / "ragflow" / "compilation_graph.yaml").read_text(encoding="utf-8"))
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
