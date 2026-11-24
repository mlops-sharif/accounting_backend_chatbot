"""Plan → gather → check → answer workflow for one standards question."""

from __future__ import annotations

from typing import Callable, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from chatbots.audit_standards.agent.evidence import (
    dedupe_clauses,
    effective_final_chunks,
    limit_merged_scope,
    mark_need_status,
    merge_standard_ids,
    open_needs,
    tag_clauses,
)
from chatbots.audit_standards.agent.plan import (
    fallback_plan,
    plan_to_dict,
    refine_open_needs,
    run_planner,
)
from chatbots.audit_standards.agent.tools import route_standards, search_clauses
from chatbots.audit_standards.retrieval import (
    RetrievalApi,
    answer_model,
    limit_final_chunks,
    rerank_clauses_detailed,
)
from shared.keyword_index import KeywordSearch
from shared.ragflow_config import AnswerAgentConfig, PlannerAgentConfig, RerankConfig, RetrievalConfig
from shared.sessions import add_usage


class TurnState(TypedDict, total=False):
    question: str
    history: list[dict]
    status: str
    round: int
    max_rounds: int
    intent: str
    needs: list[dict]
    plan_usage: dict | None
    refine_usage: dict | None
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
    final_chunks: int
    score_floor: float
    gather_rounds: list[dict]
    check_round: int
    satisfied_need_ids: list[str]
    open_need_ids: list[str]
    check_tokens: dict | None
    coverage: str
    answer: str | None
    followups: list[str]
    answer_agent: str | None
    answer_usage: dict | None


def build_graph(
    *,
    api: RetrievalApi,
    scope: RetrievalConfig,
    full: RetrievalConfig,
    agent: AnswerAgentConfig,
    planner: PlannerAgentConfig,
    rerank: RerankConfig | None,
    scope_name: str,
    full_name: str,
    on_stage: Callable[[str], None] | None = None,
    keywords: KeywordSearch | None = None,
    max_rounds: int | None = None,
):
    """Compile analyze, gather (A then B), check, refine, and answer nodes."""

    rounds_limit = max_rounds if max_rounds is not None else planner.max_rounds

    def emit(name: str) -> None:
        if on_stage is not None:
            on_stage(name)

    def analyzing(state: TurnState) -> dict:
        emit("analyzing")
        plan, usage = run_planner(planner, question=state["question"])
        return {
            "status": "analyzing",
            "intent": plan.intent,
            "needs": plan_to_dict(plan)["needs"],
            "plan_usage": usage,
            "round": 0,
            "max_rounds": rounds_limit,
            "gather_rounds": [],
            "standard_ids": [],
            "unresolved_document_ids": [],
            "scope_chunks": [],
            "retrieved_clauses": [],
            "clauses": [],
            "full_retrieval_calls": 0,
            "scope_usage": None,
            "full_usage": None,
            "scope_rerank_usage": None,
            "rerank_usage": None,
        }

    def gather_round(state: TurnState) -> dict:
        current_round = int(state.get("round") or 0) + 1
        needs = list(state.get("needs") or [])
        targets = open_needs(needs) or needs
        tool_calls: list[dict] = []

        emit("retrieving_scope")
        scope_chunks: list[dict] = list(state.get("scope_chunks") or [])
        standard_ids = list(state.get("standard_ids") or [])
        unresolved = list(state.get("unresolved_document_ids") or [])
        scope_usage = state.get("scope_usage")
        scope_rerank_usage = state.get("scope_rerank_usage")
        scope_rerank_model = state.get("scope_rerank_model")

        for need in targets:
            need_id = str(need.get("id") or "")
            query = str(need.get("query") or state["question"])
            routed = route_standards(api, query, scope, scope_name, keywords=keywords)
            scope_usage = add_usage(scope_usage, routed.get("usage"))
            scope_rerank_usage = add_usage(scope_rerank_usage, routed.get("rerank_usage"))
            if routed.get("rerank_model"):
                scope_rerank_model = routed["rerank_model"]
            scope_chunks = _merge_scope_chunks(scope_chunks, routed.get("scope_chunks") or [])
            standard_ids = merge_standard_ids(standard_ids, routed.get("standard_ids") or [])
            for document_id in routed.get("unresolved_document_ids") or []:
                if document_id not in unresolved:
                    unresolved.append(document_id)
            tool_calls.append(
                {
                    "tool": "route_standards",
                    "query": query,
                    "need_id": need_id,
                    "standard_ids": list(routed.get("standard_ids") or []),
                    "hit_count": len(routed.get("scope_chunks") or []),
                }
            )

        scope_chunks, standard_ids = limit_merged_scope(
            scope_chunks, limit=scope.merged_document_limit()
        )

        emit("reranking_scope")
        emit("routing")

        emit("retrieving_full")
        retrieved: list[dict] = list(state.get("retrieved_clauses") or [])
        full_usage = state.get("full_usage")
        full_calls = int(state.get("full_retrieval_calls") or 0)
        dataset_b_calls = 0

        if standard_ids:
            for need in targets:
                need_id = str(need.get("id") or "")
                query = str(need.get("query") or state["question"])
                found = search_clauses(
                    api, query, full, full_name, standard_ids, keywords=keywords
                )
                if found.get("skipped"):
                    tool_calls.append(
                        {
                            "tool": "search_clauses",
                            "query": query,
                            "need_id": need_id,
                            "standard_ids": [],
                            "hit_count": 0,
                            "skipped": True,
                        }
                    )
                    continue
                full_calls += 1
                dataset_b_calls += 1
                full_usage = add_usage(full_usage, found.get("usage"))
                tagged = tag_clauses(found.get("clauses") or [], need_id)
                retrieved.extend(tagged)
                tool_calls.append(
                    {
                        "tool": "search_clauses",
                        "query": query,
                        "need_id": need_id,
                        "standard_ids": list(standard_ids),
                        "hit_count": len(tagged),
                    }
                )
        else:
            for need in targets:
                tool_calls.append(
                    {
                        "tool": "search_clauses",
                        "query": str(need.get("query") or state["question"]),
                        "need_id": str(need.get("id") or ""),
                        "standard_ids": [],
                        "hit_count": 0,
                        "skipped": True,
                    }
                )

        emit("reranking")
        merged = dedupe_clauses(retrieved)
        ranked, applied, rerank_usage = rerank_clauses_detailed(state["question"], merged, rerank)
        cap = effective_final_chunks(rerank, len(needs))
        if cap > 0:
            ranked = ranked[:cap]
        else:
            ranked = limit_final_chunks(ranked, rerank)

        return {
            "status": "reranking",
            "round": current_round,
            "scope_chunks": scope_chunks,
            "scope_usage": scope_usage,
            "scope_rerank_usage": scope_rerank_usage,
            "scope_rerank_model": scope_rerank_model,
            "standard_ids": standard_ids,
            "unresolved_document_ids": unresolved,
            "retrieved_clauses": merged,
            "clauses": ranked,
            "full_retrieval_calls": full_calls,
            "full_usage": full_usage,
            "rerank_model": rerank.model if applied and rerank is not None else None,
            "rerank_usage": rerank_usage,
            "final_chunks": cap if cap > 0 else (rerank.final_chunks if rerank is not None else 0),
            "score_floor": rerank.score_floor if rerank is not None else 0,
            "gather_rounds": list(state.get("gather_rounds") or [])
            + [
                {
                    "round": current_round,
                    "tool_calls": tool_calls,
                    "dataset_b_calls": dataset_b_calls,
                    "standard_ids": list(standard_ids),
                    "clause_count": len(ranked),
                }
            ],
        }

    def checking(state: TurnState) -> dict:
        emit("checking")
        needs = mark_need_status(list(state.get("needs") or []), list(state.get("clauses") or []))
        satisfied = [str(item["id"]) for item in needs if item.get("status") == "satisfied"]
        opened = [str(item["id"]) for item in needs if item.get("status") != "satisfied"]
        coverage_lines = []
        for item in needs:
            status = item.get("status") or "open"
            coverage_lines.append(
                f"- {item.get('id')}: {status}; kind={item.get('kind')}; query={item.get('query')}"
            )
        return {
            "status": "checking",
            "needs": needs,
            "check_round": int(state.get("round") or 0),
            "satisfied_need_ids": satisfied,
            "open_need_ids": opened,
            "check_tokens": None,
            "coverage": "\n".join(coverage_lines) or "-",
        }

    def route_after_check(state: TurnState) -> Literal["refine_queries", "answering"]:
        opened = state.get("open_need_ids") or []
        current_round = int(state.get("round") or 0)
        limit = int(state.get("max_rounds") or rounds_limit)
        if opened and current_round < limit:
            return "refine_queries"
        return "answering"

    def refine_queries(state: TurnState) -> dict:
        emit("analyzing")
        needs, usage = refine_open_needs(
            planner,
            question=state["question"],
            needs=list(state.get("needs") or []),
            evidence_clauses=list(state.get("clauses") or []),
        )
        prior = state.get("refine_usage")
        return {
            "status": "analyzing",
            "needs": needs,
            "refine_usage": add_usage(prior, usage) if usage or prior else usage,
        }

    def answering(state: TurnState) -> dict:
        emit("answering")
        text, usage, followups = answer_model(
            agent,
            question=state["question"],
            standard_ids=state.get("standard_ids") or [],
            clauses=state.get("clauses") or [],
            history=state.get("history") or [],
            coverage=state.get("coverage") or "",
        )
        return {
            "status": "completed",
            "answer": text,
            "followups": followups,
            "answer_agent": agent.name,
            "answer_usage": usage,
        }

    graph = StateGraph(TurnState)
    graph.add_node("analyzing", analyzing)
    graph.add_node("gather_round", gather_round)
    graph.add_node("checking", checking)
    graph.add_node("refine_queries", refine_queries)
    graph.add_node("answering", answering)
    graph.add_edge(START, "analyzing")
    graph.add_edge("analyzing", "gather_round")
    graph.add_edge("gather_round", "checking")
    graph.add_conditional_edges(
        "checking",
        route_after_check,
        {"refine_queries": "refine_queries", "answering": "answering"},
    )
    graph.add_edge("refine_queries", "gather_round")
    graph.add_edge("answering", END)
    return graph.compile()


def _merge_scope_chunks(existing: list[dict], incoming: list[dict]) -> list[dict]:
    by_id: dict[str, dict] = {}
    order: list[str] = []
    for chunk in existing + incoming:
        key = str(chunk.get("standard_id") or chunk.get("document_id") or chunk.get("chunk_id") or "")
        if not key:
            key = f"content:{hash(str(chunk.get('content') or ''))}"
        if key not in by_id:
            by_id[key] = dict(chunk)
            order.append(key)
    return [by_id[key] for key in order]
