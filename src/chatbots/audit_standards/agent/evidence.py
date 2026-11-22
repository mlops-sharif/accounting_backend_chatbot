"""Merge gather results and decide which needs are covered."""

from __future__ import annotations

from shared.ragflow_config import RerankConfig


def limit_merged_scope(chunks: list[dict], *, limit: int) -> tuple[list[dict], list[str]]:
    """Keep the first ``limit`` merged stage A documents and the standard ids they carry.

    The list is already one chunk per document, in merge order. That order is the
    rerank order when the scope reranker ran, and the retrieval order when it did not.
    Zero or a negative limit leaves the merged list as it is.
    """
    chosen = chunks if limit <= 0 else chunks[:limit]
    standard_ids: list[str] = []
    seen: set[str] = set()
    for chunk in chosen:
        standard_id = str(chunk.get("standard_id") or "")
        if not standard_id or standard_id in seen:
            continue
        seen.add(standard_id)
        standard_ids.append(standard_id)
    return list(chosen), standard_ids


def merge_standard_ids(*groups: list[str]) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for standard_id in group:
            if not standard_id or standard_id in seen:
                continue
            seen.add(standard_id)
            ordered.append(standard_id)
    return ordered


def tag_clauses(clauses: list[dict], need_id: str) -> list[dict]:
    tagged: list[dict] = []
    for clause in clauses:
        copy = dict(clause)
        need_ids = list(copy.get("need_ids") or [])
        if need_id not in need_ids:
            need_ids.append(need_id)
        copy["need_ids"] = need_ids
        tagged.append(copy)
    return tagged


def dedupe_clauses(clauses: list[dict]) -> list[dict]:
    """Keep one row per chunk_id (or content fingerprint), merging need_ids."""
    by_key: dict[str, dict] = {}
    order: list[str] = []
    for clause in clauses:
        key = str(clause.get("chunk_id") or clause.get("id") or "")
        if not key:
            key = f"content:{hash(str(clause.get('content') or ''))}"
        existing = by_key.get(key)
        if existing is None:
            copy = dict(clause)
            copy["need_ids"] = list(copy.get("need_ids") or [])
            by_key[key] = copy
            order.append(key)
            continue
        merged_needs = list(existing.get("need_ids") or [])
        for need_id in clause.get("need_ids") or []:
            if need_id not in merged_needs:
                merged_needs.append(need_id)
        existing["need_ids"] = merged_needs
    return [by_key[key] for key in order]


def open_needs(needs: list[dict]) -> list[dict]:
    return [item for item in needs if item.get("status") != "satisfied"]


def mark_need_status(needs: list[dict], clauses: list[dict]) -> list[dict]:
    """A must-cite need is satisfied when at least one ranked clause lists its id."""
    covered: set[str] = set()
    for clause in clauses:
        for need_id in clause.get("need_ids") or []:
            covered.add(str(need_id))
    updated: list[dict] = []
    for item in needs:
        copy = dict(item)
        need_id = str(copy.get("id") or "")
        if not copy.get("must_cite_clause", True):
            copy["status"] = "satisfied" if need_id in covered or clauses else copy.get("status") or "open"
        elif need_id in covered:
            copy["status"] = "satisfied"
        else:
            copy["status"] = "open"
        updated.append(copy)
    return updated


def effective_final_chunks(config: RerankConfig | None, need_count: int) -> int:
    """Raise the answer clause cap slightly when several needs were planned."""
    if config is None or config.final_chunks <= 0:
        return 0
    n = max(1, need_count)
    return min(16, config.final_chunks * n)
