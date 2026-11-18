"""Load a qa.json bank into PostgreSQL."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from shared.models import QaItem, QaResult, QaRun


def question_hash(question: str) -> str:
    return hashlib.sha256(question.strip().encode("utf-8")).hexdigest()


def load_qa_file(path: Path) -> list[dict]:
    return parse_qa_payload(path.read_text(encoding="utf-8"))


def parse_qa_payload(raw: str | bytes) -> list[dict]:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    payload = json.loads(raw)
    if not isinstance(payload, list):
        raise ValueError("qa.json must be a JSON array of document objects")
    return payload


def merge_documents(payload: list[dict]) -> dict[str, list[dict]]:
    """Group qa_pairs by document_name. Duplicate document entries are merged."""
    by_doc: dict[str, list[dict]] = defaultdict(list)
    seen_questions: dict[str, set[str]] = defaultdict(set)
    for block in payload:
        if not isinstance(block, dict):
            continue
        document_name = str(block.get("document_name") or "").strip()
        if not document_name:
            continue
        pairs = block.get("qa_pairs") or []
        if not isinstance(pairs, list):
            continue
        for pair in pairs:
            if not isinstance(pair, dict):
                continue
            question = str(pair.get("question") or "").strip()
            answer = str(pair.get("answer") or "").strip()
            if not question or not answer:
                continue
            if question in seen_questions[document_name]:
                continue
            seen_questions[document_name].add(question)
            difficulty = pair.get("difficulty", 1)
            try:
                difficulty_int = int(difficulty)
            except (TypeError, ValueError):
                difficulty_int = 1
            by_doc[document_name].append(
                {
                    "question": question,
                    "reference_answer": answer,
                    "difficulty": max(1, min(5, difficulty_int)),
                }
            )
    return dict(by_doc)


def import_qa_bank(
    session: Session,
    path: Path | None = None,
    *,
    payload: list[dict] | None = None,
    replace_documents: bool = True,
) -> dict:
    """Upsert QA items from a file or an in-memory payload.

    By default, replaces all items for documents present in the source.
    """
    if payload is None:
        if path is None:
            raise ValueError("Provide a qa.json path or payload")
        payload = load_qa_file(path)
    documents = merge_documents(payload)
    now = datetime.now(timezone.utc)
    inserted = updated = deleted = 0
    for document_name, pairs in sorted(documents.items()):
        existing = {
            item.question_hash: item
            for item in session.scalars(select(QaItem).where(QaItem.document_name == document_name)).all()
        }
        incoming_hashes = {question_hash(pair["question"]) for pair in pairs}
        if replace_documents:
            stale_ids = [item.id for digest, item in existing.items() if digest not in incoming_hashes]
            if stale_ids:
                session.execute(delete(QaItem).where(QaItem.id.in_(stale_ids)))
                deleted += len(stale_ids)
        for pair in pairs:
            digest = question_hash(pair["question"])
            row = existing.get(digest)
            if row is None:
                session.add(
                    QaItem(
                        document_name=document_name,
                        question_hash=digest,
                        question=pair["question"],
                        reference_answer=pair["reference_answer"],
                        difficulty=pair["difficulty"],
                        created_at=now,
                        updated_at=now,
                    )
                )
                inserted += 1
                continue
            changed = (
                row.reference_answer != pair["reference_answer"]
                or row.difficulty != pair["difficulty"]
                or row.question != pair["question"]
            )
            if changed:
                row.question = pair["question"]
                row.reference_answer = pair["reference_answer"]
                row.difficulty = pair["difficulty"]
                row.updated_at = now
                updated += 1
    session.commit()
    return {
        "documents": len(documents),
        "questions": sum(len(pairs) for pairs in documents.values()),
        "inserted": inserted,
        "updated": updated,
        "deleted": deleted,
    }


def delete_qa_document(session: Session, document_name: str) -> dict:
    """Remove one bank document and its runs/results so analytics stay consistent."""
    name = document_name.strip()
    if not name:
        raise ValueError("document_name is required")
    item_count = session.scalar(
        select(func.count()).select_from(QaItem).where(QaItem.document_name == name)
    )
    if not item_count:
        raise ValueError("Document not found in QA bank")

    run_ids = list(session.scalars(select(QaRun.id).where(QaRun.document_name == name)).all())
    results_deleted = 0
    if run_ids:
        result = session.execute(delete(QaResult).where(QaResult.run_id.in_(run_ids)))
        results_deleted = int(result.rowcount or 0)
        session.execute(delete(QaRun).where(QaRun.id.in_(run_ids)))
    items_result = session.execute(delete(QaItem).where(QaItem.document_name == name))
    session.commit()
    return {
        "document_name": name,
        "items_deleted": int(items_result.rowcount or 0),
        "runs_deleted": len(run_ids),
        "results_deleted": results_deleted,
    }
