"""Username and password login, plus admin-created users."""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from shared.api.deps import get_current_user, require_admin
from shared.api.schemas import LoginRequest, TokenResponse, UserCreate, UserOut, user_out
from shared.auth import ROLES, create_access_token, hash_password, verify_password
from shared.db import get_db
from shared.models import User

router = APIRouter()

_USERNAME = re.compile(r"^[\w.-]{3,64}$")


def _normalize_username(username: str) -> str:
    return username.strip().lower()


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    username = _normalize_username(body.username)
    user = db.scalar(select(User).where(User.username == username))
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    return TokenResponse(access_token=create_access_token(user_id=user.id, role=user.role))


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> UserOut:
    return user_out(user)


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(
    body: UserCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> UserOut:
    username = _normalize_username(body.username)
    if _USERNAME.fullmatch(username) is None:
        raise HTTPException(status_code=422, detail="Enter a valid username")
    if body.role not in ROLES:
        raise HTTPException(status_code=422, detail="Role must be user or admin")
    existing = db.scalar(select(User).where(User.username == username))
    if existing is not None:
        raise HTTPException(status_code=409, detail="A user with this username already exists")
    user = User(
        username=username,
        password_hash=hash_password(body.password),
        full_name=body.full_name.strip(),
        role=body.role,
        is_active=True,
    )
    if not user.full_name:
        raise HTTPException(status_code=422, detail="Full name is required")
    db.add(user)
    db.commit()
    db.refresh(user)
    return user_out(user)
