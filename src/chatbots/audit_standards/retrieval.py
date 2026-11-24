"""Two-stage hybrid retrieval over this chatbot's RAGFlow datasets.

Stage 1 searches the scope dataset once. ``standard_id`` is read from each
hit's document metadata, not from the heading text. Stage 2 searches the full
dataset once, with every selected id in a single ``or`` metadata filter.
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from typing import Protocol

import httpx

from chatbots.audit_standards.followups import split_followups
from chatbots.audit_standards.manifest import CONFIG_DIR, load_manifest
from chatbots.audit_standards.preprocess.answer_prose import tidy_answer_prose
from shared.keyword_index import KeywordSearch, keyword_index_from_env
from shared.ragflow_client import RagflowClient, RagflowError
from shared.sessions import add_usage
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
    """Run the plan → gather → check → answer graph, then return the final state."""
    from chatbots.audit_standards.graph import build_graph
    from shared.ragflow_config import load_planner_agent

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
        scope = _with_page_size(scope, scope_top, unique_documents=scope_top)
    if clause_top is not None:
        full = _with_page_size(full, clause_top)
    agent = load_answer_agent(manifest.config_dir)
    planner = load_planner_agent(manifest.config_dir)
    rerank = load_rerank(config_dir=manifest.config_dir)
    client = RagflowClient(base_url, api_key)
    keywords = keyword_index_from_env()
    try:
        graph = build_graph(
            api=client,
            scope=scope,
            full=full,
            agent=agent,
            planner=planner,
            rerank=rerank,
            scope_name=manifest.dataset_scope,
            full_name=manifest.dataset_full,
            keywords=keywords,
        )
        return graph.invoke({"question": question, "history": []})
    finally:
        client.close()
        if keywords is not None:
            keywords.close()


def run_ask(
    api: RetrievalApi,
    question: str,
    *,
    scope_name: str | None = None,
    full_name: str | None = None,
    scope: RetrievalConfig | None = None,
    full: RetrievalConfig | None = None,
    keywords: KeywordSearch | None = None,
) -> dict:
    scope = scope or load_retrieval("retrieval_scope", config_dir=CONFIG_DIR)
    full = full or load_retrieval("retrieval_full", config_dir=CONFIG_DIR)
    scope_part = retrieve_scope(
        api, question, scope, scope_name or scope.dataset_name_from_env(), keywords=keywords
    )
    scope_part = {**scope_part, **finish_scope(question, scope_part["scope_chunks"], scope)}
    routed, unresolved = route_scope_chunks(scope_part["scope_chunks"], limit=scope.final_documents())
    for document_id in scope_part.get("unresolved_document_ids") or []:
        if document_id not in unresolved:
            unresolved.append(document_id)
    standard_ids = [item["standard_id"] for item in routed]
    clauses: list[dict] = []
    full_calls = 0
    if standard_ids:
        full_part = retrieve_full(
            api,
            question,
            full,
            full_name or full.dataset_name_from_env(),
            standard_ids,
            keywords=keywords,
        )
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


def retrieve_scope(
    api: RetrievalApi,
    question: str,
    scope: RetrievalConfig,
    scope_name: str,
    *,
    keywords: KeywordSearch | None = None,
) -> dict:
    scope_id = _require_dataset(api, scope_name)
    condition = scope.metadata_condition()
    pool = scope.candidate_pool(scope.final_documents())
    scope_hits = api.retrieve(
        question=question,
        dataset_ids=[scope_id],
        **_retrieval_kwargs(scope, pool, condition, mix=keywords is not None),
    )
    documents = api.list_documents(scope_id)
    scope_meta = _standard_ids_by_document(documents)
    names = _document_names(documents)
    embedding = [
        _slim_chunk(chunk, scope_meta, names=names, vector=keywords is not None) for chunk in _chunks(scope_hits)
    ]
    chunks = embedding
    if keywords is not None:
        keyword_hits = keywords.search(
            question=question,
            dataset_name=scope_name,
            size=pool,
            metadata_condition=condition,
        )
        chunks = mix_chunks(
            embedding,
            keyword_hits,
            keyword_weight=scope.keyword_weight,
            embedding_weight=scope.embedding_weight,
            limit=pool,
            similarity_threshold=scope.similarity_threshold,
        )
    _fill_document_names(chunks, names)
    return {"scope_chunks": chunks, "usage": coerce_usage(scope_hits) or counted_usage([question])}


def finish_scope(question: str, chunks: list[dict], scope: RetrievalConfig) -> dict:
    """Rerank the mixed scope pool, then keep one chunk per document."""
    rerank = load_rerank("retrieval_scope", config_dir=CONFIG_DIR)
    ranked, applied, rerank_usage = rerank_clauses_detailed(question, chunks, rerank)
    unique, unresolved = select_scope_documents(ranked, scope.final_documents())
    return {
        "scope_chunks": unique,
        "unresolved_document_ids": unresolved,
        "rerank_usage": rerank_usage,
        "rerank_model": rerank.model if applied and rerank is not None else None,
    }


def retrieve_full(
    api: RetrievalApi,
    question: str,
    full: RetrievalConfig,
    full_name: str,
    standard_ids: list[str],
    *,
    keywords: KeywordSearch | None = None,
) -> dict:
    full_id = _require_dataset(api, full_name)
    condition = full.metadata_condition(standard_ids)
    final_size = full.page_size_for(len(standard_ids))
    full_hits = api.retrieve(
        question=question,
        dataset_ids=[full_id],
        **_retrieval_kwargs(full, final_size, condition, mix=keywords is not None),
    )
    documents = api.list_documents(full_id, metadata_condition=condition)
    full_meta = _standard_ids_by_document(documents)
    names = _document_names(documents)
    embedding = [
        _slim_chunk(chunk, full_meta, names=names, vector=keywords is not None) for chunk in _chunks(full_hits)
    ]
    clauses = embedding
    if keywords is not None:
        keyword_hits = keywords.search(
            question=question,
            dataset_name=full_name,
            size=full.candidate_pool(final_size),
            metadata_condition=condition,
        )
        clauses = mix_chunks(
            embedding,
            keyword_hits,
            keyword_weight=full.keyword_weight,
            embedding_weight=full.embedding_weight,
            limit=final_size,
            similarity_threshold=full.similarity_threshold,
        )
    _fill_document_names(clauses, names)
    return {"clauses": clauses, "usage": coerce_usage(full_hits) or counted_usage([question])}


def mix_chunks(
    embedding: list[dict],
    keyword: list[dict],
    *,
    keyword_weight: float,
    embedding_weight: float,
    limit: int,
    similarity_threshold: float,
) -> list[dict]:
    """Combine the two candidate lists the way RAGFlow mixes its channels.

    ``score = keyword_weight * keyword + embedding_weight * embedding``. Set the
    weights so they sum to 1 when ``similarity_threshold`` should stay on a 0–1
    scale. Keyword scores are divided by the best keyword score in this pool so
    they sit on the same 0–1 scale as RAGFlow's vector similarity. A chunk found
    by only one channel scores 0 on the other.
    """
    if keyword_weight < 0 or embedding_weight < 0:
        raise RagflowError("keyword_weight and embedding_weight must be zero or positive.")
    if keyword_weight == 0 and embedding_weight == 0:
        raise RagflowError("Set keyword_weight or embedding_weight above zero.")
    by_keyword = _normalize_keyword({_hit_key(chunk): chunk for chunk in keyword})
    by_embedding = {_hit_key(chunk): chunk for chunk in embedding}
    order: list[str] = []
    for key in [*by_keyword, *by_embedding]:
        if key not in order:
            order.append(key)
    mixed: list[dict] = []
    for key in order:
        keyword_hit = by_keyword.get(key)
        embedding_hit = by_embedding.get(key)
        keyword_score = float(keyword_hit["unit"]) if keyword_hit else 0.0
        embedding_score = float(embedding_hit["score"]) if embedding_hit else 0.0
        score = keyword_weight * keyword_score + embedding_weight * embedding_score
        if score < similarity_threshold:
            continue
        base = dict(embedding_hit or keyword_hit or {})
        base.pop("unit", None)
        if embedding_hit and keyword_hit:
            if not base.get("standard_id"):
                base["standard_id"] = keyword_hit.get("standard_id") or ""
            if not base.get("standard_title"):
                base["standard_title"] = keyword_hit.get("standard_title") or ""
        base["score"] = score
        base["mix_score"] = score
        base["keyword_score"] = keyword_score
        base["embedding_score"] = embedding_score
        mixed.append(base)
    mixed.sort(key=lambda chunk: float(chunk["score"]), reverse=True)
    if limit > 0:
        return mixed[:limit]
    return mixed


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
        if len(routed) >= limit:
            continue
        routed.append({"standard_id": standard_id, "document_id": document_id, "score": relevance})
    return routed, unresolved


def select_scope_documents(chunks: list[dict], limit: int) -> tuple[list[dict], list[str]]:
    """One chunk per standard, in ranked order, until ``limit`` documents.

    A file with no ``standard_id`` is reported as unresolved and does not take a slot.
    A later chunk of a document already chosen is dropped.
    """
    routed, unresolved = route_scope_chunks(chunks, limit=limit)
    first: dict[str, dict] = {}
    seen_documents: set[str] = set()
    for chunk in chunks:
        standard_id = str(chunk.get("standard_id") or "")
        document_id = str(chunk.get("document_id") or "")
        if not standard_id or standard_id in first:
            continue
        if document_id and document_id in seen_documents:
            continue
        if document_id:
            seen_documents.add(document_id)
        first[standard_id] = chunk
    chosen = [first[item["standard_id"]] for item in routed if item["standard_id"] in first]
    return chosen, unresolved


def limit_final_chunks(chunks: list[dict], config: RerankConfig | None) -> list[dict]:
    """Keep the first ``final_chunks`` clauses. Zero or a missing config leaves the list as it is."""
    if config is None or config.final_chunks <= 0:
        return chunks
    return chunks[: config.final_chunks]


# The Metis catalog name jev-reranker-latest is scored through System One as jev-latest.
_TYPESAFE_SYSTEMONE_MODEL = {"jev-reranker-latest": "jev-latest"}
_TYPESAFE_RERANK_BATCH = 8


def _typesafe_endpoint(base_url: str) -> str:
    suffix = "typesafe/v1/systemone"
    if base_url.endswith(suffix):
        return base_url
    return f"{base_url}/{suffix}"


def _read_model_payload(response, *, label: str) -> dict:
    try:
        payload = response.json()
    except ValueError as exc:
        raise RagflowError(f"{label} returned a non-JSON response ({response.status_code})") from exc
    if response.status_code >= 400:
        message = payload.get("error", payload) if isinstance(payload, dict) else payload
        raise RagflowError(f"{label} failed: {message}")
    if not isinstance(payload, dict):
        raise RagflowError(f"{label} response was not an object")
    return payload


def _post_typesafe_rerank(
    sender,
    base_url: str,
    api_key: str,
    question: str,
    documents: list[str],
    config: RerankConfig,
) -> dict:
    """Score each passage with a Jev noul, then return Metis-shaped results."""
    endpoint = _typesafe_endpoint(base_url)
    model = _TYPESAFE_SYSTEMONE_MODEL.get(config.model, config.model)
    scored: list[dict] = []
    usage = None
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    for start in range(0, len(documents), _TYPESAFE_RERANK_BATCH):
        chunk = documents[start : start + _TYPESAFE_RERANK_BATCH]
        state_docs = []
        questions = {}
        for offset, text in enumerate(chunk):
            index = start + offset
            state_docs.append({"index": index, "text": text})
            questions[f"d{index}"] = {
                "type": "noul",
                "instructions": {
                    "task": "Does this document help answer the query?",
                    "document_index": index,
                },
                "criteria": {
                    "true": "The document states a rule, amount, condition, or fact the query asks about, including a partial answer.",
                    "false": "The document is off topic, or it only shares wording with the query and gives no usable fact.",
                },
            }
        response = sender(
            endpoint,
            headers=headers,
            json={
                "model": model,
                "state": {"query": question, "documents": state_docs},
                "questions": questions,
            },
            timeout=httpx.Timeout(120.0),
        )
        payload = _read_model_payload(response, label="Rerank model")
        answers = payload.get("answers")
        if not isinstance(answers, dict):
            raise RagflowError("Rerank model response did not include answers")
        for offset, _text in enumerate(chunk):
            index = start + offset
            answer = answers.get(f"d{index}")
            score = answer.get("noul") if isinstance(answer, dict) else None
            try:
                relevance = float(score)
            except (TypeError, ValueError) as exc:
                raise RagflowError("Rerank result is missing relevanceScore") from exc
            scored.append({"index": index, "relevanceScore": relevance})
        usage = add_usage(usage, coerce_usage(payload))
    scored.sort(key=lambda item: float(item["relevanceScore"]), reverse=True)
    if config.top_n > 0:
        scored = scored[: config.top_n]
    synthetic: dict = {"results": scored}
    if usage is not None:
        synthetic["usage"] = usage
    return synthetic


def rerank_clauses(
    question: str,
    clauses: list[dict],
    config: RerankConfig | None,
    *,
    post=None,
) -> tuple[list[dict], bool]:
    """Order chunks with the configured reranker.

    Skip when ``rerank.enabled`` is false, or when RERANK_BASE_URL or RERANK_API_KEY is empty.
    """
    ranked, applied, _usage = rerank_clauses_detailed(question, clauses, config, post=post)
    return ranked, applied


def rerank_clauses_detailed(
    question: str,
    clauses: list[dict],
    config: RerankConfig | None,
    *,
    post=None,
) -> tuple[list[dict], bool, dict | None]:
    if config is None or not config.enabled or not clauses:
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
    if config.provider == "typesafe":
        payload = _post_typesafe_rerank(sender, base_url, api_key, question, documents, config)
    else:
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
        payload = _read_model_payload(response, label="Rerank model")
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
        if "mix_score" not in clause and "score" in clause:
            clause["mix_score"] = clause["score"]
        if relevance < config.score_floor:
            continue
        clause["score"] = relevance
        clause["rerank_score"] = relevance
        ranked.append(clause)
    usage = coerce_usage(payload) or counted_usage([question, *documents])
    return ranked, True, usage


def complete_answer(
    agent: AnswerAgentConfig,
    *,
    question: str,
    standard_ids: list[str],
    clauses: list[dict],
    history: list[dict] | None = None,
) -> str | None:
    """Call the OpenAI-compatible model named by the answer agent. Skip when it is not configured."""
    text, _usage, _followups = answer_model(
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
    coverage: str = "",
) -> tuple[str | None, dict | None, list[str]]:
    base_url = os.environ.get(agent.base_url_env, "").rstrip("/")
    api_key = os.environ.get(agent.api_key_env, "")
    model = os.environ.get(agent.model_env, "")
    if not base_url or not api_key or not model:
        return None, None, []
    user = agent.render_user(
        question=question,
        standard_ids=standard_ids,
        clauses=with_standard_titles(clauses),
        coverage=coverage,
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
    prose, followups = split_followups(text)
    return tidy_answer_prose(prose), coerce_usage(payload), followups


def coerce_usage(payload: object) -> dict | None:
    """Return reported token counts. An all-zero usage object is treated as unreported.

    Metis chat uses ``usage``. Its rerank sample omits usage. Jina puts the
    count in ``usage.total_tokens``. Some gateways use ``tokenUsage`` or
    ``meta.tokens`` instead. A reported zero is not kept, because Metis
    currently answers the rerank call with zeros.
    """
    if not isinstance(payload, dict):
        return None
    for raw in _usage_sources(payload):
        parsed = _parse_usage(raw)
        if parsed is not None and _usage_has_tokens(parsed):
            return parsed
    return None


def counted_usage(texts: list[str]) -> dict:
    """Count the texts sent to a model that did not report tokens.

    Metis rerank and RAGFlow retrieval omit the count. The number is the
    whitespace words in the request, marked ``estimated`` so the admin can
    show it apart from a vendor total.
    """
    total = sum(len(_WORD.findall(text or "")) for text in texts)
    return {"prompt_tokens": total, "completion_tokens": 0, "total_tokens": total, "estimated": True}


_WORD = re.compile(r"\S+")


def _usage_sources(payload: dict) -> list[dict]:
    found: list[dict] = []
    usage = payload.get("usage")
    if isinstance(usage, dict):
        found.append(usage)
        nested = usage.get("rawResponse")
        if isinstance(nested, dict) and isinstance(nested.get("usage"), dict):
            found.append(nested["usage"])
    raw_response = payload.get("rawResponse")
    if isinstance(raw_response, dict) and isinstance(raw_response.get("usage"), dict):
        found.append(raw_response["usage"])
    token_usage = payload.get("tokenUsage") or payload.get("token_usage")
    if isinstance(token_usage, dict):
        found.append(
            {
                "prompt_tokens": token_usage.get("input", token_usage.get("prompt_tokens")),
                "completion_tokens": token_usage.get("output", token_usage.get("completion_tokens")),
                "total_tokens": token_usage.get("total", token_usage.get("total_tokens")),
            }
        )
    meta = payload.get("meta")
    if isinstance(meta, dict):
        tokens = meta.get("tokens") or meta.get("billed_units")
        if isinstance(tokens, dict):
            found.append(
                {
                    "prompt_tokens": tokens.get("input_tokens", tokens.get("prompt_tokens")),
                    "completion_tokens": tokens.get("output_tokens", tokens.get("completion_tokens")),
                    "total_tokens": tokens.get("total_tokens"),
                }
            )
    return found


def _parse_usage(raw: dict) -> dict | None:
    prompt = _as_int(raw.get("prompt_tokens"))
    if prompt is None:
        prompt = _as_int(raw.get("input_tokens"))
    completion = _as_int(raw.get("completion_tokens"))
    if completion is None:
        completion = _as_int(raw.get("output_tokens"))
    cache = _as_int(raw.get("cache_tokens"))
    if cache is None:
        cache = _as_int(raw.get("cached_tokens"))
    if cache is None:
        cache = _as_int(raw.get("cache_read_input_tokens"))
    details = raw.get("prompt_tokens_details")
    if cache is None and isinstance(details, dict):
        cache = _as_int(details.get("cached_tokens"))
    total = _as_int(raw.get("total_tokens"))
    if prompt is None and completion is None and cache is None and total is None:
        return None
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    if total is None:
        total = (prompt or 0) + (completion or 0)
    usage = {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": total}
    if cache is not None:
        usage["cache_tokens"] = cache
    return usage


def _usage_has_tokens(usage: dict) -> bool:
    return any(
        (usage.get(key) or 0) > 0
        for key in ("prompt_tokens", "completion_tokens", "cache_tokens", "total_tokens")
    )


def _as_int(value: object) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# RAGFlow v1.0.0 rejects a page_size above its rerank_candidates_count, which defaults to 64.
_RAGFLOW_PAGE_SIZE_CAP = 64


def _rerank_endpoint(base_url: str) -> str:
    suffix = "api/v1/reranking"
    if base_url.endswith(suffix):
        return base_url
    return f"{base_url}/{suffix}"


def _retrieval_kwargs(
    config: RetrievalConfig,
    final_size: int,
    metadata_condition: dict,
    *,
    mix: bool,
) -> dict:
    # Ask RAGFlow for the vector score only. The keyword channel is our Elasticsearch index.
    if mix:
        page_size = config.candidate_pool(final_size)
        similarity_threshold = 0
        keywords_similarity_weight = 0
        keyword = False
    else:
        page_size = final_size
        similarity_threshold = config.similarity_threshold
        keywords_similarity_weight = config.keywords_similarity_weight
        keyword = config.keyword
    return {
        "page_size": min(page_size, _RAGFLOW_PAGE_SIZE_CAP),
        "metadata_condition": metadata_condition,
        "similarity_threshold": similarity_threshold,
        "keywords_similarity_weight": keywords_similarity_weight,
        "keyword": keyword,
        "use_kg": config.use_kg,
        "include_knowledge_compilation": config.include_knowledge_compilation,
    }


def _with_page_size(
    config: RetrievalConfig,
    page_size: int,
    *,
    unique_documents: int | None = None,
) -> RetrievalConfig:
    return RetrievalConfig(
        dataset_env=config.dataset_env,
        dataset_name=config.dataset_name,
        page_size=page_size,
        page_size_per_standard=config.page_size_per_standard,
        page_size_cap=config.page_size_cap,
        similarity_threshold=config.similarity_threshold,
        keywords_similarity_weight=config.keywords_similarity_weight,
        keyword_weight=config.keyword_weight,
        embedding_weight=config.embedding_weight,
        candidate_size=config.candidate_size,
        unique_documents=config.unique_documents if unique_documents is None else unique_documents,
        merged_documents=config.merged_documents,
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


def _document_names(documents: list[dict]) -> dict[str, str]:
    """RAGFlow's uploaded file name, keyed by document id."""
    found: dict[str, str] = {}
    for document in documents:
        document_id = str(document.get("id") or document.get("document_id") or "")
        name = document.get("name") or document.get("location") or ""
        if document_id and name:
            found[document_id] = str(name)
    return found


def _fill_document_names(chunks: list[dict], names: dict[str, str]) -> None:
    for chunk in chunks:
        if chunk.get("document_name"):
            continue
        chunk["document_name"] = names.get(str(chunk.get("document_id") or ""), "")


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


def _slim_chunk(
    chunk: dict,
    metadata: dict[str, str],
    *,
    names: dict[str, str] | None = None,
    vector: bool = False,
) -> dict:
    document_id = str(chunk.get("document_id") or chunk.get("doc_id") or "")
    standard_id = metadata.get(document_id, "") or str(chunk.get("standard_id") or "")
    document_name = ""
    if names:
        document_name = names.get(document_id, "")
    if not document_name:
        document_name = str(chunk.get("document_keyword") or chunk.get("document_name") or "")
    return {
        "content": chunk.get("content") or "",
        "document_id": document_id,
        "document_name": document_name,
        "chunk_id": str(chunk.get("chunk_id") or chunk.get("id") or ""),
        "score": _embedding_score(chunk) if vector else _score(chunk),
        "standard_id": standard_id,
        "standard_title": standard_title_index().get(standard_id, "") or str(chunk.get("standard_title") or ""),
    }


def _hit_key(chunk: dict) -> str:
    chunk_id = str(chunk.get("chunk_id") or "")
    if chunk_id:
        return chunk_id
    return f"{chunk.get('document_id')}:{chunk.get('content')}"


def _normalize_keyword(hits: dict[str, dict]) -> dict[str, dict]:
    """Scale raw BM25 scores so the strongest keyword hit in this pool is 1."""
    peak = 0.0
    for hit in hits.values():
        try:
            peak = max(peak, float(hit.get("score") or 0))
        except (TypeError, ValueError):
            continue
    scaled: dict[str, dict] = {}
    for key, hit in hits.items():
        item = dict(hit)
        try:
            raw = float(hit.get("score") or 0)
        except (TypeError, ValueError):
            raw = 0.0
        item["unit"] = (raw / peak) if peak > 0 else 0.0
        scaled[key] = item
    return scaled


def _embedding_score(chunk: dict) -> float:
    """RAGFlow's vector similarity, before its own keyword mix."""
    value = chunk.get("vector_similarity")
    if isinstance(value, (int, float)):
        return float(value)
    return _score(chunk)


def _score(chunk: dict) -> float:
    value = chunk.get("similarity", chunk.get("score", 0))
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
