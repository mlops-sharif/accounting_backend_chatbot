"""Session payloads shared by the user and admin routes."""

from __future__ import annotations


def session_summary(doc: dict) -> dict:
    usage = doc.get("usage") or {}
    return {
        "id": doc["id"],
        "user_id": doc["user_id"],
        "chatbot_id": doc["chatbot_id"],
        "state": doc.get("state"),
        "created_at": doc.get("created_at"),
        "updated_at": doc.get("updated_at"),
        "usage": {"total_tokens": int(usage.get("total_tokens") or 0)},
    }


def session_detail(doc: dict, turns: list[dict]) -> dict:
    payload = session_summary(doc)
    payload["history"] = doc.get("history") or []
    payload["turns"] = turns
    return payload
