"""Copy parsed RAGFlow chunks into the Persian BM25 index."""

from __future__ import annotations

import os
from pathlib import Path

from chatbots.audit_standards.manifest import ChatbotManifest, load_manifest
from shared.keyword_index import KeywordIndex, keyword_index_from_env
from shared.ragflow_client import RagflowClient, RagflowError

_META_KEYS = ("standard_id", "standard_title", "approval_status")


def sync_keyword_index(
    *,
    dry_run: bool = False,
    only: set[str] | None = None,
    manifest: ChatbotManifest | None = None,
) -> list[str]:
    """Index chunks RAGFlow has already parsed for this chatbot's two datasets."""
    manifest = manifest or load_manifest()
    base_url = os.environ.get("RAGFLOW_BASE_URL", "http://localhost:9380")
    api_key = os.environ.get("RAGFLOW_API_KEY", "")
    if not api_key:
        raise RagflowError("Set RAGFLOW_API_KEY to a RAGFlow API token.")
    scope_name = manifest.dataset_scope
    full_name = manifest.dataset_full
    plan = [f"keyword index for {scope_name} and {full_name}", f"RAGFlow {base_url}"]
    if only:
        plan.append("limited to " + ", ".join(sorted(only)))
    index = keyword_index_from_env()
    if index is None:
        raise RagflowError("Set ELASTICSEARCH_URL to the Persian BM25 Elasticsearch, for example http://localhost:9200.")
    plan.append(f"Elasticsearch index {index.name}")
    client = RagflowClient(base_url, api_key)
    try:
        for dataset_name in (scope_name, full_name):
            dataset_id = client.find_dataset(dataset_name)
            if not dataset_id:
                raise RagflowError(f"RAGFlow has no dataset named {dataset_name}.")
            documents = client.list_documents(dataset_id)
            selected = [document for document in documents if _selected(document, only)]
            collected: dict[str, list[dict]] = {}
            skipped: list[str] = []
            for document in selected:
                document_id = str(document.get("id") or document.get("document_id") or "")
                if not document_id:
                    continue
                chunks = _rows(client.list_chunks(dataset_id, document_id), document, dataset_name)
                if not chunks:
                    skipped.append(str(document.get("name") or document_id))
                    continue
                collected[document_id] = chunks
            chunk_count = sum(len(rows) for rows in collected.values())
            if dry_run:
                plan.append(
                    f"{dataset_name}: {chunk_count} chunks from {len(collected)} documents, {len(skipped)} not parsed yet"
                )
                continue
            written = index.replace_chunks(dataset_name, collected)
            plan.append(f"{dataset_name}: indexed {written} chunks from {len(collected)} documents")
            if skipped:
                plan.append(f"{dataset_name}: skipped {len(skipped)} documents with no chunks yet")
    finally:
        client.close()
        index.close()
    return plan


def _selected(document: dict, only: set[str] | None) -> bool:
    if not only:
        return True
    meta = _meta(document)
    name = str(document.get("name") or "")
    stem = Path(name).stem
    return meta.get("standard_id", "") in only or stem in only or name in only


def _meta(document: dict) -> dict[str, str]:
    raw = document.get("meta_fields")
    if not isinstance(raw, dict):
        return {}
    return {key: str(raw.get(key) or "") for key in _META_KEYS}


def _rows(chunks: list[dict], document: dict, dataset_name: str) -> list[dict]:
    meta = _meta(document)
    document_id = str(document.get("id") or document.get("document_id") or "")
    rows: list[dict] = []
    for chunk in chunks:
        if chunk.get("available") is False:
            continue
        chunk_id = str(chunk.get("id") or chunk.get("chunk_id") or "")
        content = chunk.get("content") or chunk.get("content_with_weight") or ""
        if not chunk_id or not str(content).strip():
            continue
        rows.append(
            {
                "chunk_id": chunk_id,
                "document_id": document_id,
                "dataset_name": dataset_name,
                "standard_id": meta.get("standard_id", ""),
                "standard_title": meta.get("standard_title", ""),
                "document_name": str(document.get("name") or ""),
                "approval_status": meta.get("approval_status", ""),
                "content": str(content),
            }
        )
    return rows
