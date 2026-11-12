"""Password hashing, JWT access tokens, and the first admin account."""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from shared.db import get_session_factory
from shared.models import User
from shared.settings import get_settings

ROLES = {"user", "admin"}


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(*, user_id: uuid.UUID, role: str) -> str:
    settings = get_settings()
    if not settings.jwt_secret:
        raise RuntimeError("Set JWT_SECRET before issuing access tokens.")
    expires = datetime.now(timezone.utc) + timedelta(seconds=settings.jwt_expire_seconds)
    payload = {"sub": str(user_id), "role": role, "exp": expires}
    token = jwt.encode(payload, settings.jwt_secret, algorithm="HS256")
    return token if isinstance(token, str) else token.decode("utf-8")


def decode_access_token(token: str) -> dict | None:
    settings = get_settings()
    if not settings.jwt_secret:
        return None
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    if not isinstance(payload, dict) or "sub" not in payload:
        return None
    return payload


def bootstrap_admin() -> None:
    """Create the first admin when the users table is empty and the env vars are set."""
    username = os.environ.get("ADMIN_USERNAME", "").strip().lower()
    password = os.environ.get("ADMIN_PASSWORD", "")
    if not username or not password:
        return
    factory = get_session_factory()
    db: Session = factory()
    try:
        count = db.scalar(select(func.count()).select_from(User))
        if count:
            return
        db.add(
            User(
                username=username,
                password_hash=hash_password(password),
                full_name=os.environ.get("ADMIN_FULL_NAME", "Admin").strip() or "Admin",
                role="admin",
                is_active=True,
            )
        )
        db.commit()
    finally:
        db.close()
