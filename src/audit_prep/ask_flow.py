"""Two-stage hybrid retrieval over the RAGFlow datasets.

Stage 1 searches the scope dataset once. ``standard_id`` is read from each
hit's document metadata, not from the heading text. Stage 2 searches the full
dataset once, with every selected id in a single ``or`` metadata filter.
"""

from __future__ import annotations

import os
from typing import Protocol

import httpx

from audit_prep.ragflow_client import RagflowClient, RagflowError
from audit_prep.ragflow_config import (
    AnswerAgentConfig,
    RerankConfig,
    RetrievalConfig,
    load_answer_agent,
    load_rerank,
    load_retrieval,
)


class RetrievalApi(Protocol):
    def find_dataset(self, name: str) -> str | None: ...

    def list_documents(self, dataset_id: str, *, metadata_condition: dict | None = None) -> list[dict]: ...

    def retrieve(
        self,
        *,
        question: str,
        dataset_ids: list[str],
        page_size: int,
        metadata_condition: dict | None = None,
        similarity_threshold: float = 0.2,
        keywords_similarity_weight: float = 0.7,
        keyword: bool = False,
        use_kg: bool = False,
        include_knowledge_compilation: bool = False,
    ) -> dict: ...


def ask(question: str, *, scope_top: int | None = None, clause_top: int | None = None) -> dict:
    """Run both retrieval stages, rerank dataset B, then answer when the model endpoint is set."""
    question = question.strip()
    if not question:
        raise RagflowError("Question is empty.")
    base_url = os.environ.get("RAGFLOW_BASE_URL", "http://localhost:9380")
    api_key = os.environ.get("RAGFLOW_API_KEY", "")
    if not api_key:
        raise RagflowError("Set RAGFLOW_API_KEY to a RAGFlow API token.")
    scope = load_retrieval("retrieval_scope")
    full = load_retrieval("retrieval_full")
    if scope_top is not None:
        scope = _with_page_size(scope, scope_top)
    if clause_top is not None:
        full = _with_page_size(full, clause_top)
    agent = load_answer_agent()
    rerank = load_rerank()
    client = RagflowClient(base_url, api_key)
    try:
        result = run_ask(client, question, scope=scope, full=full)
    finally:
        client.close()
    clauses, applied = rerank_clauses(question, result["clauses"], rerank)
    result["clauses"] = clauses
    result["rerank_model"] = rerank.model if applied and rerank is not None else None
    result["answer_agent"] = agent.name
    result["answer"] = complete_answer(agent, question=question, standard_ids=result["standard_ids"], clauses=clauses)
    return result


def run_ask(
    api: RetrievalApi,
    question: str,
    *,
    scope_name: str | None = None,
    full_name: str | None = None,
    scope: RetrievalConfig | None = None,
    full: RetrievalConfig | None = None,
) -> dict:
    scope = scope or load_retrieval("retrieval_scope")
    full = full or load_retrieval("retrieval_full")
    scope_id = _require_dataset(api, scope_name or scope.dataset_name_from_env())
    full_id = _require_dataset(api, full_name or full.dataset_name_from_env())
    scope_hits = api.retrieve(question=question, dataset_ids=[scope_id], **_retrieval_kwargs(scope, scope.page_size, scope.metadata_condition()))
    scope_meta = _standard_ids_by_document(api.list_documents(scope_id))
    routed, unresolved = _route_scope_hits(_chunks(scope_hits), scope_meta, limit=scope.page_size)
    standard_ids = [item["standard_id"] for item in routed]
    clauses: list[dict] = []
    full_calls = 0
    if standard_ids:
        full_calls = 1
        condition = full.metadata_condition(standard_ids)
        full_hits = api.retrieve(
            question=question,
            dataset_ids=[full_id],
            **_retrieval_kwargs(full, full.page_size_for(len(standard_ids)), condition),
        )
        full_meta = _standard_ids_by_document(api.list_documents(full_id, metadata_condition=condition))
        clauses = [_slim_chunk(chunk, full_meta) for chunk in _chunks(full_hits)]
    return {
        "question": question,
        "standard_ids": standard_ids,
        "unresolved_document_ids": unresolved,
        "scope_chunks": [_slim_chunk(chunk, scope_meta) for chunk in _chunks(scope_hits)],
        "clauses": clauses,
        "full_retrieval_calls": full_calls,
    }


def rerank_clauses(
    question: str,
    clauses: list[dict],
    config: RerankConfig | None,
    *,
    post=None,
) -> tuple[list[dict], bool]:
    """Order dataset B chunks with Metis. Skip when RERANK_BASE_URL or RERANK_API_KEY is empty."""
    if config is None or not clauses:
        return clauses, False
    base_url = os.environ.get("RERANK_BASE_URL", "").rstrip("/")
    api_key = os.environ.get("RERANK_API_KEY", "")
    if not base_url or not api_key:
        return clauses, False
    documents = [str(clause.get("content") or "") for clause in clauses]
    if not any(document.strip() for document in documents):
        return clauses, False
    top_n = len(documents) if config.top_n <= 0 else min(config.top_n, len(documents))
    sender = post or httpx.post
    response = sender(
        _rerank_endpoint(base_url),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": {"name": config.provider, "model": config.model},
            "query": question,
            "documents": documents,
            "topN": top_n,
        },
        timeout=httpx.Timeout(60.0),
    )
    try:
        payload = response.json()
    except ValueError as exc:
        raise RagflowError(f"Rerank model returned a non-JSON response ({response.status_code})") from exc
    if response.status_code >= 400:
        message = payload.get("error", payload) if isinstance(payload, dict) else payload
        raise RagflowError(f"Rerank model failed: {message}")
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        raise RagflowError("Rerank model response did not include results")
    ranked: list[dict] = []
    for item in results:
        if not isinstance(item, dict) or not isinstance(item.get("index"), int):
            raise RagflowError("Rerank result is missing index")
        index = item["index"]
        if index < 0 or index >= len(clauses):
            raise RagflowError(f"Rerank result index {index} is outside the clause list")
        score = item.get("relevanceScore", item.get("relevance_score"))
        try:
            relevance = float(score)
        except (TypeError, ValueError) as exc:
            raise RagflowError("Rerank result is missing relevanceScore") from exc
        clause = dict(clauses[index])
        clause["score"] = relevance
        ranked.append(clause)
    return ranked, True


def _rerank_endpoint(base_url: str) -> str:
    suffix = "api/v1/reranking"
    if base_url.endswith(suffix):
        return base_url
    return f"{base_url}/{suffix}"


def complete_answer(agent: AnswerAgentConfig, *, question: str, standard_ids: list[str], clauses: list[dict]) -> str | None:
    """Call the OpenAI-compatible model named by the answer agent. Skip when it is not configured."""
    base_url = os.environ.get(agent.base_url_env, "").rstrip("/")
    api_key = os.environ.get(agent.api_key_env, "")
    model = os.environ.get(agent.model_env, "")
    if not base_url or not api_key or not model:
        return None
    user = agent.render_user(question=question, standard_ids=standard_ids, clauses=clauses)
    response = httpx.post(
        f"{base_url}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": model,
            "temperature": agent.temperature,
            "messages": [
                {"role": "system", "content": agent.system_prompt},
                {"role": "user", "content": user},
            ],
        },
        timeout=httpx.Timeout(180.0),
    )
    try:
        payload = response.json()
    except ValueError as exc:
        raise RagflowError(f"Answer model returned a non-JSON response ({response.status_code})") from exc
    if response.status_code >= 400:
        message = payload.get("error", payload) if isinstance(payload, dict) else payload
        raise RagflowError(f"Answer model failed: {message}")
    try:
        return str(payload["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError) as exc:
        raise RagflowError("Answer model response did not include a message") from exc


def _retrieval_kwargs(config: RetrievalConfig, page_size: int, metadata_condition: dict) -> dict:
    return {
        "page_size": page_size,
        "metadata_condition": metadata_condition,
        "similarity_threshold": config.similarity_threshold,
        "keywords_similarity_weight": config.keywords_similarity_weight,
        "keyword": config.keyword,
        "use_kg": config.use_kg,
        "include_knowledge_compilation": config.include_knowledge_compilation,
    }


def _with_page_size(config: RetrievalConfig, page_size: int) -> RetrievalConfig:
    return RetrievalConfig(
        dataset_env=config.dataset_env,
        dataset_name=config.dataset_name,
        page_size=page_size,
        page_size_per_standard=config.page_size_per_standard,
        page_size_cap=config.page_size_cap,
        similarity_threshold=config.similarity_threshold,
        keywords_similarity_weight=config.keywords_similarity_weight,
        keyword=config.keyword,
        use_kg=config.use_kg,
        include_knowledge_compilation=config.include_knowledge_compilation,
        metadata_logic=config.metadata_logic,
        metadata_conditions=config.metadata_conditions,
    )


def _require_dataset(api: RetrievalApi, name: str) -> str:
    dataset_id = api.find_dataset(name)
    if not dataset_id:
        raise RagflowError(f"RAGFlow has no dataset named {name}.")
    return dataset_id


def _chunks(payload: dict) -> list[dict]:
    chunks = payload.get("chunks")
    if not isinstance(chunks, list):
        return []
    return [chunk for chunk in chunks if isinstance(chunk, dict)]


def _standard_ids_by_document(documents: list[dict]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for document in documents:
        document_id = document.get("id") or document.get("document_id")
        standard_id = _standard_id(document)
        if document_id and standard_id:
            mapping[str(document_id)] = standard_id
    return mapping


def _standard_id(document: dict) -> str:
    meta = document.get("meta_fields")
    if isinstance(meta, dict) and meta.get("standard_id"):
        return str(meta["standard_id"])
    return ""


def _route_scope_hits(chunks: list[dict], metadata: dict[str, str], *, limit: int) -> tuple[list[dict], list[str]]:
    routed: list[dict] = []
    unresolved: list[str] = []
    seen: set[str] = set()
    for chunk in chunks:
        document_id = str(chunk.get("document_id") or chunk.get("doc_id") or "")
        standard_id = metadata.get(document_id, "")
        if not standard_id:
            if document_id and document_id not in unresolved:
                unresolved.append(document_id)
            continue
        if standard_id in seen:
            continue
        seen.add(standard_id)
        routed.append({"standard_id": standard_id, "document_id": document_id, "score": _score(chunk)})
        if len(routed) >= limit:
            break
    return routed, unresolved


def _slim_chunk(chunk: dict, metadata: dict[str, str]) -> dict:
    document_id = str(chunk.get("document_id") or chunk.get("doc_id") or "")
    return {
        "content": chunk.get("content") or "",
        "document_id": document_id,
        "chunk_id": str(chunk.get("id") or ""),
        "score": _score(chunk),
        "standard_id": metadata.get(document_id, ""),
    }


def _score(chunk: dict) -> float:
    value = chunk.get("similarity", chunk.get("score", 0))
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
