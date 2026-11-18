"""Admin QA bank: list documents, start document runs, inspect scored results."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from shared.api.deps import get_db, require_admin
from shared.models import QaItem, QaResult, QaRun, User
from shared.qa.analytics import analytics_summary, list_documents
from shared.qa.import_bank import delete_qa_document, import_qa_bank, parse_qa_payload
from shared.qa.runner import create_run, serialize_run, start_run_async
from shared.registry import discover_chatbots

router = APIRouter()

TestedFilter = Literal["all", "tested", "untested"]


class StartQaRunIn(BaseModel):
    document_name: str = Field(min_length=1)
    chatbot_id: str | None = None
    qa_item_id: uuid.UUID | None = None


@router.post("/qa/import")
async def import_qa_json(
    file: UploadFile = File(...),
    merge: bool = Form(False),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    """Upload a qa.json bank into PostgreSQL. Migrations already ran on API startup."""
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=422, detail="Empty file")
    try:
        payload = parse_qa_payload(raw)
        summary = import_qa_bank(db, payload=payload, replace_documents=not merge)
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Import failed: {exc}") from exc
    return {"filename": file.filename, "merge": merge, **summary}


@router.get("/qa/analytics")
def qa_analytics(_: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    """Totals and per-document match-score analytics for the Admin QA screen."""
    return analytics_summary(db)


@router.get("/qa/documents")
def qa_documents(
    tested: TestedFilter = Query(
        "all",
        description="all = every bank document; tested = run_count >= 1; untested = never run",
    ),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[dict]:
    return list_documents(db, tested=tested)


@router.get("/qa/documents/{document_name}/items")
def qa_document_items(
    document_name: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    items = db.scalars(
        select(QaItem).where(QaItem.document_name == document_name).order_by(QaItem.difficulty, QaItem.created_at)
    ).all()
    if not items:
        raise HTTPException(status_code=404, detail="Document not found in QA bank")
    return {
        "document_name": document_name,
        "count": len(items),
        "items": [
            {
                "id": str(item.id),
                "question": item.question,
                "reference_answer": item.reference_answer,
                "difficulty": item.difficulty,
            }
            for item in items
        ],
    }


@router.delete("/qa/documents/{document_name}")
def qa_delete_document(
    document_name: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    """Remove one document from the bank, including its runs and scored results."""
    try:
        return delete_qa_document(db, document_name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/qa/runs")
def qa_runs(
    document_name: str | None = None,
    limit: int = 50,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[dict]:
    query = select(QaRun).order_by(QaRun.created_at.desc()).limit(max(1, min(limit, 200)))
    if document_name:
        query = query.where(QaRun.document_name == document_name)
    return [serialize_run(run) for run in db.scalars(query).all()]


@router.post("/qa/runs", status_code=201)
def start_qa_run(
    body: StartQaRunIn,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    document_name = body.document_name.strip()
    bots = discover_chatbots()
    if not bots:
        raise HTTPException(status_code=500, detail="No chatbot registered")
    chatbot_id = (body.chatbot_id or bots[0].manifest.id).strip()
    if not any(bot.manifest.id == chatbot_id for bot in bots):
        raise HTTPException(status_code=404, detail="Chatbot not found")
    count = db.scalar(select(QaItem.id).where(QaItem.document_name == document_name).limit(1))
    if count is None:
        raise HTTPException(status_code=404, detail="Document not found in QA bank")
    try:
        run_id = create_run(
            db,
            document_name=document_name,
            chatbot_id=chatbot_id,
            started_by=admin.id,
            qa_item_id=body.qa_item_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    start_run_async(run_id)
    fresh = db.get(QaRun, run_id)
    if fresh is None:
        raise HTTPException(status_code=500, detail="QA run was created but could not be loaded")
    return serialize_run(fresh)


@router.get("/qa/runs/{run_id}")
def get_qa_run(
    run_id: uuid.UUID,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    run = db.get(QaRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="QA run not found")
    results = db.scalars(select(QaResult).where(QaResult.run_id == run_id).order_by(QaResult.created_at)).all()
    return serialize_run(run, results)
