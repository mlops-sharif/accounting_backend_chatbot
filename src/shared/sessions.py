"""Redis chat sessions, message history, stage traces, and token totals.

Each session key expires. A new message refreshes that TTL. Index sets are
not expired; members whose session key is gone are removed when the index is read.
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any

ADMIN_INDEX = "admin:sessions"


class SessionNotFound(KeyError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def stage_usage(tokens: dict | None, count: int) -> dict:
    return {"tokens": tokens, "count": count}


def turn_total_tokens(turn: dict) -> int:
    usage = turn.get("usage") or {}
    total = usage.get("total_tokens")
    if total is None:
        return 0
    return int(total)


def build_turn(*, question: str, final: dict, error: str | None = None) -> dict:
    """Shape one question's trace from the LangGraph result."""
    scope_chunks = final.get("scope_chunks") or []
    retrieved = final.get("retrieved_clauses")
    if retrieved is None:
        retrieved = []
    ranked = final.get("clauses") or []
    rerank_model = final.get("rerank_model")
    answer_text = final.get("answer")
    dataset_a = {
        **stage_usage(final.get("scope_usage"), len(scope_chunks)),
        "chunks": scope_chunks,
        "standard_ids": final.get("standard_ids") or [],
        "unresolved_document_ids": final.get("unresolved_document_ids") or [],
    }
    dataset_b = {
        **stage_usage(final.get("full_usage"), len(retrieved)),
        "clauses": retrieved,
        "retrieval_calls": final.get("full_retrieval_calls") or 0,
    }
    rerank = {
        **stage_usage(final.get("rerank_usage"), len(ranked) if rerank_model else 0),
        "model": rerank_model,
        "clauses": ranked if rerank_model else [],
    }
    answer = {
        **stage_usage(final.get("answer_usage"), 1 if answer_text else 0),
        "text": answer_text,
        "agent": final.get("answer_agent"),
    }
    stages = {
        "dataset_a": dataset_a,
        "dataset_b": dataset_b,
        "rerank": rerank,
        "answer": answer,
    }
    total = 0
    stage_tokens: dict[str, dict | None] = {}
    for name, stage in stages.items():
        tokens = stage.get("tokens")
        stage_tokens[name] = tokens
        if isinstance(tokens, dict) and tokens.get("total_tokens") is not None:
            total += int(tokens["total_tokens"])
    state = "failed" if error else "completed"
    return {
        "id": str(uuid.uuid4()),
        "question": question,
        "state": state,
        "dataset_a": dataset_a,
        "dataset_b": dataset_b,
        "rerank": rerank,
        "answer": answer,
        "usage": {"total_tokens": total, "stages": stage_tokens},
        "error": error,
    }


class SessionStore:
    def __init__(self, client: Any, ttl_seconds: int) -> None:
        self.redis = client
        self.ttl = ttl_seconds

    def create(self, *, user_id: str, chatbot_id: str) -> dict:
        session_id = str(uuid.uuid4())
        now = _now()
        doc = {
            "id": session_id,
            "user_id": user_id,
            "chatbot_id": chatbot_id,
            "created_at": now,
            "updated_at": now,
            "state": "idle",
            "history": [],
            "turn_ids": [],
            "usage": {"total_tokens": 0},
        }
        self._write(doc)
        return doc

    def get(self, session_id: str) -> dict | None:
        raw = self.redis.get(self._session_key(session_id))
        if not raw:
            return None
        return json.loads(raw)

    def require(self, session_id: str) -> dict:
        doc = self.get(session_id)
        if doc is None:
            raise SessionNotFound(session_id)
        return doc

    def set_state(self, session_id: str, state: str) -> dict:
        doc = self.require(session_id)
        doc["state"] = state
        doc["updated_at"] = _now()
        self._write(doc)
        return doc

    def append_message(self, session_id: str, role: str, content: str) -> dict:
        doc = self.require(session_id)
        doc["history"].append({"role": role, "content": content})
        doc["updated_at"] = _now()
        self._write(doc)
        return doc

    def save_turn(self, session_id: str, turn: dict) -> dict:
        doc = self.require(session_id)
        turn_id = turn["id"]
        self.redis.set(self._turn_key(session_id, turn_id), json.dumps(turn, ensure_ascii=False), ex=self.ttl)
        if turn_id not in doc["turn_ids"]:
            doc["turn_ids"].append(turn_id)
        doc["state"] = turn.get("state") or doc["state"]
        doc["updated_at"] = _now()
        doc["usage"] = {"total_tokens": self._sum_turns(session_id, doc["turn_ids"])}
        self._write(doc)
        return doc

    def turns(self, session_id: str) -> list[dict]:
        doc = self.require(session_id)
        found: list[dict] = []
        for turn_id in doc["turn_ids"]:
            raw = self.redis.get(self._turn_key(session_id, turn_id))
            if raw:
                found.append(json.loads(raw))
        return found

    def list_for_user(self, user_id: str, *, chatbot_id: str | None = None) -> list[dict]:
        return self._read_index(self._user_index(user_id), chatbot_id=chatbot_id)

    def list_all(self) -> list[dict]:
        return self._read_index(ADMIN_INDEX)

    def _read_index(self, index_key: str, *, chatbot_id: str | None = None) -> list[dict]:
        session_ids = self.redis.zrevrange(index_key, 0, -1)
        found: list[dict] = []
        for session_id in session_ids:
            doc = self.get(session_id)
            if doc is None:
                self.redis.zrem(index_key, session_id)
                continue
            if chatbot_id and doc["chatbot_id"] != chatbot_id:
                continue
            found.append(doc)
        return found

    def _sum_turns(self, session_id: str, turn_ids: list[str]) -> int:
        total = 0
        for turn_id in turn_ids:
            raw = self.redis.get(self._turn_key(session_id, turn_id))
            if not raw:
                continue
            total += turn_total_tokens(json.loads(raw))
        return total

    def _write(self, doc: dict) -> None:
        session_id = doc["id"]
        self.redis.set(self._session_key(session_id), json.dumps(doc, ensure_ascii=False), ex=self.ttl)
        for turn_id in doc.get("turn_ids") or []:
            self.redis.expire(self._turn_key(session_id, turn_id), self.ttl)
        score = time.time()
        self.redis.zadd(self._user_index(doc["user_id"]), {session_id: score})
        self.redis.zadd(ADMIN_INDEX, {session_id: score})

    @staticmethod
    def _session_key(session_id: str) -> str:
        return f"chat:session:{session_id}"

    @staticmethod
    def _turn_key(session_id: str, turn_id: str) -> str:
        return f"chat:turn:{session_id}:{turn_id}"

    @staticmethod
    def _user_index(user_id: str) -> str:
        return f"user:{user_id}:sessions"
