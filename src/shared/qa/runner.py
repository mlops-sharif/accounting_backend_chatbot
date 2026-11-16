"""Run every QA item for one document through the chatbot graph, then score with JEV."""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select

from shared.db import SessionLocal
from shared.keyword_index import keyword_index_from_env
from shared.models import QaItem, QaResult, QaRun
from shared.qa.jev import score_answer_match
from shared.ragflow_client import RagflowClient, RagflowError
from shared.ragflow_config import load_answer_agent, load_planner_agent, load_rerank, load_retrieval
from shared.registry import discover_chatbots
from shared.settings import get_settings


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def list_documents(session) -> list[dict]:
    rows = session.execute(
        select(QaItem.document_name, func.count(QaItem.id))
        .group_by(QaItem.document_name)
        .order_by(QaItem.document_name)
    ).all()
    return [{"document_name": name, "question_count": int(count)} for name, count in rows]


def serialize_run(run: QaRun, results: list[QaResult] | None = None) -> dict:
    payload = {
        "id": str(run.id),
        "document_name": run.document_name,
        "chatbot_id": run.chatbot_id,
        "status": run.status,
        "started_by": str(run.started_by) if run.started_by else None,
        "item_count": run.item_count,
        "completed_count": run.completed_count,
        "failed_count": run.failed_count,
        "avg_match_score": run.avg_match_score,
        "error": run.error,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }
    if results is not None:
        payload["results"] = [serialize_result(item) for item in results]
    return payload


def serialize_result(item: QaResult) -> dict:
    return {
        "id": str(item.id),
        "run_id": str(item.run_id),
        "qa_item_id": str(item.qa_item_id) if item.qa_item_id else None,
        "document_name": item.document_name,
        "question": item.question,
        "reference_answer": item.reference_answer,
        "difficulty": item.difficulty,
        "bot_answer": item.bot_answer,
        "status": item.status,
        "match_score": item.match_score,
        "match_confidence": item.match_confidence,
        "jev_model": item.jev_model,
        "standard_ids": item.standard_ids or [],
        "error": item.error,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "answered_at": item.answered_at.isoformat() if item.answered_at else None,
        "scored_at": item.scored_at.isoformat() if item.scored_at else None,
    }


def create_run(*, document_name: str, chatbot_id: str, started_by: uuid.UUID | None) -> uuid.UUID:
    with SessionLocal() as session:
        items = session.scalars(
            select(QaItem).where(QaItem.document_name == document_name).order_by(QaItem.difficulty, QaItem.created_at)
        ).all()
        if not items:
            raise ValueError(f"No QA items for document {document_name}")
        run = QaRun(
            document_name=document_name,
            chatbot_id=chatbot_id,
            status="pending",
            started_by=started_by,
            item_count=len(items),
            created_at=_utcnow(),
        )
        session.add(run)
        session.flush()
        run_id = run.id
        for item in items:
            session.add(
                QaResult(
                    run_id=run_id,
                    qa_item_id=item.id,
                    document_name=item.document_name,
                    question=item.question,
                    reference_answer=item.reference_answer,
                    difficulty=item.difficulty,
                    status="pending",
                    created_at=_utcnow(),
                )
            )
        session.commit()
        return run_id


def start_run_async(run_id: uuid.UUID) -> None:
    thread = threading.Thread(target=_execute_run, args=(run_id,), daemon=True)
    thread.start()


def _execute_run(run_id: uuid.UUID) -> None:
    settings = get_settings()
    with SessionLocal() as session:
        run = session.get(QaRun, run_id)
        if run is None:
            return
        run.status = "running"
        run.started_at = _utcnow()
        session.commit()
        document_name = run.document_name
        chatbot_id = run.chatbot_id

    bots = {bot.manifest.id: bot for bot in discover_chatbots()}
    bot = bots.get(chatbot_id)
    if bot is None:
        _fail_run(run_id, "Chatbot not found")
        return
    if not settings.ragflow_api_key:
        _fail_run(run_id, "Set RAGFLOW_API_KEY to run QA against the chatbot")
        return

    client: RagflowClient | None = None
    keywords = None
    try:
        from chatbots.audit_standards.graph import build_graph

        client = RagflowClient(settings.ragflow_base_url, settings.ragflow_api_key)
        keywords = keyword_index_from_env()
        config_dir = bot.manifest.config_dir
        scope = load_retrieval("retrieval_scope", config_dir=config_dir)
        full = load_retrieval("retrieval_full", config_dir=config_dir)
        agent = load_answer_agent(config_dir)
        planner = load_planner_agent(config_dir)
        rerank = load_rerank(config_dir=config_dir)
        graph = build_graph(
            api=client,
            scope=scope,
            full=full,
            agent=agent,
            planner=planner,
            rerank=rerank,
            scope_name=bot.manifest.dataset_scope,
            full_name=bot.manifest.dataset_full,
            keywords=keywords,
        )

        with SessionLocal() as session:
            results = session.scalars(
                select(QaResult).where(QaResult.run_id == run_id).order_by(QaResult.created_at)
            ).all()
            result_ids = [item.id for item in results]

        completed = failed = 0
        scores: list[float] = []
        for result_id in result_ids:
            with SessionLocal() as session:
                result = session.get(QaResult, result_id)
                if result is None:
                    continue
                result.status = "asking"
                session.commit()
                question = result.question
                reference = result.reference_answer

            try:
                state = graph.invoke({"question": question, "history": []})
                bot_answer = state.get("answer")
                standard_ids = state.get("standard_ids") or []
                answered_at = _utcnow()
                with SessionLocal() as session:
                    result = session.get(QaResult, result_id)
                    if result is None:
                        continue
                    result.bot_answer = bot_answer if isinstance(bot_answer, str) else None
                    result.standard_ids = list(standard_ids)
                    result.answered_at = answered_at
                    result.status = "scoring"
                    session.commit()

                scored = score_answer_match(
                    question=question,
                    reference_answer=reference,
                    bot_answer=str(bot_answer or ""),
                )
                with SessionLocal() as session:
                    result = session.get(QaResult, result_id)
                    if result is None:
                        continue
                    result.match_score = scored["match_score"]
                    result.match_confidence = scored["match_confidence"]
                    result.jev_model = scored["jev_model"]
                    result.jev_raw = scored["jev_raw"]
                    result.scored_at = _utcnow()
                    result.status = "completed"
                    session.commit()
                completed += 1
                scores.append(float(scored["match_score"]))
            except Exception as exc:  # noqa: BLE001 — persist per-question failure and continue
                message = str(exc) if isinstance(exc, RagflowError) else f"QA item failed: {exc}"
                with SessionLocal() as session:
                    result = session.get(QaResult, result_id)
                    if result is None:
                        continue
                    result.status = "failed"
                    result.error = message
                    session.commit()
                failed += 1

            with SessionLocal() as session:
                run = session.get(QaRun, run_id)
                if run is None:
                    return
                run.completed_count = completed
                run.failed_count = failed
                session.commit()

        with SessionLocal() as session:
            run = session.get(QaRun, run_id)
            if run is None:
                return
            run.completed_count = completed
            run.failed_count = failed
            run.avg_match_score = (sum(scores) / len(scores)) if scores else None
            run.status = "completed" if failed == 0 else "completed_with_errors"
            run.finished_at = _utcnow()
            session.commit()
    except Exception as exc:  # noqa: BLE001
        _fail_run(run_id, str(exc))
    finally:
        if client is not None:
            client.close()
        if keywords is not None:
            keywords.close()


def _fail_run(run_id: uuid.UUID, message: str) -> None:
    with SessionLocal() as session:
        run = session.get(QaRun, run_id)
        if run is None:
            return
        run.status = "failed"
        run.error = message
        run.finished_at = _utcnow()
        session.commit()
