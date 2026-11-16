"""Dataset A / B retrieval tools used by the gather round."""

from __future__ import annotations

from chatbots.audit_standards.retrieval import (
    RetrievalApi,
    finish_scope,
    retrieve_full,
    retrieve_scope,
    route_scope_chunks,
)
from shared.keyword_index import KeywordSearch
from shared.ragflow_config import RetrievalConfig


def route_standards(
    api: RetrievalApi,
    query: str,
    scope: RetrievalConfig,
    scope_name: str,
    *,
    keywords: KeywordSearch | None = None,
) -> dict:
    """Search dataset A and return routed ``standard_id``s for one need query."""
    part = retrieve_scope(api, query, scope, scope_name, keywords=keywords)
    finished = finish_scope(query, part["scope_chunks"], scope)
    routed, unresolved = route_scope_chunks(finished["scope_chunks"], limit=scope.final_documents())
    for document_id in finished.get("unresolved_document_ids") or []:
        if document_id not in unresolved:
            unresolved.append(document_id)
    return {
        "scope_chunks": finished["scope_chunks"],
        "standard_ids": [item["standard_id"] for item in routed],
        "unresolved_document_ids": unresolved,
        "usage": part.get("usage"),
        "rerank_usage": finished.get("rerank_usage"),
        "rerank_model": finished.get("rerank_model"),
    }


def search_clauses(
    api: RetrievalApi,
    query: str,
    full: RetrievalConfig,
    full_name: str,
    standard_ids: list[str],
    *,
    keywords: KeywordSearch | None = None,
) -> dict:
    """Search dataset B inside the standards selected by dataset A.

    ``standard_ids`` is required. An empty list skips retrieval.
    """
    if not standard_ids:
        return {"clauses": [], "usage": None, "skipped": True}
    part = retrieve_full(api, query, full, full_name, standard_ids, keywords=keywords)
    return {"clauses": part["clauses"], "usage": part.get("usage"), "skipped": False}
