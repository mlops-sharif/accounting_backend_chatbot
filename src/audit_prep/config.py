"""Paths, category names, and review-row shape for the standards pipeline."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field

ACCOUNTING = "استانداردهای حسابداری"
PUBLIC = "استانداردهای حسابداری بخش عمومی"
SUSTAINABILITY = "استانداردهای افشای پایداری"
OPERATIONAL_AUDIT = "استانداردهای حسابرسی عملیاتی"
ETHICS = "آیین رفتار حرفه ای مصوب"
PROCESS = "فرآیند تدوین استانداردها"
AUDIT = "استانداردهای حسابرسی"

CATEGORIES: tuple[str, ...] = (
    ACCOUNTING,
    PUBLIC,
    SUSTAINABILITY,
    OPERATIONAL_AUDIT,
    ETHICS,
    PROCESS,
    AUDIT,
)

CATEGORY_PREFIX: dict[str, str] = {
    ACCOUNTING: "acc",
    PUBLIC: "psa",
    SUSTAINABILITY: "sus",
    OPERATIONAL_AUDIT: "opa",
    ETHICS: "eth",
    PROCESS: "prc",
    AUDIT: "aud",
}

CATEGORY_KIND: dict[str, str] = {
    ACCOUNTING: "استاندارد حسابداری",
    PUBLIC: "استاندارد حسابداری بخش عمومی",
    SUSTAINABILITY: "استاندارد افشای پایداری",
    OPERATIONAL_AUDIT: "استاندارد حسابرسی عملیاتی",
    ETHICS: "آیین رفتار حرفه ای",
    PROCESS: "فرآیند تدوین استانداردها",
    AUDIT: "استاندارد حسابرسی",
}

FOLDER_CATEGORY: dict[str, str] = {
    "accounting standard": ACCOUNTING,
    "accounting standard pub": PUBLIC,
    "accounting standards": ACCOUNTING,
    "auditoria": AUDIT,
    "audit": AUDIT,
    "sustainability disclosure standards": SUSTAINABILITY,
    "sustainability": SUSTAINABILITY,
    ACCOUNTING: ACCOUNTING,
    PUBLIC: PUBLIC,
    SUSTAINABILITY: SUSTAINABILITY,
    OPERATIONAL_AUDIT: OPERATIONAL_AUDIT,
    ETHICS: ETHICS,
    PROCESS: PROCESS,
    AUDIT: AUDIT,
}

SCOPE_HEADING = "هدف و دامنه کاربرد"
APPROVED_STATUS = "مصوب"
REFERENCES_RELATION = "REFERENCES_CLAUSE"

CSV_COLUMNS: tuple[str, ...] = (
    "filename",
    "standard_title",
    "category",
    "is_approved_standard",
    "has_hadaf_and_damaneh",
    "total_clauses_detected",
    "sequence_gaps",
    "cross_refs_count",
    "review_status",
)


class Settings(BaseModel):
    root: Path

    model_config = {"arbitrary_types_allowed": True}

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "01_raw_docs"

    @property
    def quarantine_dir(self) -> Path:
        return self.data_dir / "02_quarantine"

    @property
    def staging_dir(self) -> Path:
        return self.data_dir / "03_staging_md"

    @property
    def ready_dir(self) -> Path:
        return self.data_dir / "04_ready_for_ragflow"

    @property
    def dataset_a_dir(self) -> Path:
        return self.ready_dir / "dataset_a_scope"

    @property
    def dataset_b_dir(self) -> Path:
        return self.ready_dir / "dataset_b_full"

    @property
    def work_dir(self) -> Path:
        return self.data_dir / ".work" / "docx"

    @property
    def manifest_csv(self) -> Path:
        return self.data_dir / "review_manifest.csv"

    @property
    def manifest_json(self) -> Path:
        return self.data_dir / "review_manifest.json"

    @property
    def rejection_log(self) -> Path:
        return self.quarantine_dir / "rejection_log.jsonl"

    def ensure_dirs(self) -> None:
        for path in (
            self.raw_dir,
            self.quarantine_dir,
            self.staging_dir,
            self.dataset_a_dir,
            self.dataset_b_dir,
            self.work_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


class ReviewRow(BaseModel):
    filename: str
    standard_title: str = ""
    category: str = ""
    is_approved_standard: bool = False
    has_hadaf_and_damaneh: bool = False
    total_clauses_detected: int = 0
    sequence_gaps: str = ""
    cross_refs_count: int = 0
    review_status: str = ""
    approval_reason: str = ""
    approval_evidence: str = ""
    complex_tables: bool = False
    output_markdown: str = ""
    quarantine_path: str = ""
    standard_id: str = ""
    error: str = ""

    def csv_dict(self) -> dict[str, str]:
        return {
            "filename": self.filename,
            "standard_title": self.standard_title,
            "category": self.category,
            "is_approved_standard": "true" if self.is_approved_standard else "false",
            "has_hadaf_and_damaneh": "true" if self.has_hadaf_and_damaneh else "false",
            "total_clauses_detected": str(self.total_clauses_detected),
            "sequence_gaps": self.sequence_gaps,
            "cross_refs_count": str(self.cross_refs_count),
            "review_status": self.review_status,
        }


class ClauseRecord(BaseModel):
    clause_id: str
    cross_refs: list[str] = Field(default_factory=list)


class GraphEdge(BaseModel):
    source: str
    target: str
    relation: str = REFERENCES_RELATION


def find_root() -> Path:
    env = os.environ.get("AUDIT_PREP_ROOT")
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve()
    for candidate in (here.parent, *here.parents):
        if (candidate / "pyproject.toml").is_file() and (candidate / "src" / "audit_prep").is_dir():
            return candidate
    return Path.cwd().resolve()


def load_settings() -> Settings:
    return Settings(root=find_root())


def load_project_env(path: Path | None = None) -> None:
    """Load the project ``.env`` without overriding variables already set in the shell."""
    env_file = path or (find_root() / ".env")
    if not env_file.is_file():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)
