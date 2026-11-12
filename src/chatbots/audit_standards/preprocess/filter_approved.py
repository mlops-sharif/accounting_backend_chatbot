"""Decide whether a file is an active approved standard (استانداردهای مصوب)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from chatbots.audit_standards.preprocess.config import (
    ACCOUNTING,
    AUDIT,
    ETHICS,
    FOLDER_CATEGORY,
    OPERATIONAL_AUDIT,
    PROCESS,
    PUBLIC,
    SUSTAINABILITY,
)
from chatbots.audit_standards.preprocess.persian_normalizer import canonical_heading, normalize

_DRAFT = re.compile(r"پیش[\s\u200c-]*نویس")
_SUPERSEDED_NAME = re.compile(r"ملغ|منسوخ|کنار[\s\u200c-]*گذاشته")
_SUPERSEDED_COVER = re.compile(
    r"(?:این استاندارد|استاندارد حاضر).{0,50}(?:ملغی|کنار[\s\u200c-]*گذاشته)"
)
_NON_STANDARD_NAME = re.compile(r"نظرات|ساختار\s*کلی")
_FRAMEWORK = re.compile(r"چارچوب\s+مفهومی|مفاهیم\s+نظری")
_MOSAVAB = re.compile(r"مصوب")
_NUMBERED = re.compile(
    r"استاندارد\s+"
    r"(?:حسابداری(?:\s+بخش\s+عمومی)?|حسابرسی(?:\s+عملیاتی)?|افشای\s+پایداری)"
    r"(?:\s+شماره)?\s*\d{1,4}"
)
_THIS_STANDARD = re.compile(r"این استاندارد")


@dataclass(frozen=True)
class ApprovalDecision:
    status: str
    is_approved: bool
    move_to_quarantine: bool
    reason: str
    evidence: str

    @property
    def quarantine_bucket(self) -> str:
        if self.status in {"draft", "superseded", "non_standard"}:
            return self.status
        return "non_standard"


def detect_category(text: str, folder_name: str, filename: str = "") -> str:
    """Pick one of the seven categories from the cover, then the folder name."""
    region = normalize(f"{Path(filename).stem}\n{text[:500]}")
    folder_key = canonical_heading(folder_name).lower()
    hinted = FOLDER_CATEGORY.get(folder_name.strip().lower()) or FOLDER_CATEGORY.get(folder_key, "")
    rules = (
        (SUSTAINABILITY, r"افشای\s+پایداری|استانداردهای\s+افشای\s+پایداری"),
        (PUBLIC, r"حسابداری\s+بخش\s+عمومی"),
        (OPERATIONAL_AUDIT, r"حسابرسی\s+عملیاتی"),
        (ETHICS, r"آیین\s+رفتار\s+حرفه"),
        (PROCESS, r"فرآیند\s+تدوین\s+استاندارد"),
        (AUDIT, r"استاندارد\s+حسابرسی"),
        (ACCOUNTING, r"استاندارد\s+حسابداری"),
    )
    for category, pattern in rules:
        if re.search(pattern, region):
            return category
    return hinted


def _cover(text: str, limit: int = 700) -> str:
    return text[:limit]


def classify_document(filename: str, text: str, category: str) -> ApprovalDecision:
    """Classify one document from its filename and extracted text.

    Negative markers are read from the filename and the cover (the opening
    characters, which include headers). A later historical sentence such as
    «استاندارد قبلی ملغی شده است» does not reject the current standard.
    """
    name = canonical_heading(filename.replace("_", " ").replace("-", " "))
    body = normalize(text)
    cover = _cover(body)

    if _SUPERSEDED_NAME.search(name) or _SUPERSEDED_COVER.search(cover):
        return ApprovalDecision(
            status="superseded",
            is_approved=False,
            move_to_quarantine=True,
            reason="سند ملغی‌شده یا کنار گذاشته‌شده است",
            evidence="superseded_marker",
        )
    if _DRAFT.search(name) or _DRAFT.search(cover):
        return ApprovalDecision(
            status="draft",
            is_approved=False,
            move_to_quarantine=True,
            reason="سند پیش‌نویس است و استاندارد مصوب نیست",
            evidence="draft_marker",
        )
    if _NON_STANDARD_NAME.search(name):
        return ApprovalDecision(
            status="non_standard",
            is_approved=False,
            move_to_quarantine=True,
            reason="نام فایل نشان می‌دهد سند استاندارد مصوب نیست (نظرات، مقدمه، یا ساختار کلی)",
            evidence="filename_non_standard",
        )
    if len(body.strip()) < 80:
        return ApprovalDecision(
            status="unreadable",
            is_approved=False,
            move_to_quarantine=False,
            reason="متن قابل استخراج نیست؛ فایل در پوشه خام باقی ماند",
            evidence="unreadable",
        )
    if _MOSAVAB.search(name) or _MOSAVAB.search(body[:8000]):
        return ApprovalDecision(
            status="approved",
            is_approved=True,
            move_to_quarantine=False,
            reason="عبارت مصوب در عنوان یا ابتدای سند دیده شد",
            evidence="explicit_mosavab",
        )
    numbered = _NUMBERED.search(body[:4000]) or _NUMBERED.search(name)
    looks_like_standard = numbered or (_THIS_STANDARD.search(body[:4000]) and bool(category))
    if looks_like_standard and category:
        return ApprovalDecision(
            status="approved",
            is_approved=True,
            move_to_quarantine=False,
            reason="استاندارد شماره‌دار بدون نشانه پیش‌نویس یا لغو؛ مصوب استنباط شد و در بازبینی علامت می‌خورد",
            evidence="numbered_standard",
        )
    if _FRAMEWORK.search(name) or _FRAMEWORK.search(body[:4000]):
        return ApprovalDecision(
            status="approved",
            is_approved=True,
            move_to_quarantine=False,
            reason="چارچوب مفهومی یا مفاهیم نظری است و بخش‌بندی آن برای بازیابی کافی است",
            evidence="conceptual_framework",
        )
    return ApprovalDecision(
        status="non_standard",
        is_approved=False,
        move_to_quarantine=True,
        reason="سند به‌عنوان استاندارد مصوب شناسایی نشد",
        evidence="not_a_standard",
    )
