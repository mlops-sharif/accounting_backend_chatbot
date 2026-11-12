"""Request and response bodies for the chatbot API."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserCreate(BaseModel):
    username: str
    password: str = Field(min_length=8)
    full_name: str
    role: str = "user"


class UserOut(BaseModel):
    id: uuid.UUID
    username: str
    full_name: str
    role: str
    is_active: bool


class ChatbotOut(BaseModel):
    id: str
    slug: str
    display_name: str
    description: str


class SessionCreate(BaseModel):
    pass


class MessageIn(BaseModel):
    question: str


def user_out(user) -> UserOut:
    return UserOut(
        id=user.id,
        username=user.username,
        full_name=user.full_name,
        role=user.role,
        is_active=user.is_active,
    )
