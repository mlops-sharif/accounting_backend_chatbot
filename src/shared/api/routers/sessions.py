"""Per-user chat sessions and the live stage stream."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response, StreamingResponse

from shared.api.deps import get_current_user, get_store
from shared.api.schemas import MessageIn
from shared.api.serialize import session_detail, session_summary
from shared.chat_runner import stream_question
from shared.models import User
from shared.registry import get_chatbot
from shared.sessions import SessionNotFound, SessionStore, session_has_question
from shared.settings import get_settings

router = APIRouter()


def _owned_session(store: SessionStore, session_id: str, user: User) -> dict:
    try:
        doc = store.require(session_id)
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail="Session not found") from exc
    if doc["user_id"] != str(user.id):
        raise HTTPException(status_code=404, detail="Session not found")
    return doc


@router.post("/chatbots/{chatbot_id}/sessions", status_code=201)
def create_session(
    chatbot_id: str,
    user: User = Depends(get_current_user),
    store: SessionStore = Depends(get_store),
) -> dict:
    if get_chatbot(chatbot_id) is None:
        raise HTTPException(status_code=404, detail="Chatbot not found")
    doc = store.create(user_id=str(user.id), chatbot_id=chatbot_id)
    return session_summary(doc, ttl_seconds=store.remaining_ttl(doc["id"]))


@router.get("/chatbots/{chatbot_id}/sessions")
def list_sessions(
    chatbot_id: str,
    user: User = Depends(get_current_user),
    store: SessionStore = Depends(get_store),
) -> list[dict]:
    if get_chatbot(chatbot_id) is None:
        raise HTTPException(status_code=404, detail="Chatbot not found")
    docs = store.list_for_user(str(user.id), chatbot_id=chatbot_id)
    return [
        session_summary(doc, ttl_seconds=store.remaining_ttl(doc["id"]))
        for doc in docs
        if session_has_question(doc)
    ]


@router.get("/sessions/{session_id}")
def get_session(
    session_id: str,
    user: User = Depends(get_current_user),
    store: SessionStore = Depends(get_store),
) -> dict:
    doc = _owned_session(store, session_id, user)
    return session_detail(doc, store.turns(session_id), ttl_seconds=store.remaining_ttl(session_id))


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session(
    session_id: str,
    user: User = Depends(get_current_user),
    store: SessionStore = Depends(get_store),
) -> Response:
    _owned_session(store, session_id, user)
    store.delete(session_id)
    return Response(status_code=204)


@router.post("/sessions/{session_id}/messages")
def post_message(
    session_id: str,
    body: MessageIn,
    user: User = Depends(get_current_user),
    store: SessionStore = Depends(get_store),
) -> StreamingResponse:
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=422, detail="Question is empty")
    doc = _owned_session(store, session_id, user)
    chatbot = get_chatbot(doc["chatbot_id"])
    if chatbot is None:
        raise HTTPException(status_code=404, detail="Chatbot not found")
    settings = get_settings()
    manifest = chatbot.manifest

    def events():
        for event in stream_question(
            store=store,
            session_id=session_id,
            package=chatbot.package,
            scope_name=manifest.dataset_scope,
            full_name=manifest.dataset_full,
            config_dir=manifest.config_dir,
            question=question,
            history_limit=settings.chat_history_turns,
            ragflow_base_url=settings.ragflow_base_url,
            ragflow_api_key=settings.ragflow_api_key,
        ):
            yield f"event: stage\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
