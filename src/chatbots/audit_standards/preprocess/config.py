"""Paths, category names, and review-row shape for the standards pipeline."""

from __future__ import annotations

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


DEFAULT_DATA_PATHS: dict[str, str] = {
    "raw": "data/audit-standards/01_raw_docs",
    "quarantine": "data/audit-standards/02_quarantine",
    "staging": "data/audit-standards/03_staging_md",
    "ready": "data/audit-standards/04_ready_for_ragflow",
    "dataset_a": "data/audit-standards/04_ready_for_ragflow/dataset_a_scope",
    "dataset_b": "data/audit-standards/04_ready_for_ragflow/dataset_b_full",
    "work": "data/audit-standards/.work/docx",
    "manifest_csv": "data/audit-standards/review_manifest.csv",
    "manifest_json": "data/audit-standards/review_manifest.json",
    "rejection_log": "data/audit-standards/02_quarantine/rejection_log.jsonl",
}


class Settings(BaseModel):
    root: Path
    data_paths: dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_DATA_PATHS))

    model_config = {"arbitrary_types_allowed": True}

    def _rel(self, key: str) -> Path:
        return self.root / self.data_paths.get(key, DEFAULT_DATA_PATHS[key])

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def raw_dir(self) -> Path:
        return self._rel("raw")

    @property
    def quarantine_dir(self) -> Path:
        return self._rel("quarantine")

    @property
    def staging_dir(self) -> Path:
        return self._rel("staging")

    @property
    def ready_dir(self) -> Path:
        return self._rel("ready")

    @property
    def dataset_a_dir(self) -> Path:
        return self._rel("dataset_a")

    @property
    def dataset_b_dir(self) -> Path:
        return self._rel("dataset_b")

    @property
    def work_dir(self) -> Path:
        return self._rel("work")

    @property
    def manifest_csv(self) -> Path:
        return self._rel("manifest_csv")

    @property
    def manifest_json(self) -> Path:
        return self._rel("manifest_json")

    @property
    def rejection_log(self) -> Path:
        return self._rel("rejection_log")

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
    """Project root. Kept here so preprocessing callers do not import the API package."""
    from shared.paths import find_root as shared_find_root

    return shared_find_root()


def load_settings() -> Settings:
    from chatbots.audit_standards.manifest import load_manifest

    manifest = load_manifest()
    return Settings(root=find_root(), data_paths=dict(manifest.data_paths))


def load_project_env(path: Path | None = None) -> None:
    from shared.paths import load_project_env as shared_load_project_env

    shared_load_project_env(path)
