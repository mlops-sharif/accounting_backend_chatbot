"""Stable identity and dataset names for the standards chatbot."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

PACKAGE_DIR = Path(__file__).resolve().parent
CONFIG_DIR = PACKAGE_DIR / "config"
MANIFEST_PATH = PACKAGE_DIR / "manifest.yaml"


@dataclass(frozen=True)
class ChatbotManifest:
    id: str
    slug: str
    display_name: str
    description: str
    dataset_scope: str
    dataset_full: str
    pipeline_scope_env: str
    pipeline_full_env: str
    data_paths: dict[str, str]
    config_dir: Path
    package_dir: Path

    def pipeline_scope_id(self) -> str | None:
        return os.environ.get(self.pipeline_scope_env) or None

    def pipeline_full_id(self) -> str | None:
        return os.environ.get(self.pipeline_full_env) or None


def load_manifest(path: Path | None = None) -> ChatbotManifest:
    manifest_path = path or MANIFEST_PATH
    loaded = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError(f"{manifest_path} must be a YAML mapping.")
    slug = str(loaded["slug"])
    datasets = loaded.get("datasets") or {}
    pipelines = loaded.get("pipelines") or {}
    data = loaded.get("data") or {}
    return ChatbotManifest(
        id=str(loaded["id"]),
        slug=slug,
        display_name=str(loaded["display_name"]),
        description=str(loaded.get("description") or ""),
        dataset_scope=str(datasets.get("scope") or f"{slug}-scope"),
        dataset_full=str(datasets.get("full") or f"{slug}-full"),
        pipeline_scope_env=str(pipelines.get("scope_id_env") or "RAGFLOW_PIPELINE_ID_SCOPE"),
        pipeline_full_env=str(pipelines.get("full_id_env") or "RAGFLOW_PIPELINE_ID_FULL"),
        data_paths={str(key): str(value) for key, value in data.items()},
        config_dir=manifest_path.parent / "config",
        package_dir=manifest_path.parent,
    )
