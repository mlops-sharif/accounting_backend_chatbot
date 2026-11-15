"""Runtime settings shared by every chatbot. Secrets stay in the project .env."""

from __future__ import annotations

import os
from dataclasses import dataclass

from shared.paths import load_project_env


@dataclass(frozen=True)
class AppSettings:
    database_url: str
    redis_url: str
    jwt_secret: str
    jwt_expire_seconds: int
    chat_session_ttl_seconds: int
    chat_history_turns: int
    cors_origins: list[str]
    ragflow_base_url: str
    ragflow_api_key: str
    elasticsearch_url: str
    elasticsearch_index: str


def get_settings() -> AppSettings:
    load_project_env()
    origins = [
        item.strip()
        for item in os.environ.get("CORS_ALLOWED_ORIGINS", "http://localhost:3000").split(",")
        if item.strip()
    ]
    return AppSettings(
        database_url=os.environ.get("DATABASE_URL", ""),
        redis_url=os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        jwt_secret=os.environ.get("JWT_SECRET", ""),
        jwt_expire_seconds=int(os.environ.get("JWT_EXPIRE_SECONDS", "604800")),
        chat_session_ttl_seconds=int(os.environ.get("CHAT_SESSION_TTL_SECONDS", "604800")),
        chat_history_turns=int(os.environ.get("CHAT_HISTORY_TURNS", "10")),
        cors_origins=origins,
        ragflow_base_url=os.environ.get("RAGFLOW_BASE_URL", "http://localhost:9380"),
        ragflow_api_key=os.environ.get("RAGFLOW_API_KEY", ""),
        elasticsearch_url=os.environ.get("ELASTICSEARCH_URL", ""),
        elasticsearch_index=os.environ.get("ELASTICSEARCH_INDEX", "audit-bm25"),
    )
