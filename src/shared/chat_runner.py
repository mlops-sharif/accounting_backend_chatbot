"""Run one chatbot graph and publish each stage as it starts."""

from __future__ import annotations

import importlib
import queue
import threading
from collections.abc import Iterator
from typing import Any

from shared.keyword_index import keyword_index_from_env
from shared.ragflow_client import RagflowClient, RagflowError
from shared.ragflow_config import load_answer_agent, load_planner_agent, load_rerank, load_retrieval
from shared.sessions import SessionStore, build_turn, stage_view


def _stage_event(doc: dict, **extra: object) -> dict:
    """One SSE payload. ``stages`` is the pipeline order, so the UI does not keep its own copy."""
    progress = doc.get("progress") or []
    at = progress[-1].get("at") if progress else None
    event = {
        "state": doc.get("state"),
        "session_id": doc["id"],
        "at": at,
        "stages": stage_view(doc.get("state"), progress),
    }
    event.update(extra)
    return event


def prior_history(history: list[dict], limit: int) -> list[dict]:
    """Messages already stored, excluding the question that is about to be answered."""
    prior = list(history)
    if prior and prior[-1].get("role") == "user":
        prior = prior[:-1]
    if limit <= 0:
        return []
    return prior[-limit:]


def stream_question(
    *,
    store: SessionStore,
    session_id: str,
    package: str,
    scope_name: str,
    full_name: str,
    config_dir,
    question: str,
    history_limit: int,
    ragflow_base_url: str,
    ragflow_api_key: str,
) -> Iterator[dict]:
    """Yield stage events. The graph runs on a worker so each stage is visible while it runs."""
    session = store.append_message(session_id, "user", question)
    started = store.set_state(session_id, "started")
    yield _stage_event(started)

    if not ragflow_api_key:
        marked = store.set_state(session_id, "failed")
        failed = build_turn(question=question, final={}, error="Set RAGFLOW_API_KEY to a RAGFlow API token.")
        store.save_turn(session_id, failed)
        yield _stage_event(marked, turn_id=failed["id"], error=failed["error"], followups=[])
        return

    events: queue.Queue[dict | None] = queue.Queue()

    def on_stage(name: str) -> None:
        events.put(_stage_event(store.set_state(session_id, name)))

    def run() -> None:
        client: RagflowClient | None = None
        keywords = None
        accumulated: dict[str, Any] = {}
        try:
            client = RagflowClient(ragflow_base_url, ragflow_api_key)
            keywords = keyword_index_from_env()
            scope = load_retrieval("retrieval_scope", config_dir=config_dir)
            full = load_retrieval("retrieval_full", config_dir=config_dir)
            agent = load_answer_agent(config_dir)
            planner = load_planner_agent(config_dir)
            rerank = load_rerank(config_dir=config_dir)
            graph_module = importlib.import_module(f"chatbots.{package}.graph")
            graph = graph_module.build_graph(
                api=client,
                scope=scope,
                full=full,
                agent=agent,
                planner=planner,
                rerank=rerank,
                scope_name=scope_name,
                full_name=full_name,
                on_stage=on_stage,
                keywords=keywords,
            )
            initial = {
                "question": question,
                "history": prior_history(session["history"], history_limit),
                "status": "started",
            }
            for update in graph.stream(initial, stream_mode="updates"):
                for data in update.values():
                    if isinstance(data, dict):
                        accumulated.update(data)
            turn = build_turn(question=question, final=accumulated)
            marked = store.set_state(session_id, "completed")
            store.save_turn(session_id, turn)
            answer = accumulated.get("answer")
            if isinstance(answer, str) and answer:
                store.append_message(session_id, "assistant", answer)
            followups = list((turn.get("answer") or {}).get("followups") or [])
            events.put(
                _stage_event(
                    marked,
                    turn_id=turn["id"],
                    answer=answer,
                    followups=followups,
                    usage=turn["usage"],
                )
            )
        except Exception as exc:  # noqa: BLE001 — the SSE stream reports the failure
            message = str(exc) if isinstance(exc, RagflowError) else f"The chat pipeline failed: {exc}"
            turn = build_turn(question=question, final=accumulated, error=message)
            try:
                marked = store.set_state(session_id, "failed")
                store.save_turn(session_id, turn)
            except Exception:
                marked = store.set_state(session_id, "failed")
            events.put(
                _stage_event(marked, turn_id=turn["id"], error=message, followups=[], usage=turn["usage"])
            )
        finally:
            if client is not None:
                client.close()
            if keywords is not None:
                keywords.close()
            events.put(None)

    threading.Thread(target=run, daemon=True).start()
    while True:
        item = events.get()
        if item is None:
            break
        yield item
