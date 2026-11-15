"""LangGraph workflow for one standards question."""

from __future__ import annotations

from typing import Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from chatbots.audit_standards.retrieval import (
    RetrievalApi,
    answer_model,
    finish_scope,
    limit_final_chunks,
    rerank_clauses_detailed,
    retrieve_full,
    retrieve_scope,
    route_scope_chunks,
)
from shared.keyword_index import KeywordSearch
from shared.ragflow_config import AnswerAgentConfig, RerankConfig, RetrievalConfig


class TurnState(TypedDict, total=False):
    question: str
    history: list[dict]
    status: str
    scope_chunks: list[dict]
    scope_usage: dict | None
    scope_rerank_model: str | None
    scope_rerank_usage: dict | None
    standard_ids: list[str]
    unresolved_document_ids: list[str]
    retrieved_clauses: list[dict]
    clauses: list[dict]
    full_retrieval_calls: int
    full_usage: dict | None
    rerank_model: str | None
    rerank_usage: dict | None
    answer: str | None
    answer_agent: str | None
    answer_usage: dict | None


def build_graph(
    *,
    api: RetrievalApi,
    scope: RetrievalConfig,
    full: RetrievalConfig,
    agent: AnswerAgentConfig,
    rerank: RerankConfig | None,
    scope_name: str,
    full_name: str,
    on_stage: Callable[[str], None] | None = None,
    keywords: KeywordSearch | None = None,
):
    """Compile the scope, route, full-text, rerank, and answer nodes."""

    def emit(name: str) -> None:
        if on_stage is not None:
            on_stage(name)

    def retrieving_scope(state: TurnState) -> dict:
        emit("retrieving_scope")
        part = retrieve_scope(api, state["question"], scope, scope_name, keywords=keywords)
        return {
            "status": "retrieving_scope",
            "scope_chunks": part["scope_chunks"],
            "scope_usage": part["usage"],
        }

    def reranking_scope(state: TurnState) -> dict:
        emit("reranking_scope")
        part = finish_scope(state["question"], state.get("scope_chunks") or [], scope)
        return {
            "status": "reranking_scope",
            "scope_chunks": part["scope_chunks"],
            "scope_rerank_usage": part.get("rerank_usage"),
            "scope_rerank_model": part.get("rerank_model"),
            "unresolved_document_ids": part.get("unresolved_document_ids") or [],
        }

    def routing(state: TurnState) -> dict:
        emit("routing")
        routed, unresolved = route_scope_chunks(state.get("scope_chunks") or [], limit=scope.final_documents())
        for document_id in state.get("unresolved_document_ids") or []:
            if document_id not in unresolved:
                unresolved.append(document_id)
        return {
            "status": "routing",
            "standard_ids": [item["standard_id"] for item in routed],
            "unresolved_document_ids": unresolved,
        }

    def retrieving_full(state: TurnState) -> dict:
        emit("retrieving_full")
        standard_ids = state.get("standard_ids") or []
        if not standard_ids:
            return {
                "status": "retrieving_full",
                "retrieved_clauses": [],
                "clauses": [],
                "full_retrieval_calls": 0,
                "full_usage": None,
            }
        part = retrieve_full(api, state["question"], full, full_name, standard_ids, keywords=keywords)
        return {
            "status": "retrieving_full",
            "retrieved_clauses": part["clauses"],
            "clauses": part["clauses"],
            "full_retrieval_calls": 1,
            "full_usage": part["usage"],
        }

    def reranking(state: TurnState) -> dict:
        emit("reranking")
        source = state.get("retrieved_clauses") or []
        ranked, applied, usage = rerank_clauses_detailed(state["question"], source, rerank)
        ranked = limit_final_chunks(ranked, rerank)
        return {
            "status": "reranking",
            "clauses": ranked,
            "rerank_model": rerank.model if applied and rerank is not None else None,
            "rerank_usage": usage,
            "final_chunks": rerank.final_chunks if rerank is not None else 0,
            "score_floor": rerank.score_floor if rerank is not None else 0,
        }

    def answering(state: TurnState) -> dict:
        emit("answering")
        text, usage = answer_model(
            agent,
            question=state["question"],
            standard_ids=state.get("standard_ids") or [],
            clauses=state.get("clauses") or [],
            history=state.get("history") or [],
        )
        return {
            "status": "completed",
            "answer": text,
            "answer_agent": agent.name,
            "answer_usage": usage,
        }

    graph = StateGraph(TurnState)
    graph.add_node("retrieving_scope", retrieving_scope)
    graph.add_node("reranking_scope", reranking_scope)
    graph.add_node("routing", routing)
    graph.add_node("retrieving_full", retrieving_full)
    graph.add_node("reranking", reranking)
    graph.add_node("answering", answering)
    graph.add_edge(START, "retrieving_scope")
    graph.add_edge("retrieving_scope", "reranking_scope")
    graph.add_edge("reranking_scope", "routing")
    graph.add_edge("routing", "retrieving_full")
    graph.add_edge("retrieving_full", "reranking")
    graph.add_edge("reranking", "answering")
    graph.add_edge("answering", END)
    return graph.compile()
