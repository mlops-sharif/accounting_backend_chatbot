"""Command line for conversion, review, export, and RAGFlow upload."""

from __future__ import annotations

import csv
import json
import shutil
import traceback
from datetime import datetime, timezone
from pathlib import Path

import typer
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.table import Table

from chatbots.audit_standards.preprocess.config import CSV_COLUMNS, ReviewRow, load_project_env, load_settings
from chatbots.audit_standards.preprocess.doc_to_docx import convert_doc_to_docx
from chatbots.audit_standards.preprocess.filter_approved import classify_document, detect_category
from chatbots.audit_standards.preprocess.md_converter import convert_docx, load_docx_blocks
from chatbots.audit_standards.retrieval import ask
from shared.data_sync import sync_ready_datasets
from shared.keyword_sync import sync_keyword_index
from shared.ragflow_client import RagflowError
from chatbots.audit_standards.preprocess.validator import export_approved, lint_markdown, summarize_markdown

load_project_env()

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Prepare audit.org.ir standards for RAGFlow v1.0.0.",
)
console = Console()


def _discover(raw_dir: Path) -> list[Path]:
    found: list[Path] = []
    if not raw_dir.exists():
        return found
    for path in sorted(raw_dir.rglob("*")):
        if not path.is_file() or path.name.startswith("~$"):
            continue
        if path.suffix.lower() in {".doc", ".docx"}:
            found.append(path)
    return found


def _write_manifest(csv_path: Path, json_path: Path, rows: list[ReviewRow]) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(CSV_COLUMNS))
        writer.writeheader()
        for row in rows:
            writer.writerow(row.csv_dict())
    json_path.write_text(
        json.dumps([row.model_dump() for row in rows], ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )


def _append_rejection(log_path: Path, record: dict) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _historical_rows(log_path: Path, seen_sources: set[str]) -> list[ReviewRow]:
    if not log_path.is_file():
        return []
    latest: dict[str, dict] = {}
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        latest[item["source"]] = item
    rows: list[ReviewRow] = []
    for source, item in sorted(latest.items()):
        if source in seen_sources:
            continue
        rows.append(
            ReviewRow(
                filename=source,
                standard_title=item.get("standard_title") or "",
                category=item.get("category") or "",
                is_approved_standard=False,
                review_status="quarantined",
                approval_reason=item.get("reason") or "",
                quarantine_path=item.get("dest") or "",
            )
        )
    return rows


def _print_rows(rows: list[ReviewRow]) -> None:
    table = Table(title="Review manifest")
    for column in ("filename", "category", "approved", "clauses", "gaps", "status"):
        table.add_column(column)
    for row in rows:
        table.add_row(
            row.filename,
            row.category,
            "yes" if row.is_approved_standard else "no",
            str(row.total_clauses_detected),
            row.sequence_gaps,
            row.review_status,
        )
    console.print(table)


def _review_status(
    has_scope: bool, gaps: str, complex_tables: bool, evidence: str
) -> str:
    if not has_scope or gaps or complex_tables or evidence != "explicit_mosavab":
        return "needs_review"
    return "ok"


@app.command()
def convert(
    force: bool = typer.Option(
        False,
        "--force",
        help="Overwrite Markdown that is already in this chatbot's staging directory.",
    ),
    limit: int = typer.Option(
        0, "--limit", help="Convert at most this many raw files. 0 means all."
    ),
) -> None:
    """Convert raw .doc/.docx files into staging Markdown and a review manifest."""
    settings = load_settings()
    settings.ensure_dirs()
    sources = _discover(settings.raw_dir)
    if limit > 0:
        sources = sources[:limit]
    rows: list[ReviewRow] = []
    seen: set[str] = set()
    used_ids: set[str] = set(
        Path(value).stem for value in _load_source_map(settings).values()
    )
    source_map = _load_source_map(settings)
    if not sources:
        console.print(f"[yellow]No .doc or .docx files in {settings.raw_dir}[/yellow]")
    with Progress(
        SpinnerColumn(),
        TextColumn("{task.description}"),
        console=console,
        transient=True,
    ) as progress:
        task = progress.add_task("converting", total=len(sources))
        for source in sources:
            relative = source.relative_to(settings.raw_dir).as_posix()
            seen.add(relative)
            progress.update(task, description=relative)
            try:
                rows.append(
                    _convert_one(
                        settings,
                        source,
                        relative,
                        force=force,
                        used_ids=used_ids,
                        source_map=source_map,
                    )
                )
            except Exception as exc:  # noqa: BLE001 — one bad file must not stop the corpus
                rows.append(
                    ReviewRow(
                        filename=relative,
                        review_status="error",
                        error=f"{exc}",
                        approval_reason=traceback.format_exc(limit=1).strip(),
                    )
                )
            progress.advance(task)
    _save_source_map(settings, source_map)
    rows.extend(_historical_rows(settings.rejection_log, seen))
    _write_manifest(settings.manifest_csv, settings.manifest_json, rows)
    _print_rows(rows)
    errors = sum(1 for row in rows if row.review_status == "error")
    console.print(f"Wrote {settings.manifest_csv}")
    if errors:
        raise typer.Exit(code=1)


def _convert_one(
    settings,
    source: Path,
    relative: str,
    *,
    force: bool,
    used_ids: set[str],
    source_map: dict[str, str],
) -> ReviewRow:
    docx_path = source
    if source.suffix.lower() == ".doc":
        output_dir = settings.work_dir / Path(relative).parent
        docx_path = convert_doc_to_docx(source, output_dir)
    _blocks, plain = load_docx_blocks(docx_path)
    folder = Path(relative).parts[0] if len(Path(relative).parts) > 1 else ""
    category = detect_category(plain, folder, source.name)
    decision = classify_document(source.name, plain, category)
    if not decision.is_approved:
        dest_text = ""
        if decision.move_to_quarantine:
            destination = (
                settings.quarantine_dir / decision.quarantine_bucket / relative
            )
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                destination = destination.with_name(
                    f"{destination.stem}__dup{destination.suffix}"
                )
            shutil.move(str(source), destination)
            dest_text = destination.relative_to(settings.root).as_posix()
            _append_rejection(
                settings.rejection_log,
                {
                    "source": relative,
                    "dest": dest_text,
                    "status": decision.status,
                    "reason": decision.reason,
                    "category": category,
                    "at": datetime.now(timezone.utc).isoformat(),
                },
            )
        return ReviewRow(
            filename=relative,
            category=category,
            is_approved_standard=False,
            review_status="quarantined" if decision.move_to_quarantine else "error",
            approval_reason=decision.reason,
            approval_evidence=decision.evidence,
            quarantine_path=dest_text,
        )
    if force:
        previous = source_map.get(relative)
        if previous:
            used_ids.discard(previous)
    existing = _existing_staging(settings, relative)
    if existing and not force:
        row = summarize_markdown(existing)
        row.filename = relative
        row.output_markdown = existing.relative_to(settings.root).as_posix()
        row.approval_reason = "staging file kept; pass --force to reconvert"
        return row
    converted = convert_docx(
        docx_path,
        source_name=relative,
        category=category,
        approval_evidence=decision.evidence,
        plain_text=plain,
        used_ids=used_ids,
    )
    markdown_path = settings.staging_dir / f"{converted.standard_id}.md"
    meta_path = settings.staging_dir / f"{converted.standard_id}.meta.json"
    markdown_path.write_text(converted.markdown, encoding="utf-8")
    meta_path.write_text(
        json.dumps(converted.meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    source_map[relative] = converted.standard_id
    return ReviewRow(
        filename=relative,
        standard_title=converted.standard_title,
        category=category,
        is_approved_standard=True,
        has_hadaf_and_damaneh=converted.has_hadaf_and_damaneh,
        total_clauses_detected=converted.total_clauses,
        sequence_gaps=converted.sequence_gaps,
        cross_refs_count=converted.cross_refs_count,
        review_status=_review_status(
            converted.has_hadaf_and_damaneh,
            converted.sequence_gaps,
            converted.complex_tables,
            decision.evidence,
        ),
        approval_reason=decision.reason,
        approval_evidence=decision.evidence,
        complex_tables=converted.complex_tables,
        output_markdown=markdown_path.relative_to(settings.root).as_posix(),
        standard_id=converted.standard_id,
    )


def _source_map_path(settings) -> Path:
    return settings.work_dir / "source_map.json"


def _load_source_map(settings) -> dict[str, str]:
    path = _source_map_path(settings)
    if not path.is_file():
        return {}
    loaded = json.loads(path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}


def _save_source_map(settings, mapping: dict[str, str]) -> None:
    path = _source_map_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(mapping, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _existing_staging(settings, relative: str) -> Path | None:
    standard_id = _load_source_map(settings).get(relative)
    if not standard_id:
        return None
    markdown = settings.staging_dir / f"{standard_id}.md"
    return markdown if markdown.is_file() else None


@app.command()
def validate() -> None:
    """Lint every Markdown file in this chatbot's staging directory."""
    settings = load_settings()
    files = sorted(settings.staging_dir.glob("*.md"))
    if not files:
        console.print("[yellow]No staging Markdown files to validate.[/yellow]")
        raise typer.Exit(code=1)
    failures = 0
    rows: list[ReviewRow] = []
    for path in files:
        lint = lint_markdown(path.read_text(encoding="utf-8"))
        row = summarize_markdown(path)
        rows.append(row)
        if not lint.ok:
            failures += 1
            console.print(f"[red]{path.name}[/red]: {'; '.join(lint.errors)}")
        elif lint.warnings:
            console.print(f"[yellow]{path.name}[/yellow]: {'; '.join(lint.warnings)}")
    _print_rows(rows)
    if failures:
        raise typer.Exit(code=1)


@app.command("export-approved")
def export_approved_cmd() -> None:
    """Validate staging Markdown and write the two RAGFlow-ready datasets."""
    settings = load_settings()
    rows, failures = export_approved(settings)
    _print_rows(rows)
    exported = sum(1 for row in rows if row.review_status.startswith("exported"))
    console.print(
        f"Exported {exported} standards to {settings.dataset_a_dir} and {settings.dataset_b_dir}."
    )
    if failures:
        console.print(
            f"[red]{failures} file(s) failed validation and were not exported.[/red]"
        )
        raise typer.Exit(code=1)


@app.command("sync-ragflow")
def sync_ragflow(
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Print the upload plan without calling RAGFlow."
    ),
    only: str = typer.Option(
        "",
        "--only",
        help="Comma-separated standard ids to upload, for example acc-5,acc-10,acc-24.",
    ),
) -> None:
    """Upload this chatbot's ready Markdown to RAGFlow v1.0.0 and queue parsing."""
    settings = load_settings()
    selected = {item.strip() for item in only.split(",") if item.strip()} or None
    try:
        messages = sync_ready_datasets(settings, dry_run=dry_run, only=selected)
    except RagflowError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    for message in messages:
        console.print(message)


@app.command("sync-keywords")
def sync_keywords(
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Count parsed RAGFlow chunks without writing to Elasticsearch."
    ),
    only: str = typer.Option(
        "",
        "--only",
        help="Comma-separated standard ids to index, for example acc-5,acc-10.",
    ),
) -> None:
    """Copy parsed RAGFlow chunks into the Persian BM25 index."""
    selected = {item.strip() for item in only.split(",") if item.strip()} or None
    try:
        messages = sync_keyword_index(dry_run=dry_run, only=selected)
    except RagflowError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    for message in messages:
        console.print(message)


@app.command("ask")
def ask_question(
    question: str = typer.Argument(
        ..., help="Question to route through the scope dataset and then the full text."
    ),
    scope_top: int | None = typer.Option(
        None,
        "--scope-top",
        help="Override the chatbot retrieval_scope.yaml page_size.",
    ),
    clause_top: int | None = typer.Option(
        None,
        "--clause-top",
        help="Override the chatbot retrieval_full.yaml page_size.",
    ),
) -> None:
    """Search both datasets from this chatbot's YAML configs, then answer with its answer agent."""
    try:
        result = ask(question, scope_top=scope_top, clause_top=clause_top)
    except RagflowError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    console.print(json.dumps(result, ensure_ascii=False, indent=2))


@app.command("import-qa")
def import_qa(
    path: Path = typer.Argument(
        ...,
        exists=True,
        dir_okay=False,
        readable=True,
        help="Path to qa.json (array of {document_name, qa_pairs}).",
    ),
    merge: bool = typer.Option(
        False,
        "--merge",
        help="Keep existing questions for those documents that are missing from the file.",
    ),
) -> None:
    """Load QA pairs into PostgreSQL for admin document evaluation runs."""
    from shared.db import SessionLocal
    from shared.qa.import_bank import import_qa_bank

    try:
        with SessionLocal() as session:
            summary = import_qa_bank(session, path, replace_documents=not merge)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    console.print(
        f"documents={summary['documents']} questions={summary['questions']} "
        f"inserted={summary['inserted']} updated={summary['updated']} deleted={summary['deleted']}"
    )
