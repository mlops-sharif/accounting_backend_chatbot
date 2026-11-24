"""Chatbot catalog for the frontend."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from shared.api.deps import get_current_user
from shared.api.schemas import ChatbotOut
from shared.example_questions import load_example_questions
from shared.models import User
from shared.registry import discover_chatbots, get_chatbot

router = APIRouter()


@router.get("", response_model=list[ChatbotOut])
def list_chatbots(_: User = Depends(get_current_user)) -> list[ChatbotOut]:
    return [
        ChatbotOut(
            id=item.manifest.id,
            slug=item.manifest.slug,
            display_name=item.manifest.display_name,
            description=item.manifest.description,
        )
        for item in discover_chatbots()
    ]


@router.get("/{chatbot_id}/example-questions")
def example_questions(chatbot_id: str, _: User = Depends(get_current_user)) -> dict:
    """Starter questions for an empty chat. Edit the chatbot's example_questions.json."""
    chatbot = get_chatbot(chatbot_id)
    if chatbot is None:
        raise HTTPException(status_code=404, detail="Chatbot not found")
    try:
        questions = load_example_questions(chatbot.manifest.config_dir)
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"questions": questions}
