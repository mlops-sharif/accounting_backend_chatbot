"""QA bank analytics: tested/untested filters and match-score summaries."""

from __future__ import annotations

import statistics
from collections import defaultdict
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from shared.models import QaItem, QaResult, QaRun

TestedFilter = Literal["all", "tested", "untested"]


def score_stats(scores: list[float]) -> dict[str, Any]:
    """Mean / median / population std of JEV match scores (0–2 ladder)."""
    if not scores:
        return {"count": 0, "mean": None, "median": None, "std": None}
    mean = statistics.fmean(scores)
    median = statistics.median(scores)
    std = statistics.pstdev(scores) if len(scores) > 1 else 0.0
    return {
        "count": len(scores),
        "mean": round(mean, 4),
        "median": round(float(median), 4),
        "std": round(std, 4),
    }


def _run_counts(session: Session) -> dict[str, int]:
    rows = session.execute(
        select(QaRun.document_name, func.count(QaRun.id)).group_by(QaRun.document_name)
    ).all()
    return {name: int(count) for name, count in rows}


def _completed_scores_by_document(session: Session) -> dict[str, list[float]]:
    rows = session.execute(
        select(QaResult.document_name, QaResult.match_score).where(
            QaResult.status == "completed",
            QaResult.match_score.is_not(None),
        )
    ).all()
    by_doc: dict[str, list[float]] = defaultdict(list)
    for name, score in rows:
        by_doc[name].append(float(score))
    return by_doc


def list_documents(session: Session, *, tested: TestedFilter = "all") -> list[dict]:
    """Bank documents with run counts and score stats; optional tested filter."""
    if tested not in ("all", "tested", "untested"):
        raise ValueError("tested must be all, tested, or untested")

    bank_rows = session.execute(
        select(QaItem.document_name, func.count(QaItem.id))
        .group_by(QaItem.document_name)
        .order_by(QaItem.document_name)
    ).all()
    runs = _run_counts(session)
    scores = _completed_scores_by_document(session)

    documents: list[dict] = []
    for name, question_count in bank_rows:
        run_count = runs.get(name, 0)
        is_tested = run_count >= 1
        if tested == "tested" and not is_tested:
            continue
        if tested == "untested" and is_tested:
            continue
        doc_scores = scores.get(name, [])
        documents.append(
            {
                "document_name": name,
                "question_count": int(question_count),
                "run_count": run_count,
                "tested": is_tested,
                "questions_answered": len(doc_scores),
                "match_score": score_stats(doc_scores),
            }
        )
    return documents


def analytics_summary(session: Session) -> dict:
    """Totals plus per-document breakdown for the Admin QA analytics panel."""
    bank_rows = session.execute(
        select(QaItem.document_name, func.count(QaItem.id))
        .group_by(QaItem.document_name)
        .order_by(QaItem.document_name)
    ).all()
    runs = _run_counts(session)
    scores = _completed_scores_by_document(session)
    total_runs = int(session.scalar(select(func.count(QaRun.id))) or 0)

    documents: list[dict] = []
    all_scores: list[float] = []
    documents_tested = 0
    questions_in_bank = 0

    for name, question_count in bank_rows:
        q_count = int(question_count)
        questions_in_bank += q_count
        run_count = runs.get(name, 0)
        is_tested = run_count >= 1
        if is_tested:
            documents_tested += 1
        doc_scores = scores.get(name, [])
        all_scores.extend(doc_scores)
        documents.append(
            {
                "document_name": name,
                "question_count": q_count,
                "run_count": run_count,
                "tested": is_tested,
                "questions_answered": len(doc_scores),
                "match_score": score_stats(doc_scores),
            }
        )

    documents_in_bank = len(bank_rows)
    return {
        "total": {
            "documents_in_bank": documents_in_bank,
            "documents_tested": documents_tested,
            "documents_untested": documents_in_bank - documents_tested,
            "questions_in_bank": questions_in_bank,
            "questions_answered": len(all_scores),
            "runs": total_runs,
            "match_score": score_stats(all_scores),
        },
        "documents": documents,
    }
