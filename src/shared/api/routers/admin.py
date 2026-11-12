"""Admin view of every chat session, its stage trace, and token totals."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from shared.api.deps import get_store, require_admin
from shared.api.serialize import session_detail, session_summary
from shared.models import User
from shared.sessions import SessionNotFound, SessionStore

router = APIRouter()


@router.get("/sessions")
def list_sessions(
    _: User = Depends(require_admin),
    store: SessionStore = Depends(get_store),
) -> list[dict]:
    return [session_summary(doc) for doc in store.list_all()]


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
    return session_detail(doc, store.turns(session_id))
