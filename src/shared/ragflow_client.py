"""HTTP client for a RAGFlow v1.0.0 retrieval API."""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx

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

    def list_datasets(self) -> list[dict]:
        """Return every dataset that already exists. This does not create one."""
        page = 1
        found: list[dict] = []
        seen: set[str] = set()
        while page <= 100:
            data = self._data(self._http.get("/api/v1/datasets", params={"page": page, "page_size": 100}))
            records = _as_records(data)
            fresh: list[dict] = []
            for item in records:
                identity = str(item.get("id") or "")
                if identity and identity in seen:
                    continue
                if identity:
                    seen.add(identity)
                fresh.append(item)
            found.extend(fresh)
            if len(records) < 100 or not fresh:
                return found
            page += 1
        return found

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

    def list_chunks(self, dataset_id: str, document_id: str) -> list[dict]:
        """Return every parsed chunk of one document. Empty when parsing has not finished."""
        page = 1
        page_size = 100
        found: list[dict] = []
        total: int | None = None
        while True:
            data = self._data(
                self._http.get(
                    f"/api/v1/datasets/{dataset_id}/documents/{document_id}/chunks",
                    params={"page": page, "page_size": page_size},
                )
            )
            records: list[dict] = []
            if isinstance(data, dict):
                chunks = data.get("chunks")
                if isinstance(chunks, list):
                    records = [item for item in chunks if isinstance(item, dict)]
                if isinstance(data.get("total"), int):
                    total = data["total"]
            elif isinstance(data, list):
                records = [item for item in data if isinstance(item, dict)]
            found.extend(records)
            if (total is not None and len(found) >= total) or len(records) < page_size:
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

    def delete_documents(self, dataset_id: str, document_ids: list[str]) -> None:
        if not document_ids:
            return
        self._data(
            self._http.request(
                "DELETE",
                f"/api/v1/datasets/{dataset_id}/documents",
                json={"ids": document_ids},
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
