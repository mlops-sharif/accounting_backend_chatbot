"""Chatbot catalog for the frontend."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from shared.api.deps import get_current_user
from shared.api.schemas import ChatbotOut
from shared.models import User
from shared.registry import discover_chatbots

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
