"""Structured question decomposition for multi-query gather."""

from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx
from pydantic import BaseModel, Field, ValidationError, field_validator

from shared.ragflow_client import RagflowError
from shared.ragflow_config import PlannerAgentConfig
from chatbots.audit_standards.retrieval import coerce_usage


class InformationNeed(BaseModel):
    id: str
    kind: str = "other"
    query: str
    must_cite_clause: bool = True
    status: str = "open"

    @field_validator("id", "kind", "query", mode="before")
    @classmethod
    def _strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("query")
    @classmethod
    def _query_required(cls, value: str) -> str:
        if not value:
            raise ValueError("query is empty")
        return value


class Plan(BaseModel):
    intent: str = "other"
    needs: list[InformationNeed] = Field(min_length=1)

    @field_validator("intent", mode="before")
    @classmethod
    def _strip_intent(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or "other"
        return value or "other"


class RefinePayload(BaseModel):
    needs: list[InformationNeed] = Field(min_length=1)


def fallback_plan(question: str) -> Plan:
    text = (question or "").strip() or "سوال"
    return Plan(intent="other", needs=[InformationNeed(id="n1", kind="other", query=text)])


def plan_to_dict(plan: Plan) -> dict[str, Any]:
    return plan.model_dump()


def run_planner(
    agent: PlannerAgentConfig,
    *,
    question: str,
) -> tuple[Plan, dict | None]:
    """Call the planner model. On missing config or bad JSON, return a one-need fallback."""
    raw, usage = _chat_json(
        agent,
        system=agent.system_prompt,
        user=agent.user_prompt.format(question=question),
    )
    if raw is None:
        return fallback_plan(question), usage
    try:
        plan = Plan.model_validate(_parse_json_object(raw))
    except (ValidationError, ValueError, json.JSONDecodeError):
        return fallback_plan(question), usage
    return _unique_need_ids(plan), usage


def refine_open_needs(
    agent: PlannerAgentConfig,
    *,
    question: str,
    needs: list[dict],
    evidence_clauses: list[dict],
) -> tuple[list[dict], dict | None]:
    """Rewrite queries for open needs. Returns updated need dicts (full list passed in, opens rewritten)."""
    open_items = [item for item in needs if item.get("status") != "satisfied"]
    if not open_items:
        return needs, None
    open_text = "\n".join(
        f"- {item.get('id')}: kind={item.get('kind')}; query={item.get('query')}" for item in open_items
    )
    excerpts = []
    for chunk in evidence_clauses[:12]:
        title = chunk.get("standard_title") or chunk.get("standard_id") or ""
        content = str(chunk.get("content") or "")[:400]
        excerpts.append(f"[{title}]\n{content}")
    evidence = "\n\n".join(excerpts) or "(none)"
    raw, usage = _chat_json(
        agent,
        system=agent.refine_system_prompt,
        user=agent.refine_user_prompt.format(
            question=question,
            open_needs=open_text,
            evidence=evidence,
        ),
    )
    if raw is None:
        return needs, usage
    try:
        payload = RefinePayload.model_validate(_parse_json_object(raw))
    except (ValidationError, ValueError, json.JSONDecodeError):
        return needs, usage
    by_id = {item.id: item.query for item in payload.needs}
    updated: list[dict] = []
    for item in needs:
        copy = dict(item)
        need_id = str(copy.get("id") or "")
        if copy.get("status") != "satisfied" and need_id in by_id and by_id[need_id].strip():
            copy["query"] = by_id[need_id].strip()
        updated.append(copy)
    return updated, usage


def _unique_need_ids(plan: Plan) -> Plan:
    seen: set[str] = set()
    needs: list[InformationNeed] = []
    for index, need in enumerate(plan.needs, start=1):
        need_id = need.id or f"n{index}"
        if need_id in seen:
            need_id = f"n{index}"
        seen.add(need_id)
        needs.append(need.model_copy(update={"id": need_id, "status": "open"}))
    return Plan(intent=plan.intent, needs=needs)


def _parse_json_object(text: str) -> dict:
    cleaned = text.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end < start:
        raise ValueError("planner response is not a JSON object")
    payload = json.loads(cleaned[start : end + 1])
    if not isinstance(payload, dict):
        raise ValueError("planner response is not a JSON object")
    return payload


def _chat_json(
    agent: PlannerAgentConfig,
    *,
    system: str,
    user: str,
) -> tuple[str | None, dict | None]:
    base_url = os.environ.get(agent.base_url_env, "").rstrip("/")
    api_key = os.environ.get(agent.api_key_env, "")
    model = os.environ.get(agent.model_env, "")
    if not base_url or not api_key or not model:
        return None, None
    response = httpx.post(
        f"{base_url}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": model,
            "temperature": agent.temperature,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        },
        timeout=httpx.Timeout(120.0),
    )
    try:
        payload = response.json()
    except ValueError as exc:
        raise RagflowError(f"Planner model returned a non-JSON response ({response.status_code})") from exc
    if response.status_code >= 400:
        message = payload.get("error", payload) if isinstance(payload, dict) else payload
        raise RagflowError(f"Planner model failed: {message}")
    try:
        text = str(payload["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError) as exc:
        raise RagflowError("Planner model response did not include a message") from exc
    return text, coerce_usage(payload)
