"""Upload the two ready datasets to a RAGFlow v1.0.0 HTTP API."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import httpx

from audit_prep.config import Settings

_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)


class RagflowError(RuntimeError):
    pass


def markdown_body_for_upload(text: str) -> str:
    """Drop YAML frontmatter so Title Chunker does not index it as the first chunk.

    Metadata stays on the document through ``meta_fields`` from the sidecar.
    """
    match = _FRONTMATTER.match(text)
    if not match:
        return text
    return match.group(2).lstrip("\n")


class RagflowClient:
    def __init__(self, base_url: str, api_key: str) -> None:
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=httpx.Timeout(180.0),
        )

    def close(self) -> None:
        self._http.close()

    def _data(self, response: httpx.Response) -> object:
        try:
            payload = response.json()
        except json.JSONDecodeError as exc:
            raise RagflowError(f"RAGFlow returned a non-JSON response ({response.status_code})") from exc
        if response.status_code >= 400 or payload.get("code") not in (0, None):
            raise RagflowError(payload.get("message") or response.text)
        return payload.get("data")

    def find_dataset(self, name: str) -> str | None:
        data = self._data(self._http.get("/api/v1/datasets", params={"name": name, "page": 1, "page_size": 50}))
        for item in _as_records(data):
            if item.get("name") == name:
                return str(item["id"])
        return None

    def list_documents(self, dataset_id: str, *, metadata_condition: dict | None = None) -> list[dict]:
        """Return every document row, including ``meta_fields`` when RAGFlow sends them."""
        page = 1
        found: list[dict] = []
        total: int | None = None
        while True:
            params: dict[str, object] = {"page": page, "page_size": 100}
            if metadata_condition:
                params["metadata_condition"] = json.dumps(metadata_condition, ensure_ascii=False)
            data = self._data(self._http.get(f"/api/v1/datasets/{dataset_id}/documents", params=params))
            records = _as_records(data)
            if isinstance(data, dict) and isinstance(data.get("total"), int):
                total = data["total"]
            found.extend(records)
            if len(records) < 100 or (total is not None and len(found) >= total):
                return found
            page += 1

    def retrieve(
        self,
        *,
        question: str,
        dataset_ids: list[str],
        page_size: int,
        metadata_condition: dict | None = None,
        similarity_threshold: float = 0.2,
        keywords_similarity_weight: float = 0.7,
        keyword: bool = False,
        use_kg: bool = False,
        include_knowledge_compilation: bool = False,
    ) -> dict:
        """One hybrid retrieval call. Metadata narrows the documents before ranking."""
        body: dict[str, object] = {
            "question": question,
            "dataset_ids": dataset_ids,
            "page": 1,
            "page_size": page_size,
            "similarity_threshold": similarity_threshold,
            "keywords_similarity_weight": keywords_similarity_weight,
            "keyword": keyword,
            "use_kg": use_kg,
            "include_knowledge_compilation": include_knowledge_compilation,
        }
        if metadata_condition:
            body["metadata_condition"] = metadata_condition
        data = self._data(self._http.post("/api/v1/retrieval", json=body))
        if not isinstance(data, dict):
            raise RagflowError("Retrieval response did not include a result object")
        return data

    def ensure_dataset(self, name: str, pipeline_id: str | None) -> str:
        existing = self.find_dataset(name)
        if existing:
            return existing
        if pipeline_id:
            body: dict[str, object] = {
                "name": name,
                "language": "Persian",
                "parse_type": 2,
                "pipeline_id": pipeline_id,
            }
        else:
            body = {
                "name": name,
                "language": "Persian",
                "parse_type": 1,
                "parser_id": "laws",
            }
        created = self._data(self._http.post("/api/v1/datasets", json=body))
        if not isinstance(created, dict) or "id" not in created:
            raise RagflowError(f"Dataset create response did not include an id for {name}")
        return str(created["id"])

    def upload_markdown(self, dataset_id: str, path: Path, meta_fields: dict | None) -> str:
        body = markdown_body_for_upload(path.read_text(encoding="utf-8"))
        response = self._http.post(
            f"/api/v1/datasets/{dataset_id}/documents",
            files={"file": (path.name, body.encode("utf-8"), "text/markdown")},
        )
        uploaded = self._data(response)
        if not isinstance(uploaded, list) or not uploaded:
            raise RagflowError(f"Upload of {path.name} returned no document")
        document_id = str(uploaded[0]["id"])
        if meta_fields:
            self._data(
                self._http.patch(
                    f"/api/v1/datasets/{dataset_id}/documents/{document_id}",
                    json={"meta_fields": meta_fields},
                )
            )
        return document_id

    def parse_documents(self, dataset_id: str, document_ids: list[str]) -> None:
        if not document_ids:
            return
        self._data(
            self._http.post(
                f"/api/v1/datasets/{dataset_id}/chunks",
                json={"document_ids": document_ids},
            )
        )


def _as_records(data: object) -> list[dict]:
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        for key in ("docs", "datasets", "chunks"):
            records = data.get(key)
            if isinstance(records, list):
                return [item for item in records if isinstance(item, dict)]
    return []


def _meta_fields(sidecar: Path) -> dict[str, str]:
    if not sidecar.is_file():
        return {}
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    fields = {}
    for key in ("standard_id", "standard_number", "category", "approval_status", "effective_date"):
        value = payload.get(key)
        if value is not None:
            fields[key] = str(value)
    return fields


def _selected(files: list[Path], only: set[str] | None) -> list[Path]:
    if not only:
        return files
    return [path for path in files if path.stem in only]


def sync_ready_datasets(settings: Settings, *, dry_run: bool = False, only: set[str] | None = None) -> list[str]:
    base_url = os.environ.get("RAGFLOW_BASE_URL", "http://localhost:9380")
    api_key = os.environ.get("RAGFLOW_API_KEY", "")
    scope_name = os.environ.get("RAGFLOW_DATASET_SCOPE", "audit-standards-scope")
    full_name = os.environ.get("RAGFLOW_DATASET_FULL", "audit-standards-full")
    scope_pipeline = os.environ.get("RAGFLOW_PIPELINE_ID_SCOPE") or None
    full_pipeline = os.environ.get("RAGFLOW_PIPELINE_ID_FULL") or None
    scope_files = _selected(sorted(settings.dataset_a_dir.glob("*.md")), only)
    full_files = _selected(sorted(settings.dataset_b_dir.glob("*.md")), only)
    if not scope_files and not full_files:
        raise RagflowError("No Markdown files in data/04_ready_for_ragflow. Run export-approved first.")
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
            "Dataset B requires RAGFLOW_PIPELINE_ID_FULL. "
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
        scope_docs = [client.upload_markdown(scope_id, path, _meta_fields(settings.dataset_b_dir / f"{path.stem}.meta.json")) for path in scope_files]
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
            "Dataset A was created with the built-in laws parser. "
            "Set RAGFLOW_PIPELINE_ID_SCOPE to use the Title Chunker pipeline."
        )
    return plan
