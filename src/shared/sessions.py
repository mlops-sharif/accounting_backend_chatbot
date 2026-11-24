"""Redis chat sessions, message history, stage traces, and token totals.

Each session key expires. A new message refreshes that TTL. Index sets are
not expired; members whose session key is gone are removed when the index is read.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Any

ADMIN_INDEX = "admin:sessions"

# Order is the pipeline. Labels are what the reference UI prints; it does not keep a second copy.
PIPELINE: tuple[tuple[str, str], ...] = (
    ("started", "شروع"),
    ("analyzing", "تحلیل نیازها"),
    ("retrieving_scope", "مجموعه الف"),
    ("reranking_scope", "بازرتبه‌بندی الف"),
    ("routing", "مسیریابی"),
    ("retrieving_full", "مجموعه ب"),
    ("reranking", "بازرتبه‌بندی ب"),
    ("checking", "بررسی کفایت"),
    ("answering", "پاسخ"),
    ("completed", "انجام شد"),
)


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


def session_has_question(doc: dict) -> bool:
    """A trace exists only after the user has asked something."""
    if doc.get("turn_ids"):
        return True
    for message in doc.get("history") or []:
        if message.get("role") == "user" and str(message.get("content") or "").strip():
            return True
    return False


def clean_followups(raw: object, *, limit: int = 3) -> list[str]:
    """Keep a short list of distinct next questions."""
    if not isinstance(raw, list):
        return []
    found: list[str] = []
    for item in raw:
        text = str(item).strip()
        if not text or text in found:
            continue
        found.append(text)
        if len(found) >= limit:
            break
    return found


def session_followups(doc: dict, turns: list[dict]) -> list[str]:
    """Next questions for the latest completed turn. Hidden while a question is running."""
    if doc.get("state") != "completed" or not turns:
        return []
    last = turns[-1]
    if last.get("state") != "completed":
        return []
    answer = last.get("answer")
    if not isinstance(answer, dict):
        return []
    return clean_followups(answer.get("followups"))


def session_title(doc: dict) -> str:
    for message in doc.get("history") or []:
        if message.get("role") == "user" and str(message.get("content") or "").strip():
            return str(message["content"]).strip()
    return ""


def add_usage(left: dict | None, right: dict | None) -> dict | None:
    """Sum reported token counts. A missing side is skipped. Nothing is estimated."""
    if not isinstance(left, dict) and not isinstance(right, dict):
        return None
    merged: dict[str, int | None] = {}
    for key in ("prompt_tokens", "completion_tokens", "cache_tokens", "total_tokens"):
        values = []
        for source in (left, right):
            if isinstance(source, dict) and source.get(key) is not None:
                values.append(int(source[key]))
        merged[key] = sum(values) if values else None
    # Drop cache_tokens when neither side reported it, so older clients stay unchanged.
    if merged.get("cache_tokens") is None:
        merged.pop("cache_tokens", None)
    if all(value is None for value in merged.values()):
        return None
    if any(isinstance(source, dict) and source.get("estimated") for source in (left, right)):
        merged["estimated"] = True
    return merged


def aggregate_usage(turns: list[dict]) -> dict:
    embedding = reranker = llm = None
    total = 0
    for turn in turns:
        models = (turn.get("usage") or {}).get("models") or {}
        embedding = add_usage(embedding, (models.get("embedding") or {}).get("tokens"))
        reranker = add_usage(reranker, (models.get("reranker") or {}).get("tokens"))
        llm = add_usage(llm, (models.get("llm") or {}).get("tokens"))
        total += turn_total_tokens(turn)
    return {
        "total_tokens": total,
        "models": {
            "embedding": {"tokens": embedding},
            "reranker": {"tokens": reranker},
            "llm": {"tokens": llm},
        },
    }


def stage_view(state: str | None, progress: list[dict] | None) -> list[dict]:
    """Ordered pipeline rows for the stepper. Status comes from the stored state, not the client."""
    times: dict[str, str] = {}
    for item in progress or []:
        name = str(item.get("state") or "")
        at = item.get("at")
        if name and name not in times and isinstance(at, str):
            times[name] = at
    order = [stage_id for stage_id, _label in PIPELINE]
    current = state or "idle"
    current_index = order.index(current) if current in order else None
    rows: list[dict] = []
    for index, (stage_id, label) in enumerate(PIPELINE):
        at = times.get(stage_id)
        if current in ("", "idle") or (current not in order and current != "failed"):
            status = "pending"
        elif current == "failed":
            if stage_id == "completed":
                status = "failed"
                at = times.get("failed") or at
            elif stage_id in times:
                status = "done"
            else:
                status = "pending"
        elif current == "completed" or (current_index is not None and index < current_index):
            status = "done"
        elif index == current_index:
            status = "current"
        else:
            status = "pending"
        row: dict[str, str] = {"id": stage_id, "label": label, "status": status}
        if at:
            row["at"] = at
        rows.append(row)
    return rows


def build_turn(*, question: str, final: dict, error: str | None = None) -> dict:
    """Shape one question's trace from the LangGraph result."""
    scope_chunks = final.get("scope_chunks") or []
    retrieved = final.get("retrieved_clauses")
    if retrieved is None:
        retrieved = []
    ranked = final.get("clauses") or []
    scope_rerank_usage = final.get("scope_rerank_usage") if isinstance(final.get("scope_rerank_usage"), dict) else None
    clause_rerank_usage = final.get("rerank_usage") if isinstance(final.get("rerank_usage"), dict) else None
    rerank_model = final.get("rerank_model")
    scope_rerank_model = final.get("scope_rerank_model")
    rerank_model_name = rerank_model or scope_rerank_model
    answer_text = final.get("answer")
    needs = final.get("needs") or []
    plan_usage = final.get("plan_usage") if isinstance(final.get("plan_usage"), dict) else None
    refine_usage = final.get("refine_usage") if isinstance(final.get("refine_usage"), dict) else None
    scope_usage = final.get("scope_usage") if isinstance(final.get("scope_usage"), dict) else None
    full_usage = final.get("full_usage") if isinstance(final.get("full_usage"), dict) else None
    check_tokens = final.get("check_tokens") if isinstance(final.get("check_tokens"), dict) else None
    answer_tokens = final.get("answer_usage") if isinstance(final.get("answer_usage"), dict) else None
    plan = {
        **stage_usage(plan_usage, len(needs)),
        "refine_tokens": refine_usage,
        "intent": final.get("intent"),
        "needs": needs,
    }
    gather_rounds = final.get("gather_rounds") or []
    gather = {
        "rounds": gather_rounds,
        "max_rounds": final.get("max_rounds") or 0,
        "count": len(gather_rounds),
        "tokens": None,
    }
    check = {
        **stage_usage(check_tokens, 1 if final.get("check_round") is not None else 0),
        "round": final.get("check_round"),
        "satisfied_need_ids": final.get("satisfied_need_ids") or [],
        "open_need_ids": final.get("open_need_ids") or [],
    }
    dataset_a = {
        **stage_usage(scope_usage, len(scope_chunks)),
        "rerank_tokens": scope_rerank_usage,
        "rerank_model": scope_rerank_model,
        "chunks": scope_chunks,
        "standard_ids": final.get("standard_ids") or [],
        "unresolved_document_ids": final.get("unresolved_document_ids") or [],
    }
    dataset_b = {
        **stage_usage(full_usage, len(retrieved)),
        "clauses": retrieved,
        "retrieval_calls": final.get("full_retrieval_calls") or 0,
    }
    rerank = {
        **stage_usage(clause_rerank_usage, len(ranked) if rerank_model else 0),
        "model": rerank_model,
        "clauses": ranked if rerank_model else [],
    }
    final_chunks = final.get("final_chunks")
    if isinstance(final_chunks, int) and final_chunks > 0:
        rerank["final_chunks"] = final_chunks
    score_floor = final.get("score_floor")
    if isinstance(score_floor, (int, float)) and not isinstance(score_floor, bool) and float(score_floor) > 0:
        rerank["score_floor"] = float(score_floor)
    answer = {
        **stage_usage(answer_tokens, 1 if answer_text else 0),
        "text": answer_text,
        "followups": clean_followups(final.get("followups")),
        "agent": final.get("answer_agent"),
    }
    # Per graph/retrieval step. A and B stay separate; scope rerank stays off dataset B rerank.
    stage_tokens: dict[str, dict | None] = {
        "analyzing": plan_usage,
        "refine": refine_usage,
        "dataset_a": scope_usage,
        "rerank_scope": scope_rerank_usage,
        "dataset_b": full_usage,
        "rerank": clause_rerank_usage,
        "check": check_tokens,
        "answer": answer_tokens,
    }
    total = 0
    for tokens in stage_tokens.values():
        if isinstance(tokens, dict) and tokens.get("total_tokens") is not None:
            total += int(tokens["total_tokens"])
    embedding = add_usage(scope_usage, full_usage)
    rerank_tokens = add_usage(scope_rerank_usage, clause_rerank_usage)
    llm_tokens = add_usage(add_usage(plan_usage, refine_usage), answer_tokens)
    llm_model = os.environ.get("ANSWER_MODEL") or None if llm_tokens else None
    state = "failed" if error else "completed"
    return {
        "id": str(uuid.uuid4()),
        "question": question,
        "state": state,
        "plan": plan,
        "gather": gather,
        "check": check,
        "dataset_a": dataset_a,
        "dataset_b": dataset_b,
        "rerank": rerank,
        "answer": answer,
        "usage": {
            "total_tokens": total,
            "stages": stage_tokens,
            "models": {
                "embedding": {
                    "tokens": embedding,
                    "dataset_a": {"tokens": scope_usage},
                    "dataset_b": {"tokens": full_usage},
                },
                "reranker": {
                    "model": rerank_model_name,
                    "tokens": rerank_tokens,
                    "dataset_a": {"model": scope_rerank_model, "tokens": scope_rerank_usage},
                    "dataset_b": {"model": rerank_model, "tokens": clause_rerank_usage},
                },
                "llm": {
                    "model": llm_model,
                    "tokens": llm_tokens,
                    "analyzing": {"tokens": plan_usage},
                    "refine": {"tokens": refine_usage},
                    "answer": {"tokens": answer_tokens},
                },
            },
        },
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
            "progress": [],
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
        now = _now()
        progress = [] if state == "started" else list(doc.get("progress") or [])
        progress.append({"state": state, "at": now})
        doc["state"] = state
        doc["progress"] = progress
        doc["updated_at"] = now
        self._write(doc)
        return doc

    def append_message(self, session_id: str, role: str, content: str) -> dict:
        doc = self.require(session_id)
        doc["history"].append({"role": role, "content": content, "created_at": _now()})
        doc["updated_at"] = _now()
        self._write(doc)
        return doc

    def save_turn(self, session_id: str, turn: dict) -> dict:
        doc = self.require(session_id)
        turn["progress"] = list(doc.get("progress") or [])
        turn_id = turn["id"]
        self.redis.set(self._turn_key(session_id, turn_id), json.dumps(turn, ensure_ascii=False), ex=self.ttl)
        if turn_id not in doc["turn_ids"]:
            doc["turn_ids"].append(turn_id)
        doc["state"] = turn.get("state") or doc["state"]
        doc["progress"] = []
        doc["updated_at"] = _now()
        doc["usage"] = self._usage_from_turns(session_id, doc["turn_ids"])
        self._write(doc)
        return doc

    def delete(self, session_id: str) -> None:
        doc = self.require(session_id)
        for turn_id in doc.get("turn_ids") or []:
            self.redis.delete(self._turn_key(session_id, turn_id))
        self.redis.delete(self._session_key(session_id))
        self.redis.zrem(self._user_index(doc["user_id"]), session_id)
        self.redis.zrem(ADMIN_INDEX, session_id)

    def remaining_ttl(self, session_id: str) -> int | None:
        ttl = self.redis.ttl(self._session_key(session_id))
        if ttl is None or int(ttl) < 0:
            return None
        return int(ttl)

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

    def _usage_from_turns(self, session_id: str, turn_ids: list[str]) -> dict:
        turns: list[dict] = []
        for turn_id in turn_ids:
            raw = self.redis.get(self._turn_key(session_id, turn_id))
            if raw:
                turns.append(json.loads(raw))
        return aggregate_usage(turns)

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
