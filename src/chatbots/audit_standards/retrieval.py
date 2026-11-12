"""Two-stage hybrid retrieval over this chatbot's RAGFlow datasets.

Stage 1 searches the scope dataset once. ``standard_id`` is read from each
hit's document metadata, not from the heading text. Stage 2 searches the full
dataset once, with every selected id in a single ``or`` metadata filter.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from typing import Protocol

import httpx

from chatbots.audit_standards.manifest import CONFIG_DIR, load_manifest
from shared.ragflow_client import RagflowClient, RagflowError
from shared.ragflow_config import (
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
    manifest = load_manifest()
    scope = load_retrieval("retrieval_scope", config_dir=manifest.config_dir)
    full = load_retrieval("retrieval_full", config_dir=manifest.config_dir)
    if scope_top is not None:
        scope = _with_page_size(scope, scope_top)
    if clause_top is not None:
        full = _with_page_size(full, clause_top)
    agent = load_answer_agent(manifest.config_dir)
    rerank = load_rerank(config_dir=manifest.config_dir)
    client = RagflowClient(base_url, api_key)
    try:
        result = run_ask(
            client,
            question,
            scope_name=manifest.dataset_scope,
            full_name=manifest.dataset_full,
            scope=scope,
            full=full,
        )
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
    scope = scope or load_retrieval("retrieval_scope", config_dir=CONFIG_DIR)
    full = full or load_retrieval("retrieval_full", config_dir=CONFIG_DIR)
    scope_part = retrieve_scope(api, question, scope, scope_name or scope.dataset_name_from_env())
    routed, unresolved = route_scope_chunks(scope_part["scope_chunks"], limit=scope.page_size)
    standard_ids = [item["standard_id"] for item in routed]
    clauses: list[dict] = []
    full_calls = 0
    if standard_ids:
        full_part = retrieve_full(api, question, full, full_name or full.dataset_name_from_env(), standard_ids)
        clauses = full_part["clauses"]
        full_calls = 1
    return {
        "question": question,
        "standard_ids": standard_ids,
        "unresolved_document_ids": unresolved,
        "scope_chunks": scope_part["scope_chunks"],
        "clauses": clauses,
        "full_retrieval_calls": full_calls,
    }


def retrieve_scope(api: RetrievalApi, question: str, scope: RetrievalConfig, scope_name: str) -> dict:
    scope_id = _require_dataset(api, scope_name)
    scope_hits = api.retrieve(
        question=question,
        dataset_ids=[scope_id],
        **_retrieval_kwargs(scope, scope.page_size, scope.metadata_condition()),
    )
    scope_meta = _standard_ids_by_document(api.list_documents(scope_id))
    return {
        "scope_chunks": [_slim_chunk(chunk, scope_meta) for chunk in _chunks(scope_hits)],
        "usage": coerce_usage(scope_hits),
    }


def retrieve_full(
    api: RetrievalApi,
    question: str,
    full: RetrievalConfig,
    full_name: str,
    standard_ids: list[str],
) -> dict:
    full_id = _require_dataset(api, full_name)
    condition = full.metadata_condition(standard_ids)
    full_hits = api.retrieve(
        question=question,
        dataset_ids=[full_id],
        **_retrieval_kwargs(full, full.page_size_for(len(standard_ids)), condition),
    )
    full_meta = _standard_ids_by_document(api.list_documents(full_id, metadata_condition=condition))
    return {
        "clauses": [_slim_chunk(chunk, full_meta) for chunk in _chunks(full_hits)],
        "usage": coerce_usage(full_hits),
    }


def route_scope_chunks(chunks: list[dict], *, limit: int) -> tuple[list[dict], list[str]]:
    routed: list[dict] = []
    unresolved: list[str] = []
    seen: set[str] = set()
    for chunk in chunks:
        document_id = str(chunk.get("document_id") or "")
        standard_id = str(chunk.get("standard_id") or "")
        if not standard_id:
            if document_id and document_id not in unresolved:
                unresolved.append(document_id)
            continue
        if standard_id in seen:
            continue
        seen.add(standard_id)
        score = chunk.get("score", 0)
        try:
            relevance = float(score)
        except (TypeError, ValueError):
            relevance = 0.0
        routed.append({"standard_id": standard_id, "document_id": document_id, "score": relevance})
        if len(routed) >= limit:
            break
    return routed, unresolved


def rerank_clauses(
    question: str,
    clauses: list[dict],
    config: RerankConfig | None,
    *,
    post=None,
) -> tuple[list[dict], bool]:
    """Order dataset B chunks with Metis. Skip when RERANK_BASE_URL or RERANK_API_KEY is empty."""
    ranked, applied, _usage = rerank_clauses_detailed(question, clauses, config, post=post)
    return ranked, applied


def rerank_clauses_detailed(
    question: str,
    clauses: list[dict],
    config: RerankConfig | None,
    *,
    post=None,
) -> tuple[list[dict], bool, dict | None]:
    if config is None or not clauses:
        return clauses, False, None
    base_url = os.environ.get("RERANK_BASE_URL", "").rstrip("/")
    api_key = os.environ.get("RERANK_API_KEY", "")
    if not base_url or not api_key:
        return clauses, False, None
    documents = [str(clause.get("content") or "") for clause in clauses]
    if not any(document.strip() for document in documents):
        return clauses, False, None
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
    return ranked, True, coerce_usage(payload)


def complete_answer(
    agent: AnswerAgentConfig,
    *,
    question: str,
    standard_ids: list[str],
    clauses: list[dict],
    history: list[dict] | None = None,
) -> str | None:
    """Call the OpenAI-compatible model named by the answer agent. Skip when it is not configured."""
    text, _usage = answer_model(
        agent,
        question=question,
        standard_ids=standard_ids,
        clauses=clauses,
        history=history,
    )
    return text


def answer_model(
    agent: AnswerAgentConfig,
    *,
    question: str,
    standard_ids: list[str],
    clauses: list[dict],
    history: list[dict] | None = None,
) -> tuple[str | None, dict | None]:
    base_url = os.environ.get(agent.base_url_env, "").rstrip("/")
    api_key = os.environ.get(agent.api_key_env, "")
    model = os.environ.get(agent.model_env, "")
    if not base_url or not api_key or not model:
        return None, None
    user = agent.render_user(
        question=question,
        standard_ids=standard_ids,
        clauses=with_standard_titles(clauses),
    )
    messages: list[dict[str, str]] = [{"role": "system", "content": agent.system_prompt}]
    for item in history or []:
        role = item.get("role")
        content = item.get("content")
        if role in {"user", "assistant"} and isinstance(content, str) and content:
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": user})
    response = httpx.post(
        f"{base_url}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": model,
            "temperature": agent.temperature,
            "messages": messages,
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
        text = str(payload["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError) as exc:
        raise RagflowError("Answer model response did not include a message") from exc
    return text, coerce_usage(payload)


def coerce_usage(payload: object) -> dict | None:
    """Return reported token counts. Missing fields stay null and are not estimated."""
    if not isinstance(payload, dict):
        return None
    raw = payload.get("usage")
    if not isinstance(raw, dict):
        return None
    prompt = _as_int(raw.get("prompt_tokens"))
    completion = _as_int(raw.get("completion_tokens"))
    total = _as_int(raw.get("total_tokens"))
    if prompt is None and completion is None and total is None:
        return None
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": total}


def _as_int(value: object) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _rerank_endpoint(base_url: str) -> str:
    suffix = "api/v1/reranking"
    if base_url.endswith(suffix):
        return base_url
    return f"{base_url}/{suffix}"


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


def with_standard_titles(clauses: list[dict]) -> list[dict]:
    """Fill standard_title from the local sidecar when the retrieval hit does not carry it."""
    index = standard_title_index()
    titled: list[dict] = []
    for chunk in clauses:
        item = dict(chunk)
        standard_id = str(item.get("standard_id") or "")
        if not item.get("standard_title") and standard_id in index:
            item["standard_title"] = index[standard_id]
        titled.append(item)
    return titled


@lru_cache(maxsize=1)
def standard_title_index() -> dict[str, str]:
    """Map standard_id to standard_title from dataset B's meta sidecars."""
    from chatbots.audit_standards.manifest import load_manifest
    from shared.paths import find_root

    directory = find_root() / load_manifest().data_paths.get("dataset_b", "")
    found: dict[str, str] = {}
    if not directory.is_dir():
        return found
    for path in sorted(directory.glob("*.meta.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        standard_id = str(payload.get("standard_id") or path.name.removesuffix(".meta.json"))
        title = payload.get("standard_title")
        if standard_id and title:
            found[standard_id] = str(title)
    return found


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


def _slim_chunk(chunk: dict, metadata: dict[str, str]) -> dict:
    document_id = str(chunk.get("document_id") or chunk.get("doc_id") or "")
    return {
        "content": chunk.get("content") or "",
        "document_id": document_id,
        "chunk_id": str(chunk.get("id") or ""),
        "score": _score(chunk),
        "standard_id": metadata.get(document_id, ""),
        "standard_title": standard_title_index().get(metadata.get(document_id, ""), ""),
    }


def _score(chunk: dict) -> float:
    value = chunk.get("similarity", chunk.get("score", 0))
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
