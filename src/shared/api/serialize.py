"""Session payloads shared by the user and admin routes."""

from __future__ import annotations

from shared.sessions import session_followups, session_title, stage_view


def _model_tokens(models: dict, name: str) -> dict | None:
    bucket = models.get(name) or {}
    tokens = bucket.get("tokens")
    return tokens if isinstance(tokens, dict) else None


def session_summary(doc: dict, *, ttl_seconds: int | None = None) -> dict:
    usage = doc.get("usage") or {}
    models = usage.get("models") or {}
    return {
        "id": doc["id"],
        "user_id": doc["user_id"],
        "chatbot_id": doc["chatbot_id"],
        "title": session_title(doc),
        "state": doc.get("state"),
        "created_at": doc.get("created_at"),
        "updated_at": doc.get("updated_at"),
        "ttl_seconds": ttl_seconds,
        "usage": {
            "total_tokens": int(usage.get("total_tokens") or 0),
            "embedding": _model_tokens(models, "embedding"),
            "reranker": _model_tokens(models, "reranker"),
            "llm": _model_tokens(models, "llm"),
        },
    }


def session_detail(doc: dict, turns: list[dict], *, ttl_seconds: int | None = None) -> dict:
    payload = session_summary(doc, ttl_seconds=ttl_seconds)
    payload["history"] = doc.get("history") or []
    payload["followups"] = session_followups(doc, turns)
    payload["progress"] = doc.get("progress") or []
    payload["stages"] = stage_view(doc.get("state"), doc.get("progress") or [])
    payload["turns"] = [_with_stages(turn) for turn in turns]
    return payload


def _with_stages(turn: dict) -> dict:
    decorated = dict(turn)
    decorated["stages"] = stage_view(turn.get("state"), turn.get("progress") or [])
    return decorated
