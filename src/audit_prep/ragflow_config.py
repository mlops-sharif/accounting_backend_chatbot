"""Load the YAML retrieval settings and the final answer agent."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

from audit_prep.config import find_root
from audit_prep.ragflow_client import RagflowError


@dataclass(frozen=True)
class RetrievalConfig:
    dataset_env: str
    dataset_name: str
    page_size: int
    page_size_per_standard: int
    page_size_cap: int
    similarity_threshold: float
    keywords_similarity_weight: float
    keyword: bool
    use_kg: bool
    include_knowledge_compilation: bool
    metadata_logic: str
    metadata_conditions: tuple[dict, ...]

    def dataset_name_from_env(self) -> str:
        return os.environ.get(self.dataset_env, self.dataset_name)

    def page_size_for(self, standard_count: int) -> int:
        if standard_count <= 1 or self.page_size_per_standard <= 0:
            return self.page_size
        return min(self.page_size_cap, max(self.page_size, self.page_size_per_standard * standard_count))

    def metadata_condition(self, standard_ids: list[str] | None = None) -> dict:
        conditions = []
        for item in self.metadata_conditions:
            if item.get("value_from") == "selected_standard_ids":
                for standard_id in standard_ids or []:
                    conditions.append(
                        {
                            "name": item["name"],
                            "comparison_operator": item["comparison_operator"],
                            "value": standard_id,
                        }
                    )
                continue
            conditions.append(
                {
                    "name": item["name"],
                    "comparison_operator": item["comparison_operator"],
                    "value": item["value"],
                }
            )
        return {"logic": self.metadata_logic, "conditions": conditions}


@dataclass(frozen=True)
class RerankConfig:
    url: str
    api_key_env: str
    provider: str
    model: str
    top_n: int


@dataclass(frozen=True)
class AnswerAgentConfig:
    name: str
    model_env: str
    base_url_env: str
    api_key_env: str
    temperature: float
    system_prompt: str
    user_prompt: str

    def render_user(self, *, question: str, standard_ids: list[str], clauses: list[dict]) -> str:
        clause_text = "\n\n".join(
            f"[standard_id:{chunk.get('standard_id', '')}]\n{chunk.get('content', '')}" for chunk in clauses
        )
        return self.user_prompt.format(
            question=question,
            standard_ids=", ".join(standard_ids),
            clauses=clause_text,
        )


def config_dir() -> Path:
    return find_root() / "config" / "ragflow"


def load_retrieval(name: str) -> RetrievalConfig:
    payload = _read_yaml(config_dir() / f"{name}.yaml")
    dataset = payload["dataset"]
    retrieval = payload["retrieval"]
    metadata = payload["metadata_filter"]
    return RetrievalConfig(
        dataset_env=dataset["env"],
        dataset_name=dataset["name"],
        page_size=int(retrieval["page_size"]),
        page_size_per_standard=int(retrieval.get("page_size_per_standard", 0)),
        page_size_cap=int(retrieval.get("page_size_cap", retrieval["page_size"])),
        similarity_threshold=float(retrieval["similarity_threshold"]),
        keywords_similarity_weight=float(retrieval["keywords_similarity_weight"]),
        keyword=bool(retrieval["keyword"]),
        use_kg=bool(retrieval["use_kg"]),
        include_knowledge_compilation=bool(retrieval["include_knowledge_compilation"]),
        metadata_logic=str(metadata["logic"]),
        metadata_conditions=tuple(metadata["conditions"]),
    )


def load_rerank(name: str = "retrieval_full") -> RerankConfig | None:
    """Rerank settings for dataset B. Missing section means leave the retrieval order."""
    payload = _read_yaml(config_dir() / f"{name}.yaml")
    rerank = payload.get("rerank")
    if not isinstance(rerank, dict):
        return None
    return RerankConfig(
        url=str(rerank["url"]),
        api_key_env=str(rerank["api_key_env"]),
        provider=str(rerank["provider"]),
        model=str(rerank["model"]),
        top_n=int(rerank["top_n"]),
    )


def load_answer_agent() -> AnswerAgentConfig:
    payload = _read_yaml(config_dir() / "answer_agent.yaml")
    return AnswerAgentConfig(
        name=str(payload["name"]),
        model_env=str(payload["model_env"]),
        base_url_env=str(payload["base_url_env"]),
        api_key_env=str(payload["api_key_env"]),
        temperature=float(payload["temperature"]),
        system_prompt=str(payload["system_prompt"]).strip(),
        user_prompt=str(payload["user_prompt"]).strip() + "\n",
    )


def _read_yaml(path: Path) -> dict:
    if not path.is_file():
        raise RagflowError(f"Missing RAGFlow config {path}.")
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise RagflowError(f"{path} must be a YAML mapping.")
    return loaded
