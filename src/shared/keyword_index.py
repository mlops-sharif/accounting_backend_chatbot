"""Persian BM25 over RAGFlow chunk text, stored in a separate Elasticsearch index.

RAGFlow tokenizes before it writes to its own document engine, and that tokenizer
does not analyze Persian. This index uses Elasticsearch's Persian analyzer on the
chunk text RAGFlow already extracted. It is not RAGFlow's chunk index.
"""

from __future__ import annotations

import json
import os
from typing import Protocol

import httpx

from shared.ragflow_client import RagflowError

_INDEX_BODY = {
    "settings": {
        "analysis": {
            "char_filter": {
                "persian_zwnj": {
                    "type": "mapping",
                    "mappings": ["\\u200C=>\\u0020", "\\u200D=>", "\\u00A0=>\\u0020"],
                }
            },
            "filter": {
                "persian_stop": {"type": "stop", "stopwords": "_persian_"},
            },
            "analyzer": {
                "persian_bm25": {
                    "tokenizer": "standard",
                    "char_filter": ["persian_zwnj"],
                    "filter": [
                        "lowercase",
                        "decimal_digit",
                        "arabic_normalization",
                        "persian_normalization",
                        "persian_stop",
                    ],
                }
            },
        }
    },
    "mappings": {
        "properties": {
            "chunk_id": {"type": "keyword"},
            "document_id": {"type": "keyword"},
            "dataset_name": {"type": "keyword"},
            "standard_id": {"type": "keyword"},
            "standard_title": {"type": "keyword", "index": False},
            "document_name": {"type": "keyword", "index": False},
            "approval_status": {"type": "keyword"},
            "content": {"type": "text", "analyzer": "persian_bm25"},
        }
    },
}


class KeywordSearch(Protocol):
    def search(
        self,
        *,
        question: str,
        dataset_name: str,
        size: int,
        metadata_condition: dict | None = None,
    ) -> list[dict]: ...


def keyword_index_from_env() -> "KeywordIndex | None":
    """Return the keyword index when ``ELASTICSEARCH_URL`` is set, otherwise skip the mix."""
    url = os.environ.get("ELASTICSEARCH_URL", "").strip()
    if not url:
        return None
    index = os.environ.get("ELASTICSEARCH_INDEX", "audit-bm25").strip() or "audit-bm25"
    return KeywordIndex(url, index)


def metadata_filters(dataset_name: str, metadata_condition: dict | None) -> list[dict]:
    """Translate a RAGFlow metadata condition into Elasticsearch filters.

    Only ``=`` is used by the retrieval configs. An empty ``or`` matches nothing.
    """
    filters: list[dict] = [{"term": {"dataset_name": dataset_name}}]
    if not metadata_condition:
        return filters
    conditions = metadata_condition.get("conditions") or []
    if not isinstance(conditions, list):
        raise RagflowError("metadata_condition.conditions must be a list")
    clauses = []
    for item in conditions:
        if not isinstance(item, dict):
            raise RagflowError("metadata condition is not an object")
        operator = item.get("comparison_operator")
        if operator != "=":
            raise RagflowError(f"Keyword index does not support comparison {operator}")
        name = str(item.get("name") or "")
        if not name:
            raise RagflowError("metadata condition is missing a field name")
        clauses.append({"term": {name: item.get("value")}})
    logic = str(metadata_condition.get("logic") or "and")
    if logic == "or":
        if not clauses:
            filters.append({"match_none": {}})
        else:
            filters.append({"bool": {"should": clauses, "minimum_should_match": 1}})
    elif logic == "and":
        filters.extend(clauses)
    else:
        raise RagflowError(f"Keyword index does not support metadata logic {logic}")
    return filters


class KeywordIndex:
    def __init__(self, base_url: str, index: str) -> None:
        self.name = index
        self._index = index
        self._http = httpx.Client(base_url=base_url.rstrip("/"), timeout=httpx.Timeout(60.0))

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "KeywordIndex":
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def ensure_index(self) -> None:
        response = self._http.head(f"/{self._index}")
        if response.status_code == 200:
            return
        if response.status_code != 404:
            _raise_for_status(response)
        created = self._http.put(f"/{self._index}", json=_INDEX_BODY)
        _raise_for_status(created)

    def search(
        self,
        *,
        question: str,
        dataset_name: str,
        size: int,
        metadata_condition: dict | None = None,
    ) -> list[dict]:
        filters = metadata_filters(dataset_name, metadata_condition)
        if any("match_none" in item for item in filters):
            return []
        response = self._http.post(
            f"/{self._index}/_search",
            json={
                "size": size,
                "query": {
                    "bool": {
                        "must": [{"match": {"content": {"query": question}}}],
                        "filter": filters,
                    }
                },
                "_source": [
                    "chunk_id",
                    "document_id",
                    "content",
                    "standard_id",
                    "standard_title",
                    "document_name",
                ],
            },
        )
        if response.status_code == 404:
            raise RagflowError(
                f"Keyword index {self._index} does not exist. Run audit-prep sync-keywords after RAGFlow finishes parsing."
            )
        payload = _json(response)
        hits = _hits(payload)
        if hits:
            return hits
        if self._count(filters) == 0:
            raise RagflowError(
                f"No keyword chunks indexed for {dataset_name}. "
                "Run audit-prep sync-keywords after RAGFlow finishes parsing."
            )
        return []

    def replace_chunks(self, dataset_name: str, documents: dict[str, list[dict]]) -> int:
        """Upsert chunks for the documents that were read, then drop stale chunks of those documents.

        ``documents`` maps a RAGFlow document id to the chunk rows to keep. Documents
        that were not parsed are absent, and their previous chunks stay.
        """
        self.ensure_index()
        rows: list[dict] = []
        refreshed: list[str] = []
        for document_id, chunks in documents.items():
            if not chunks:
                continue
            refreshed.append(document_id)
            rows.extend(chunks)
        if rows:
            self._bulk(rows)
        if refreshed:
            keep = [str(row["chunk_id"]) for row in rows]
            self._delete_stale(dataset_name, refreshed, keep)
        return len(rows)

    def delete_document(self, dataset_name: str, document_id: str) -> None:
        """Drop every keyword chunk for one RAGFlow document. Missing index is a no-op."""
        response = self._http.post(
            f"/{self._index}/_delete_by_query",
            params={"refresh": "true", "conflicts": "proceed"},
            json={
                "query": {
                    "bool": {
                        "filter": [
                            {"term": {"dataset_name": dataset_name}},
                            {"term": {"document_id": document_id}},
                        ]
                    }
                }
            },
        )
        if response.status_code == 404:
            return
        _raise_for_status(response)

    def chunk_counts(self, dataset_name: str) -> dict[str, int]:
        """Map RAGFlow document id to the number of keyword chunks stored for it."""
        response = self._http.post(
            f"/{self._index}/_search",
            json={
                "size": 0,
                "query": {"term": {"dataset_name": dataset_name}},
                "aggs": {"documents": {"terms": {"field": "document_id", "size": 10000}}},
            },
        )
        if response.status_code == 404:
            return {}
        payload = _json(response)
        buckets = ((payload.get("aggregations") or {}).get("documents") or {}).get("buckets") or []
        counts: dict[str, int] = {}
        if not isinstance(buckets, list):
            return counts
        for bucket in buckets:
            if not isinstance(bucket, dict):
                continue
            key = str(bucket.get("key") or "")
            if key:
                counts[key] = int(bucket.get("doc_count") or 0)
        return counts

    def _count(self, filters: list[dict]) -> int:
        response = self._http.post(
            f"/{self._index}/_count",
            json={"query": {"bool": {"filter": filters}}},
        )
        if response.status_code == 404:
            return 0
        payload = _json(response)
        count = payload.get("count")
        return int(count) if isinstance(count, int) else 0

    def _bulk(self, rows: list[dict]) -> None:
        lines: list[str] = []
        for row in rows:
            doc_id = f"{row['dataset_name']}:{row['chunk_id']}"
            lines.append(json.dumps({"index": {"_id": doc_id}}, ensure_ascii=False))
            lines.append(json.dumps(row, ensure_ascii=False))
        response = self._http.post(
            f"/{self._index}/_bulk",
            params={"refresh": "true"},
            content=("\n".join(lines) + "\n").encode("utf-8"),
            headers={"Content-Type": "application/x-ndjson"},
        )
        payload = _json(response)
        if not payload.get("errors"):
            return
        for item in payload.get("items") or []:
            if not isinstance(item, dict):
                continue
            action = next(iter(item.values()), None)
            if isinstance(action, dict) and action.get("error"):
                raise RagflowError(f"Elasticsearch bulk index failed: {action['error']}")
        raise RagflowError("Elasticsearch bulk index failed.")

    def _delete_stale(self, dataset_name: str, document_ids: list[str], keep_chunk_ids: list[str]) -> None:
        response = self._http.post(
            f"/{self._index}/_delete_by_query",
            params={"refresh": "true", "conflicts": "proceed"},
            json={
                "query": {
                    "bool": {
                        "filter": [
                            {"term": {"dataset_name": dataset_name}},
                            {"terms": {"document_id": document_ids}},
                        ],
                        "must_not": [{"terms": {"chunk_id": keep_chunk_ids}}],
                    }
                }
            },
        )
        _raise_for_status(response)


def _hits(payload: dict) -> list[dict]:
    raw = payload.get("hits")
    if not isinstance(raw, dict):
        return []
    items = raw.get("hits")
    if not isinstance(items, list):
        return []
    found: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        source = item.get("_source")
        if not isinstance(source, dict):
            continue
        try:
            score = float(item.get("_score") or 0)
        except (TypeError, ValueError):
            score = 0.0
        found.append(
            {
                "content": source.get("content") or "",
                "document_id": str(source.get("document_id") or ""),
                "chunk_id": str(source.get("chunk_id") or ""),
                "score": score,
                "standard_id": str(source.get("standard_id") or ""),
                "standard_title": str(source.get("standard_title") or ""),
                "document_name": str(source.get("document_name") or ""),
            }
        )
    return found


def _json(response: httpx.Response) -> dict:
    try:
        payload = response.json()
    except json.JSONDecodeError as exc:
        raise RagflowError(f"Elasticsearch returned a non-JSON response ({response.status_code})") from exc
    if response.status_code >= 400:
        error = payload.get("error", payload) if isinstance(payload, dict) else payload
        raise RagflowError(f"Elasticsearch failed: {error}")
    return payload if isinstance(payload, dict) else {}


def _raise_for_status(response: httpx.Response) -> None:
    if response.status_code >= 400:
        _json(response)
