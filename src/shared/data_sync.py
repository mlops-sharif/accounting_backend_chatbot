"""Upload one chatbot's ready Markdown into RAGFlow datasets named for that chatbot."""

from __future__ import annotations

import json
import os
from pathlib import Path

from chatbots.audit_standards.manifest import ChatbotManifest, load_manifest
from chatbots.audit_standards.preprocess.config import Settings
from shared.ragflow_client import RagflowClient, RagflowError


def sync_ready_datasets(
    settings: Settings,
    *,
    dry_run: bool = False,
    only: set[str] | None = None,
    manifest: ChatbotManifest | None = None,
) -> list[str]:
    manifest = manifest or load_manifest()
    base_url = os.environ.get("RAGFLOW_BASE_URL", "http://localhost:9380")
    api_key = os.environ.get("RAGFLOW_API_KEY", "")
    scope_name = manifest.dataset_scope
    full_name = manifest.dataset_full
    scope_pipeline = manifest.pipeline_scope_id()
    full_pipeline = manifest.pipeline_full_id()
    scope_files = _selected(sorted(settings.dataset_a_dir.glob("*.md")), only)
    full_files = _selected(sorted(settings.dataset_b_dir.glob("*.md")), only)
    if not scope_files and not full_files:
        ready = settings.ready_dir.relative_to(settings.root)
        raise RagflowError(f"No Markdown files in {ready}. Run export-approved first.")
    if only:
        found = {path.stem for path in scope_files} | {path.stem for path in full_files}
        missing = sorted(only - found)
        if missing:
            raise RagflowError(f"No exported file for: {', '.join(missing)}")
    plan = [
        f"scope dataset {scope_name}: {len(scope_files)} files",
        f"full dataset {full_name}: {len(full_files)} files",
        f"API {base_url}",
    ]
    if only:
        plan.append("limited to " + ", ".join(sorted(only)))
    if not full_pipeline:
        plan.append(
            f"Dataset B requires {manifest.pipeline_full_env}. "
            "Publish an ingestion pipeline whose Compiler uses the Graph template in templates/ragflow_graph_prompt.md."
        )
    if dry_run:
        return plan
    if not full_pipeline:
        raise RagflowError(plan[-1])
    if not api_key:
        raise RagflowError("Set RAGFLOW_API_KEY to a RAGFlow v1.0.0 API token.")
    client = RagflowClient(base_url, api_key)
    try:
        scope_id = client.ensure_dataset(scope_name, scope_pipeline)
        full_id = client.ensure_dataset(full_name, full_pipeline)
        scope_docs = [
            client.upload_markdown(scope_id, path, _meta_fields(settings.dataset_b_dir / f"{path.stem}.meta.json"))
            for path in scope_files
        ]
        full_docs = []
        for path in full_files:
            full_docs.append(client.upload_markdown(full_id, path, _meta_fields(path.with_suffix(".meta.json"))))
        client.parse_documents(scope_id, scope_docs)
        client.parse_documents(full_id, full_docs)
    finally:
        client.close()
    plan.append(f"uploaded and queued parsing for {len(scope_files) + len(full_files)} documents")
    if not scope_pipeline:
        plan.append(
            f"Dataset A was created with the built-in laws parser. "
            f"Set {manifest.pipeline_scope_env} to use the Title Chunker pipeline."
        )
    return plan


def _meta_fields(sidecar: Path) -> dict[str, str]:
    if not sidecar.is_file():
        return {}
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    fields = {}
    for key in ("standard_id", "standard_number", "category", "approval_status", "effective_date", "standard_title"):
        value = payload.get(key)
        if value is not None:
            fields[key] = str(value)
    return fields


def _selected(files: list[Path], only: set[str] | None) -> list[Path]:
    if not only:
        return files
    return [path for path in files if path.stem in only]
