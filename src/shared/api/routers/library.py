"""Admin routes for adding and removing markdown in existing RAGFlow datasets."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from shared.api.deps import require_admin
from shared.library import (
    LibraryError,
    delete_library_document,
    follow_parse,
    index_parsed_document,
    keyword_index_from_env,
    list_library_documents,
    list_ragflow_datasets,
    list_standards,
    open_keyword_index,
    open_ragflow,
    prepare_markdown,
    upload_library_document,
)
from shared.models import User
from shared.paths import find_root
from shared.ragflow_client import RagflowError

router = APIRouter()


def _http(exc: LibraryError | RagflowError) -> HTTPException:
    if isinstance(exc, LibraryError):
        return HTTPException(status_code=exc.status_code, detail=exc.message)
    return HTTPException(status_code=502, detail=str(exc))


@router.get("/library/standards")
def standards(_: User = Depends(require_admin)) -> list[dict]:
    return list_standards()


@router.get("/library/datasets")
def datasets(_: User = Depends(require_admin)) -> list[dict]:
    try:
        client = open_ragflow()
    except LibraryError as exc:
        raise _http(exc) from exc
    try:
        return list_ragflow_datasets(client)
    except RagflowError as exc:
        raise _http(exc) from exc
    finally:
        client.close()


@router.get("/library/datasets/{dataset_id}/documents")
def documents(dataset_id: str, _: User = Depends(require_admin)) -> dict:
    try:
        client = open_ragflow()
    except LibraryError as exc:
        raise _http(exc) from exc
    index = keyword_index_from_env()
    try:
        return list_library_documents(dataset_id, client=client, index=index, root=find_root())
    except (LibraryError, RagflowError) as exc:
        raise _http(exc) from exc
    finally:
        client.close()
        if index is not None:
            index.close()


@router.post("/library/datasets/{dataset_id}/documents")
async def upload_document(
    dataset_id: str,
    background: BackgroundTasks,
    standard_id: str = Form(...),
    file: UploadFile = File(...),
    _: User = Depends(require_admin),
) -> dict:
    raw = await file.read()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="Markdown must be UTF-8") from exc
    try:
        prepare_markdown(standard_id, text)
        client = open_ragflow()
    except LibraryError as exc:
        raise _http(exc) from exc
    index = keyword_index_from_env()
    try:
        result = upload_library_document(
            dataset_id,
            standard_id,
            text,
            client=client,
            index=index,
            root=find_root(),
        )
    except (LibraryError, RagflowError) as exc:
        raise _http(exc) from exc
    finally:
        client.close()
        if index is not None:
            index.close()
    background.add_task(follow_parse, dataset_id, result["document_id"])
    return result


@router.post("/library/datasets/{dataset_id}/documents/{document_id}/index")
def index_document(
    dataset_id: str,
    document_id: str,
    _: User = Depends(require_admin),
) -> dict:
    try:
        client = open_ragflow()
    except LibraryError as exc:
        raise _http(exc) from exc
    try:
        index = open_keyword_index()
    except LibraryError as exc:
        client.close()
        raise _http(exc) from exc
    try:
        return index_parsed_document(dataset_id, document_id, client=client, index=index)
    except (LibraryError, RagflowError) as exc:
        raise _http(exc) from exc
    finally:
        client.close()
        index.close()


@router.delete("/library/datasets/{dataset_id}/documents/{document_id}", status_code=204)
def delete_document(
    dataset_id: str,
    document_id: str,
    _: User = Depends(require_admin),
) -> Response:
    try:
        client = open_ragflow()
    except LibraryError as exc:
        raise _http(exc) from exc
    index = keyword_index_from_env()
    try:
        delete_library_document(dataset_id, document_id, client=client, index=index, root=find_root())
    except (LibraryError, RagflowError) as exc:
        raise _http(exc) from exc
    finally:
        client.close()
        if index is not None:
            index.close()
    return Response(status_code=204)
