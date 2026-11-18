"""FastAPI application for chatbot login, chat, and admin traces."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from shared.api.routers.admin import router as admin_router
from shared.api.routers.auth import router as auth_router
from shared.api.routers.chatbots import router as chatbots_router
from shared.api.routers.library import router as library_router
from shared.api.routers.qa import router as qa_router
from shared.api.routers.sessions import router as sessions_router
from shared.auth import bootstrap_admin
from shared.paths import find_root
from shared.settings import get_settings


def _migrate() -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(find_root() / "alembic.ini"))
    command.upgrade(cfg, "head")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if os.environ.get("CHATBOT_AUTO_MIGRATE", "1") == "1":
        _migrate()
        bootstrap_admin()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Chatbot API", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(auth_router, prefix="/api/auth", tags=["auth"])
    app.include_router(chatbots_router, prefix="/api/chatbots", tags=["chatbots"])
    app.include_router(sessions_router, prefix="/api", tags=["sessions"])
    app.include_router(admin_router, prefix="/api/admin", tags=["admin"])
    app.include_router(library_router, prefix="/api/admin", tags=["library"])
    app.include_router(qa_router, prefix="/api/admin", tags=["qa"])
    ui_dir = find_root() / "ui"
    if ui_dir.is_dir():
        app.mount("/ui", StaticFiles(directory=ui_dir, html=True), name="ui")
    return app


app = create_app()
