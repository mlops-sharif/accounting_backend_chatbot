"""FastAPI dependencies for the database, Redis, and the signed-in user."""

from __future__ import annotations

import uuid

import redis
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from shared.auth import decode_access_token
from shared.db import get_db
from shared.models import User
from shared.sessions import SessionStore
from shared.settings import get_settings

# Re-export for routers: `from shared.api.deps import get_db, require_admin`
__all__ = ["get_db", "get_store", "get_current_user", "require_admin"]

_bearer = HTTPBearer(auto_error=False)


def get_store() -> SessionStore:
    settings = get_settings()
    client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    return SessionStore(client, settings.chat_session_ttl_seconds)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="Not authenticated")
    payload = decode_access_token(credentials.credentials)
    if payload is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="Not authenticated") from exc
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin only")
    return user
