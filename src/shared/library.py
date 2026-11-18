"""Add and remove markdown in datasets that already exist in RAGFlow.

Files are checked by the selected standard, stored under that standard's library
folder, uploaded for parsing, then copied into the Persian keyword index.
Dataset creation and parser settings stay in the RAGFlow UI.
"""

from __future__ import annotations

import importlib
import json
import os
import time
from collections.abc import Callable
from pathlib import Path

from chatbots.audit_standards.manifest import ChatbotManifest
from shared.data_sync import _meta_fields
from shared.keyword_index import KeywordIndex, keyword_index_from_env
from shared.keyword_sync import _rows
from shared.paths import find_root
from shared.ragflow_client import RagflowClient, RagflowError
from shared.registry import RegisteredChatbot, discover_chatbots, get_chatbot

_POLL_TIMEOUT_SECONDS = 900
_POLL_INTERVAL_SECONDS = 3
_NOTES: dict[tuple[str, str], str] = {}
_RUN = {
    "0": "unstart",
    "unstart": "unstart",
    "1": "running",
    "running": "running",
    "2": "cancel",
    "cancel": "cancel",
    "3": "done",
    "done": "done",
    "4": "fail",
    "fail": "fail",
}


class LibraryError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def list_standards() -> list[dict]:
    """Chatbots an admin can select. ``checker`` is false until that package can validate uploads."""
    rows = []
    for item in discover_chatbots():
        rows.append(
            {
                "id": item.manifest.id,
                "slug": item.manifest.slug,
                "display_name": item.manifest.display_name,
                "checker": load_checker(item.package) is not None,
            }
        )
    return rows


def load_checker(package: str):
    try:
        module = importlib.import_module(f"chatbots.{package}.library")
    except ModuleNotFoundError:
        return None
    validate = getattr(module, "validate_markdown", None)
    if not callable(validate):
        return None
    return validate


def list_ragflow_datasets(client: RagflowClient) -> list[dict]:
    return [_dataset_summary(item) for item in client.list_datasets() if item.get("id")]


def list_library_documents(
    dataset_id: str,
    *,
    client: RagflowClient,
    index: KeywordIndex | None,
    root: Path | None = None,
) -> dict:
    dataset = _require_dataset(client, dataset_id)
    documents = client.list_documents(dataset_id)
    counts: dict[str, int] = {}
    elastic_error = ""
    if index is None:
        elastic_error = "Set ELASTICSEARCH_URL to the Persian BM25 Elasticsearch."
    else:
        try:
            counts = index.chunk_counts(dataset["name"])
        except RagflowError as exc:
            elastic_error = str(exc)
    local = _local_stems(dataset["name"], root or find_root())
    rows = [
        _document_row(document, dataset_id, counts, local, elastic_error=bool(elastic_error))
        for document in documents
    ]
    return {**dataset, "elastic_error": elastic_error, "documents": rows}


def prepare_markdown(chatbot_id: str, text: str) -> tuple[RegisteredChatbot, dict, str]:
    """Reject a file before any dataset call when the selected standard does not accept it."""
    item, checker = _resolve_standard(chatbot_id)
    meta, errors = checker(text)
    if errors or not isinstance(meta, dict):
        raise LibraryError("; ".join(errors or ["Markdown was rejected"]))
    standard_key = safe_segment(str(meta.get("standard_id") or ""), label="standard_id")
    return item, meta, standard_key


def upload_library_document(
    dataset_id: str,
    chatbot_id: str,
    text: str,
    *,
    client: RagflowClient,
    index: KeywordIndex | None,
    root: Path | None = None,
) -> dict:
    """Validate, write the sidecar, upload into the selected dataset, and queue parsing.

    A document already stored under the same standard id is removed after the new
    upload succeeds, so a second add replaces it instead of duplicating it.
    """
    item, meta, standard_key = prepare_markdown(chatbot_id, text)
    dataset = _require_dataset(client, dataset_id)
    folder = _folder_name(dataset["name"])
    if folder is None:
        raise LibraryError("Dataset name cannot be used as a folder")
    project_root = root or find_root()
    previous = [
        document
        for document in client.list_documents(dataset_id)
        if _same_standard(document, standard_key)
    ]
    directory = library_directory(item.manifest, folder, root=project_root)
    directory.mkdir(parents=True, exist_ok=True)
    md_path = directory / f"{standard_key}.md"
    meta_path = directory / f"{standard_key}.meta.json"
    previous_md = md_path.read_text(encoding="utf-8") if md_path.is_file() else None
    previous_meta = meta_path.read_text(encoding="utf-8") if meta_path.is_file() else None
    md_path.write_text(text, encoding="utf-8")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    try:
        document_id = client.upload_markdown(dataset_id, md_path, _meta_fields(meta_path))
    except Exception:
        _restore(md_path, previous_md)
        _restore(meta_path, previous_meta)
        raise
    client.parse_documents(dataset_id, [document_id])
    old_ids = [
        str(document.get("id") or document.get("document_id") or "")
        for document in previous
        if str(document.get("id") or document.get("document_id") or "") not in {"", document_id}
    ]
    if old_ids:
        client.delete_documents(dataset_id, old_ids)
        if index is not None:
            for old_id in old_ids:
                index.delete_document(dataset["name"], old_id)
    forget(dataset_id, document_id)
    return {
        "document_id": document_id,
        "dataset_id": dataset_id,
        "dataset_name": dataset["name"],
        "chatbot_id": item.manifest.id,
        "standard_id": standard_key,
        "parse_status": "parsing",
    }


def index_parsed_document(
    dataset_id: str,
    document_id: str,
    *,
    client: RagflowClient,
    index: KeywordIndex,
) -> dict:
    """Copy one parsed document's chunks into the keyword index."""
    dataset = _require_dataset(client, dataset_id)
    document = _find_document(client, dataset_id, document_id)
    if document is None:
        raise LibraryError("Document not found", 404)
    status = parse_status(document)
    if status == "failed":
        message = progress_message(document) or "Parsing failed"
        remember(dataset_id, document_id, message)
        raise LibraryError(message)
    if status != "done":
        raise LibraryError("Document is still parsing", 409)
    rows = _rows(client.list_chunks(dataset_id, document_id), document, dataset["name"])
    if rows:
        written = index.replace_chunks(dataset["name"], {document_id: rows})
        forget(dataset_id, document_id)
    else:
        index.delete_document(dataset["name"], document_id)
        written = 0
        remember(dataset_id, document_id, "Parsing finished but RAGFlow produced no chunks to index.")
    return {"document_id": document_id, "chunks": written, "parse_status": "done"}


def delete_library_document(
    dataset_id: str,
    document_id: str,
    *,
    client: RagflowClient,
    index: KeywordIndex | None,
    root: Path | None = None,
) -> None:
    dataset = _require_dataset(client, dataset_id)
    document = _find_document(client, dataset_id, document_id)
    if document is None:
        if index is not None:
            index.delete_document(dataset["name"], document_id)
        raise LibraryError("Document not found", 404)
    stems = _document_stems(document)
    client.delete_documents(dataset_id, [document_id])
    if index is not None:
        index.delete_document(dataset["name"], document_id)
    _remove_local(dataset["name"], stems, root or find_root())
    forget(dataset_id, document_id)


def follow_parse(
    dataset_id: str,
    document_id: str,
    *,
    timeout_seconds: float = _POLL_TIMEOUT_SECONDS,
    interval_seconds: float = _POLL_INTERVAL_SECONDS,
    sleep=time.sleep,
) -> None:
    """Wait until RAGFlow finishes parsing, then index the chunks."""
    try:
        client = open_ragflow()
    except LibraryError as exc:
        remember(dataset_id, document_id, exc.message)
        return
    index: KeywordIndex | None = None
    try:
        deadline = time.monotonic() + timeout_seconds
        while True:
            document = _find_document(client, dataset_id, document_id)
            if document is None:
                remember(dataset_id, document_id, "Document not found")
                return
            status = parse_status(document)
            if status == "failed":
                remember(dataset_id, document_id, progress_message(document) or "Parsing failed")
                return
            if status == "done":
                index = open_keyword_index()
                index_parsed_document(dataset_id, document_id, client=client, index=index)
                return
            if time.monotonic() >= deadline:
                remember(dataset_id, document_id, "Timed out waiting for RAGFlow to finish parsing.")
                return
            sleep(interval_seconds)
    except (LibraryError, RagflowError) as exc:
        remember(dataset_id, document_id, str(exc))
    finally:
        client.close()
        if index is not None:
            index.close()


def open_ragflow() -> RagflowClient:
    base_url = os.environ.get("RAGFLOW_BASE_URL", "http://localhost:9380")
    api_key = os.environ.get("RAGFLOW_API_KEY", "")
    if not api_key:
        raise LibraryError("Set RAGFLOW_API_KEY to a RAGFlow API token.", 503)
    return RagflowClient(base_url, api_key)


def open_keyword_index() -> KeywordIndex:
    index = keyword_index_from_env()
    if index is None:
        raise LibraryError("Set ELASTICSEARCH_URL to the Persian BM25 Elasticsearch.", 503)
    return index


def library_directory(manifest: ChatbotManifest, dataset_name: str, *, root: Path | None = None) -> Path:
    relative = manifest.data_paths.get("library") or f"data/{manifest.slug}/library"
    folder = safe_segment(dataset_name, label="Dataset name")
    return (root or find_root()) / relative / folder


def safe_segment(value: str, *, label: str) -> str:
    if not value or value in {".", ".."} or "/" in value or "\\" in value or "\x00" in value:
        raise LibraryError(f"{label} cannot be used as a file name")
    if Path(value).name != value:
        raise LibraryError(f"{label} cannot be used as a file name")
    return value


def parse_status(document: dict) -> str:
    run = _RUN.get(str(document.get("run") or "").strip().lower(), "")
    progress = _progress(document.get("progress"))
    if run in {"fail", "cancel"}:
        return "failed"
    if run == "done" or (progress is not None and progress >= 1):
        return "done"
    if run == "running" or (progress is not None and progress > 0):
        return "parsing"
    if _chunk_count(document) > 0:
        return "done"
    return "pending"


def progress_message(document: dict) -> str:
    raw = document.get("progress_msg")
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, list):
        return " ".join(str(item) for item in raw if item).strip()
    return ""


def remember(dataset_id: str, document_id: str, message: str) -> None:
    if message:
        _NOTES[(dataset_id, document_id)] = message
    else:
        forget(dataset_id, document_id)


def forget(dataset_id: str, document_id: str) -> None:
    _NOTES.pop((dataset_id, document_id), None)


def _resolve_standard(chatbot_id: str) -> tuple[RegisteredChatbot, Callable[[str], tuple]]:
    item = get_chatbot(chatbot_id)
    if item is None:
        raise LibraryError("Standard not found", 404)
    checker = load_checker(item.package)
    if checker is None:
        raise LibraryError("This standard has no upload checker yet.")
    return item, checker


def _dataset_summary(item: dict) -> dict:
    return {
        "id": str(item.get("id") or ""),
        "name": str(item.get("name") or ""),
        "document_count": _int_field(item, "document_count", "doc_num"),
        "chunk_count": _int_field(item, "chunk_count", "chunk_num"),
    }


def _require_dataset(client: RagflowClient, dataset_id: str) -> dict:
    for item in client.list_datasets():
        if str(item.get("id") or "") == dataset_id:
            summary = _dataset_summary(item)
            if not summary["name"]:
                raise LibraryError("Dataset name cannot be used as a folder")
            return summary
    raise LibraryError("Dataset not found", 404)


def _find_document(client: RagflowClient, dataset_id: str, document_id: str) -> dict | None:
    for document in client.list_documents(dataset_id):
        if str(document.get("id") or document.get("document_id") or "") == document_id:
            return document
    return None


def _document_row(
    document: dict,
    dataset_id: str,
    counts: dict[str, int],
    local: set[str],
    *,
    elastic_error: bool,
) -> dict:
    document_id = str(document.get("id") or document.get("document_id") or "")
    meta = document.get("meta_fields") if isinstance(document.get("meta_fields"), dict) else {}
    name = str(document.get("name") or "")
    standard_id = str(meta.get("standard_id") or "") or Path(name).stem
    stems = _document_stems(document)
    progress = _progress(document.get("progress"))
    status = parse_status(document)
    elastic_chunks = None if elastic_error else counts.get(document_id, 0)
    return {
        "id": document_id,
        "name": name,
        "standard_id": standard_id,
        "standard_title": str(meta.get("standard_title") or ""),
        "parse_status": status,
        "parsed": status == "done",
        "progress": progress,
        "chunk_count": _chunk_count(document),
        "elastic_chunks": elastic_chunks,
        "indexed": None if elastic_chunks is None else elastic_chunks > 0,
        "local_file": bool(stems & local),
        "message": progress_message(document),
        "note": _NOTES.get((dataset_id, document_id), ""),
    }


def _same_standard(document: dict, standard_id: str) -> bool:
    meta = document.get("meta_fields") if isinstance(document.get("meta_fields"), dict) else {}
    if str(meta.get("standard_id") or "") == standard_id:
        return True
    name = str(document.get("name") or "")
    return Path(name).stem == standard_id or name == f"{standard_id}.md"


def _document_stems(document: dict) -> set[str]:
    meta = document.get("meta_fields") if isinstance(document.get("meta_fields"), dict) else {}
    stems = set()
    standard_id = str(meta.get("standard_id") or "")
    if standard_id:
        stems.add(standard_id)
    name = str(document.get("name") or "")
    if name:
        stems.add(Path(name).stem)
    return {stem for stem in stems if stem and stem not in {".", ".."} and "/" not in stem and "\\" not in stem}


def _local_stems(dataset_name: str, root: Path) -> set[str]:
    folder = _folder_name(dataset_name)
    if folder is None:
        return set()
    found: set[str] = set()
    for item in discover_chatbots():
        directory = library_directory(item.manifest, folder, root=root)
        if not directory.is_dir():
            continue
        found.update(path.stem for path in directory.glob("*.md"))
    return found


def _remove_local(dataset_name: str, stems: set[str], root: Path) -> None:
    folder = _folder_name(dataset_name)
    if folder is None or not stems:
        return
    for item in discover_chatbots():
        directory = library_directory(item.manifest, folder, root=root)
        for stem in stems:
            markdown = directory / f"{stem}.md"
            sidecar = directory / f"{stem}.meta.json"
            if markdown.is_file():
                markdown.unlink()
            if sidecar.is_file():
                sidecar.unlink()


def _folder_name(name: str) -> str | None:
    try:
        return safe_segment(name, label="Dataset name")
    except LibraryError:
        return None


def _restore(path: Path, previous: str | None) -> None:
    if previous is None:
        if path.is_file():
            path.unlink()
        return
    path.write_text(previous, encoding="utf-8")


def _int_field(item: dict, *keys: str) -> int:
    for key in keys:
        value = item.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
    return 0


def _chunk_count(document: dict) -> int:
    return _int_field(document, "chunk_count", "chunk_num")


def _progress(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None
