"""Admin view of every chat session, its stage trace, and token totals."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from shared.api.deps import get_store, require_admin
from shared.api.serialize import session_detail, session_summary
from shared.models import User
from shared.sessions import SessionNotFound, SessionStore, session_has_question

router = APIRouter()


@router.get("/sessions")
def list_sessions(
    _: User = Depends(require_admin),
    store: SessionStore = Depends(get_store),
) -> list[dict]:
    return [
        session_summary(doc, ttl_seconds=store.remaining_ttl(doc["id"]))
        for doc in store.list_all()
        if session_has_question(doc)
    ]


@router.get("/sessions/{session_id}")
def get_session(
    session_id: str,
    _: User = Depends(require_admin),
    store: SessionStore = Depends(get_store),
) -> dict:
    try:
        doc = store.require(session_id)
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail="Session not found") from exc
    return session_detail(doc, store.turns(session_id), ttl_seconds=store.remaining_ttl(session_id))


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session(
    session_id: str,
    _: User = Depends(require_admin),
    store: SessionStore = Depends(get_store),
) -> Response:
    try:
        store.delete(session_id)
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail="Session not found") from exc
    return Response(status_code=204)
