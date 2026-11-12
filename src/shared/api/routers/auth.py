"""Email and password login, plus admin-created users."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from shared.api.deps import get_current_user, require_admin
from shared.api.schemas import LoginRequest, TokenResponse, UserCreate, UserOut, user_out
from shared.auth import ROLES, create_access_token, hash_password, verify_password
from shared.db import get_db
from shared.models import User

router = APIRouter()


def _normalize_email(email: str) -> str:
    return email.strip().lower()


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    email = _normalize_email(body.email)
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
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
    email = _normalize_email(body.email)
    if "@" not in email or email.startswith("@") or email.endswith("@"):
        raise HTTPException(status_code=422, detail="Enter a valid email")
    if body.role not in ROLES:
        raise HTTPException(status_code=422, detail="Role must be user or admin")
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise HTTPException(status_code=409, detail="A user with this email already exists")
    user = User(
        email=email,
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
