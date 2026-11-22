"""Load YAML retrieval settings and the final answer agent for one chatbot."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

from shared.ragflow_client import RagflowError


@dataclass(frozen=True)
class RetrievalConfig:
    dataset_env: str
    dataset_name: str
    page_size: int
    page_size_per_standard: int
    page_size_cap: int
    similarity_threshold: float
    keywords_similarity_weight: float
    keyword_weight: float
    embedding_weight: float
    candidate_size: int
    unique_documents: int
    merged_documents: int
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

    def candidate_pool(self, final_size: int) -> int:
        """How many hits to take from each retriever before the weighted mix is cut to ``final_size``."""
        if self.candidate_size <= 0:
            return final_size
        return max(final_size, self.candidate_size)

    def final_documents(self) -> int:
        """Distinct documents kept from one stage A search. ``page_size`` is the fallback when this is unset."""
        if self.unique_documents > 0:
            return self.unique_documents
        return self.page_size

    def merged_document_limit(self) -> int:
        """Distinct stage A documents kept after every search in the turn is merged. Zero means no extra cap."""
        return self.merged_documents if self.merged_documents > 0 else 0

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
    provider: str
    model: str
    top_n: int
    score_floor: float
    final_chunks: int
    enabled: bool = True


@dataclass(frozen=True)
class AnswerAgentConfig:
    name: str
    model_env: str
    base_url_env: str
    api_key_env: str
    temperature: float
    system_prompt: str
    user_prompt: str

    def render_user(
        self,
        *,
        question: str,
        standard_ids: list[str],
        clauses: list[dict],
        coverage: str = "",
    ) -> str:
        """Name each clause by standard_title so the model cites the document, not its id."""
        names: list[str] = []
        seen: set[str] = set()
        for standard_id in standard_ids:
            title = ""
            for chunk in clauses:
                if chunk.get("standard_id") == standard_id and chunk.get("standard_title"):
                    title = str(chunk["standard_title"])
                    break
            label = title or standard_id
            if label and label not in seen:
                seen.add(label)
                names.append(label)
        clause_text = "\n\n".join(
            "[standard_title:{title}]\n{content}".format(
                title=chunk.get("standard_title") or chunk.get("standard_id") or "",
                content=chunk.get("content") or "",
            )
            for chunk in clauses
        )
        return self.user_prompt.format(
            question=question,
            standards="\n".join(f"- {name}" for name in names) or "-",
            clauses=clause_text,
            coverage=coverage or "-",
        )


@dataclass(frozen=True)
class PlannerAgentConfig:
    name: str
    model_env: str
    base_url_env: str
    api_key_env: str
    temperature: float
    max_rounds: int
    system_prompt: str
    user_prompt: str
    refine_system_prompt: str
    refine_user_prompt: str


def load_retrieval(name: str, *, config_dir: Path) -> RetrievalConfig:
    payload = _read_yaml(config_dir / f"{name}.yaml")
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
        keyword_weight=float(retrieval.get("keyword_weight", retrieval["keywords_similarity_weight"])),
        embedding_weight=float(
            retrieval.get("embedding_weight", 1 - float(retrieval["keywords_similarity_weight"]))
        ),
        candidate_size=int(retrieval.get("candidate_size", 0)),
        unique_documents=int(retrieval.get("unique_documents", 0)),
        merged_documents=int(retrieval.get("merged_documents", 0)),
        keyword=bool(retrieval["keyword"]),
        use_kg=bool(retrieval["use_kg"]),
        include_knowledge_compilation=bool(retrieval["include_knowledge_compilation"]),
        metadata_logic=str(metadata["logic"]),
        metadata_conditions=tuple(metadata["conditions"]),
    )


def load_rerank(name: str = "retrieval_full", *, config_dir: Path) -> RerankConfig | None:
    """Rerank settings for one retrieval YAML. A missing section leaves that stage in retrieval order.

    ``enabled: false`` keeps the same settings for the later clause cap, and the rerank call is skipped.
    """
    payload = _read_yaml(config_dir / f"{name}.yaml")
    rerank = payload.get("rerank")
    if not isinstance(rerank, dict):
        return None
    enabled = rerank.get("enabled", True)
    if not isinstance(enabled, bool):
        raise RagflowError(f"{name}.yaml rerank.enabled must be true or false")
    return RerankConfig(
        provider=str(rerank["provider"]),
        model=str(rerank["model"]),
        top_n=int(rerank["top_n"]),
        score_floor=float(rerank.get("score_floor", 0)),
        final_chunks=int(rerank.get("final_chunks", 0)),
        enabled=enabled,
    )


def load_answer_agent(config_dir: Path) -> AnswerAgentConfig:
    payload = _read_yaml(config_dir / "answer_agent.yaml")
    return AnswerAgentConfig(
        name=str(payload["name"]),
        model_env=str(payload["model_env"]),
        base_url_env=str(payload["base_url_env"]),
        api_key_env=str(payload["api_key_env"]),
        temperature=float(payload["temperature"]),
        system_prompt=str(payload["system_prompt"]).strip(),
        user_prompt=str(payload["user_prompt"]).strip() + "\n",
    )


def load_planner_agent(config_dir: Path) -> PlannerAgentConfig:
    payload = _read_yaml(config_dir / "planner_agent.yaml")
    return PlannerAgentConfig(
        name=str(payload["name"]),
        model_env=str(payload["model_env"]),
        base_url_env=str(payload["base_url_env"]),
        api_key_env=str(payload["api_key_env"]),
        temperature=float(payload["temperature"]),
        max_rounds=max(1, int(payload.get("max_rounds", 2))),
        system_prompt=str(payload["system_prompt"]).strip(),
        user_prompt=str(payload["user_prompt"]).strip() + "\n",
        refine_system_prompt=str(payload["refine_system_prompt"]).strip(),
        refine_user_prompt=str(payload["refine_user_prompt"]).strip() + "\n",
    )


def _read_yaml(path: Path) -> dict:
    if not path.is_file():
        raise RagflowError(f"Missing RAGFlow config {path}.")
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise RagflowError(f"{path} must be a YAML mapping.")
    return loaded
