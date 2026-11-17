"""Lint staging Markdown and split approved files into the two RAGFlow datasets."""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from chatbots.audit_standards.preprocess.config import APPROVED_STATUS, REFERENCES_RELATION, SCOPE_HEADING, ReviewRow, Settings
from chatbots.audit_standards.preprocess.md_converter import annotate_cited_gaps, routing_text_is_sufficient, sequence_gaps
from chatbots.audit_standards.preprocess.persian_normalizer import canonical_heading, digits_to_ascii, normalize
from chatbots.audit_standards.preprocess.ref_extractor import LETTER_TOKEN, extract_cross_refs

_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.DOTALL)
_H1 = re.compile(r"^# .+", re.MULTILINE)
_CLAUSE = re.compile(
    rf"^### (?:بند\s+([0-9۰-۹]+)(?:\s*\(({LETTER_TOKEN})\))?|ت\s+([0-9۰-۹]+))\s*$",
    re.MULTILINE,
)
_H2_SPLIT = re.compile(r"(?m)^## ")
_TAG = re.compile(r"^>\s*\*\*ارجاعات درون‌متنی:\*\*\s*(.+)$", re.MULTILINE)
_TAG_LABEL = re.compile(r"\[((?:بند|ت) [^\]]+)\]")


@dataclass
class LintResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    frontmatter: dict = field(default_factory=dict)
    title: str = ""
    clause_count: int = 0
    sequence_gaps: str = ""
    cross_refs_count: int = 0
    has_hadaf_and_damaneh: bool = False

    @property
    def ok(self) -> bool:
        return not self.errors


def _split_frontmatter(text: str) -> tuple[dict, str]:
    match = _FRONTMATTER.match(text)
    if not match:
        return {}, text
    loaded = yaml.safe_load(match.group(1)) or {}
    if not isinstance(loaded, dict):
        return {}, text
    return loaded, match.group(2)


def lint_markdown(text: str) -> LintResult:
    result = LintResult()
    frontmatter, body = _split_frontmatter(text)
    result.frontmatter = frontmatter
    if not frontmatter:
        result.errors.append("YAML frontmatter is missing")
    elif frontmatter.get("approval_status") != APPROVED_STATUS:
        result.errors.append("approval_status must be مصوب")
    for key in ("standard_id", "standard_number", "category", "approval_status", "effective_date"):
        if key not in frontmatter:
            result.errors.append(f"frontmatter field {key} is missing")
    h1 = _H1.search(body)
    if not h1:
        result.errors.append("level-1 title (# ...) is missing")
    else:
        result.title = h1.group(0)[2:].strip()
    opening = [
        title
        for title, content in _iter_h2(body)
        if _is_routing_heading(title) and not _is_placeholder_section(content)
    ]
    if not opening:
        # Laws/bylaws often open with «فصل اول» / «متن آیین‌نامه» instead of هدف و دامنه.
        opening = [
            title
            for title, content in _iter_h2(body)
            if not _is_placeholder_section(content)
        ][:1]
    if not opening:
        result.errors.append("opening section is missing (مقدمه، هدف، دامنه کاربرد، or کلیات)")
    clauses = list(_CLAUSE.finditer(body))
    band_clauses = [match for match in clauses if match.group(1)]
    result.clause_count = len(band_clauses)
    numbers = [int(digits_to_ascii(match.group(1))) for match in band_clauses]
    result.sequence_gaps = annotate_cited_gaps(sequence_gaps(numbers), extract_cross_refs(body))
    if result.sequence_gaps:
        result.warnings.append(f"clause sequence gaps: {result.sequence_gaps}")
    scope_text = _routing_text(body)
    result.has_hadaf_and_damaneh = routing_text_is_sufficient(scope_text, str(frontmatter.get("category") or ""))
    if not result.has_hadaf_and_damaneh:
        result.warnings.append("opening section is missing هدف، مقدمه، کلیات، or دامنه کاربرد")
    result.cross_refs_count = len(_TAG_LABEL.findall(body))
    return result


def _section_body(body: str, heading: str) -> str | None:
    for title, content in _iter_h2(body):
        if title == heading:
            return content
    return None


def _iter_h2(body: str) -> list[tuple[str, str]]:
    parts = _H2_SPLIT.split(body)
    sections: list[tuple[str, str]] = []
    for part in parts[1:]:
        lines = part.splitlines()
        if not lines:
            continue
        title = lines[0].strip()
        content = "\n".join(lines[1:]).strip()
        sections.append((title, content))
    return sections


def _is_definition(title: str) -> bool:
    canon = canonical_heading(title)
    return canon in {"تعاریف", "اصطلاحات تعریف شده"} or (
        canon.startswith("اصطلاحات تعریف") and "رک" not in canon
    )


def _is_routing_heading(title: str) -> bool:
    canon = canonical_heading(title)
    if canon in {SCOPE_HEADING, "مقدمه", "کلیات", "هدف", "دستیابی به هدف", "دامنه کاربرد"}:
        return True
    if canon.startswith("دامنه") or canon.startswith("هدف"):
        return True
    # Chapter-style openings in laws and تأمین اجتماعی bylaws.
    if "کلیات" in canon or "مقدمه" in canon:
        return True
    if canon.startswith(("متن ", "مواد ")):
        return True
    return False


def _is_placeholder_section(content: str) -> bool:
    cleaned = re.sub(r"<!--.*?-->", "", content, flags=re.DOTALL).strip()
    return "MISSING:" in content and not cleaned


def _routing_text(body: str) -> str:
    parts: list[str] = []
    for title, content in _iter_h2(body):
        if _is_routing_heading(title):
            parts.append(title)
            parts.append(content)
    return "\n".join(parts)


def split_scope_markdown(text: str) -> str:
    """Keep the title, the scope section, and تعریف sections for stage-1 routing."""
    frontmatter, body = _split_frontmatter(text)
    frontmatter = dict(frontmatter)
    frontmatter["dataset_role"] = "scope"
    yaml_text = yaml.safe_dump(frontmatter, allow_unicode=True, sort_keys=False).strip()
    h1_match = _H1.search(body)
    h1 = h1_match.group(0) if h1_match else "# استاندارد (مصوب)"
    chunks = [f"---\n{yaml_text}\n---", "", h1, ""]
    passed_opening = False
    added_routing = False
    first_section: tuple[str, str] | None = None
    for title, content in _iter_h2(body):
        if _is_placeholder_section(content):
            continue
        if first_section is None:
            first_section = (title, content)
        if _is_definition(title):
            chunks.extend([f"## {title}", "", content, ""])
            continue
        if not passed_opening and _is_routing_heading(title):
            chunks.extend([f"## {title}", "", content, ""])
            added_routing = True
            continue
        passed_opening = True
    if not added_routing and first_section is not None and not _is_definition(first_section[0]):
        title, content = first_section
        # Insert after the H1 block (chunks[0]=yaml, 1="", 2=h1, 3="").
        insert_at = 4
        chunks[insert_at:insert_at] = [f"## {title}", "", content, ""]
    return "\n".join(chunks).rstrip() + "\n"


def meta_from_markdown(text: str, lint: LintResult) -> dict:
    clauses = []
    edges = []
    body = _split_frontmatter(text)[1]
    current_id = None
    current_lines: list[str] = []

    def flush() -> None:
        nonlocal current_id, current_lines
        if current_id is None:
            return
        block = "\n".join(current_lines)
        tagged = _TAG_LABEL.findall(block)
        body_only = _TAG.sub("", block)
        detected = extract_cross_refs(body_only)
        labels: list[str] = []
        for label in [*tagged, *detected]:
            label = normalize(label)
            if label != current_id and label not in labels:
                labels.append(label)
        clauses.append({"clause_id": current_id, "cross_refs": labels})
        for label in labels:
            edges.append({"source": current_id, "target": label, "relation": REFERENCES_RELATION})
        current_lines = []

    for line in body.splitlines():
        match = _CLAUSE.match(line)
        if match:
            flush()
            current_id = match.group(0).removeprefix("### ").strip()
            continue
        if current_id is not None:
            current_lines.append(line)
    flush()
    frontmatter = dict(lint.frontmatter)
    frontmatter.update(
        {
            "standard_title": lint.title,
            "has_hadaf_and_damaneh": lint.has_hadaf_and_damaneh,
            "sequence_gaps": lint.sequence_gaps,
            "clauses": clauses,
            "edges": edges,
        }
    )
    return frontmatter


def summarize_markdown(path: Path) -> ReviewRow:
    text = path.read_text(encoding="utf-8")
    lint = lint_markdown(text)
    frontmatter = lint.frontmatter
    evidence = str(frontmatter.get("approval_evidence") or "")
    if not lint.ok:
        status = "invalid"
    elif lint.warnings or (evidence and evidence != "explicit_mosavab"):
        status = "needs_review"
    else:
        status = "ok"
    return ReviewRow(
        filename=str(path.name),
        standard_title=lint.title or str(frontmatter.get("standard_title") or ""),
        category=str(frontmatter.get("category") or ""),
        is_approved_standard=frontmatter.get("approval_status") == APPROVED_STATUS and lint.ok,
        has_hadaf_and_damaneh=lint.has_hadaf_and_damaneh,
        total_clauses_detected=lint.clause_count,
        sequence_gaps=lint.sequence_gaps,
        cross_refs_count=lint.cross_refs_count,
        review_status=status,
        standard_id=str(frontmatter.get("standard_id") or path.stem),
        approval_evidence=str(frontmatter.get("approval_evidence") or ""),
        error="; ".join(lint.errors),
    )


def _clear_export_dir(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for child in directory.iterdir():
        if child.name == ".gitkeep":
            continue
        if child.is_file():
            child.unlink()
        elif child.is_dir():
            shutil.rmtree(child)


def export_approved(settings: Settings) -> tuple[list[ReviewRow], int]:
    """Validate staging Markdown and write dataset A and dataset B."""
    settings.ensure_dirs()
    _clear_export_dir(settings.dataset_a_dir)
    _clear_export_dir(settings.dataset_b_dir)
    rows: list[ReviewRow] = []
    failures = 0
    used_ids: set[str] = set()
    files = sorted(settings.staging_dir.glob("*.md"))
    for path in files:
        text = path.read_text(encoding="utf-8")
        lint = lint_markdown(text)
        frontmatter = lint.frontmatter
        row = ReviewRow(
            filename=path.name,
            standard_title=lint.title,
            category=str(frontmatter.get("category") or ""),
            is_approved_standard=bool(lint.ok and frontmatter.get("approval_status") == APPROVED_STATUS),
            has_hadaf_and_damaneh=lint.has_hadaf_and_damaneh,
            total_clauses_detected=lint.clause_count,
            sequence_gaps=lint.sequence_gaps,
            cross_refs_count=lint.cross_refs_count,
            standard_id=str(frontmatter.get("standard_id") or path.stem),
            approval_evidence=str(frontmatter.get("approval_evidence") or ""),
        )
        if not lint.ok:
            failures += 1
            row.review_status = "invalid"
            row.error = "; ".join(lint.errors)
            rows.append(row)
            continue
        standard_id = str(frontmatter.get("standard_id") or path.stem)
        while standard_id in used_ids:
            standard_id = f"{standard_id}-{path.stem}"
        used_ids.add(standard_id)
        row.standard_id = standard_id
        scope_path = settings.dataset_a_dir / f"{standard_id}.md"
        full_path = settings.dataset_b_dir / f"{standard_id}.md"
        meta_path = settings.dataset_b_dir / f"{standard_id}.meta.json"
        scope_path.write_text(split_scope_markdown(text), encoding="utf-8")
        full_path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
        meta_path.write_text(
            json.dumps(meta_from_markdown(text, lint), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        row.review_status = "exported_with_warnings" if lint.warnings else "exported"
        row.output_markdown = str(full_path.relative_to(settings.root))
        if lint.warnings:
            row.error = "; ".join(lint.warnings)
        rows.append(row)
    _write_export_report(settings, rows)
    return rows, failures


def _write_export_report(settings: Settings, rows: list[ReviewRow]) -> None:
    payload = [row.model_dump() for row in rows]
    report = settings.ready_dir / "export_report.json"
    report.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
