"""Discover chatbot packages by the manifest.yaml in each directory."""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from chatbots.audit_standards.manifest import ChatbotManifest


@dataclass(frozen=True)
class RegisteredChatbot:
    manifest: ChatbotManifest
    package: str


def _chatbot_root() -> Path:
    return Path(__file__).resolve().parents[1] / "chatbots"


@lru_cache(maxsize=1)
def discover_chatbots() -> tuple[RegisteredChatbot, ...]:
    found: list[RegisteredChatbot] = []
    root = _chatbot_root()
    if not root.is_dir():
        return ()
    for path in sorted(root.iterdir()):
        if not path.is_dir() or not (path / "manifest.yaml").is_file():
            continue
        module = importlib.import_module(f"chatbots.{path.name}.manifest")
        manifest = module.load_manifest()
        found.append(RegisteredChatbot(manifest=manifest, package=path.name))
    return tuple(found)


def get_chatbot(chatbot_id: str) -> RegisteredChatbot | None:
    for item in discover_chatbots():
        if item.manifest.id == chatbot_id:
            return item
    return None


def clear_chatbot_cache() -> None:
    discover_chatbots.cache_clear()
