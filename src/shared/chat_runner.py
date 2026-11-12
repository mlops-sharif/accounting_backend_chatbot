"""Run one chatbot graph and publish each stage as it starts."""

from __future__ import annotations

import importlib
import queue
import threading
from collections.abc import Iterator
from typing import Any

from shared.ragflow_client import RagflowClient, RagflowError
from shared.ragflow_config import load_answer_agent, load_rerank, load_retrieval
from shared.sessions import SessionStore, build_turn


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
    store.set_state(session_id, "started")
    yield {"state": "started", "session_id": session_id}

    if not ragflow_api_key:
        failed = build_turn(question=question, final={}, error="Set RAGFLOW_API_KEY to a RAGFlow API token.")
        store.save_turn(session_id, failed)
        yield {"state": "failed", "session_id": session_id, "turn_id": failed["id"], "error": failed["error"]}
        return

    events: queue.Queue[dict | None] = queue.Queue()

    def on_stage(name: str) -> None:
        store.set_state(session_id, name)
        events.put({"state": name, "session_id": session_id})

    def run() -> None:
        client: RagflowClient | None = None
        accumulated: dict[str, Any] = {}
        try:
            client = RagflowClient(ragflow_base_url, ragflow_api_key)
            scope = load_retrieval("retrieval_scope", config_dir=config_dir)
            full = load_retrieval("retrieval_full", config_dir=config_dir)
            agent = load_answer_agent(config_dir)
            rerank = load_rerank(config_dir=config_dir)
            graph_module = importlib.import_module(f"chatbots.{package}.graph")
            graph = graph_module.build_graph(
                api=client,
                scope=scope,
                full=full,
                agent=agent,
                rerank=rerank,
                scope_name=scope_name,
                full_name=full_name,
                on_stage=on_stage,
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
            store.save_turn(session_id, turn)
            answer = accumulated.get("answer")
            if isinstance(answer, str) and answer:
                store.append_message(session_id, "assistant", answer)
            else:
                store.set_state(session_id, "completed")
            events.put(
                {
                    "state": "completed",
                    "session_id": session_id,
                    "turn_id": turn["id"],
                    "answer": answer,
                    "usage": turn["usage"],
                }
            )
        except Exception as exc:  # noqa: BLE001 — the SSE stream reports the failure
            message = str(exc) if isinstance(exc, RagflowError) else f"The chat pipeline failed: {exc}"
            turn = build_turn(question=question, final=accumulated, error=message)
            try:
                store.save_turn(session_id, turn)
            except Exception:
                store.set_state(session_id, "failed")
            events.put(
                {
                    "state": "failed",
                    "session_id": session_id,
                    "turn_id": turn["id"],
                    "error": message,
                    "usage": turn["usage"],
                }
            )
        finally:
            if client is not None:
                client.close()
            events.put(None)

    threading.Thread(target=run, daemon=True).start()
    while True:
        item = events.get()
        if item is None:
            break
        yield item
