"""Metis TypeSafe / JEV scoring for reference vs chatbot answers."""

from __future__ import annotations

import os

import httpx

from shared.ragflow_client import RagflowError


def score_answer_match(
    *,
    question: str,
    reference_answer: str,
    bot_answer: str,
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
) -> dict:
    """Ask JEV how well the bot answer matches the reference. Returns score fields + raw payload."""
    endpoint = (base_url or os.environ.get("JEV_BASE_URL") or "https://api.metisai.ir/typesafe/v1/systemone").rstrip(
        "/"
    )
    key = api_key or os.environ.get("JEV_API_KEY") or os.environ.get("ANSWER_API_KEY") or ""
    model_name = model or os.environ.get("JEV_MODEL") or "jev-latest"
    if not key:
        raise RagflowError("Set JEV_API_KEY (or ANSWER_API_KEY) to score QA answers with Metis JEV.")
    state = (
        f"Question:\n{question}\n\n"
        f"Reference answer:\n{reference_answer}\n\n"
        f"Model answer:\n{bot_answer or '(empty)'}"
    )
    body = {
        "state": state,
        "model": model_name,
        "questions": {
            "match": {
                "type": "score",
                "instructions": (
                    "How well does the model answer match the reference answer on facts and conclusions? "
                    "Ignore wording and style. Score Persian accounting/auditing answers."
                ),
                "criteria": [
                    "No meaningful match; wrong, empty, or contradictory",
                    "Partial match; some key points correct, important gaps remain",
                    "Strong match; main facts and conclusions align with the reference",
                ],
            }
        },
    }
    response = httpx.post(
        endpoint,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json=body,
        timeout=httpx.Timeout(120.0),
    )
    try:
        payload = response.json()
    except ValueError as exc:
        raise RagflowError(f"JEV returned a non-JSON response ({response.status_code})") from exc
    if response.status_code >= 400:
        message = payload.get("error", payload) if isinstance(payload, dict) else payload
        raise RagflowError(f"JEV scoring failed: {message}")
    answers = payload.get("answers") if isinstance(payload, dict) else None
    match = answers.get("match") if isinstance(answers, dict) else None
    if not isinstance(match, dict):
        raise RagflowError("JEV response did not include answers.match")
    score = match.get("score")
    confidence = match.get("confidence")
    try:
        match_score = float(score)
    except (TypeError, ValueError) as exc:
        raise RagflowError("JEV match score is missing") from exc
    try:
        match_confidence = float(confidence) if confidence is not None else None
    except (TypeError, ValueError):
        match_confidence = None
    return {
        "match_score": match_score,
        "match_confidence": match_confidence,
        "jev_model": str(payload.get("model") or model_name),
        "jev_raw": payload,
    }
