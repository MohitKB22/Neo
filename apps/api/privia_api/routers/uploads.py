"""Files the user gave Neo (My Files › Given to Neo).

Uploads arrive as the file's bytes from the app, never as a path for the
backend to copy, so this cannot be used to read files outside what the user
picked. Deleting removes Neo's copy only; the user's original is untouched.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Query, UploadFile

from privia_integrations.uploads import UploadStore
from privia_shared.enums import AuditAction
from privia_shared.errors import BadRequestError, IntegrationUnavailableError, PayloadTooLargeError

from ..deps import ContainerDep, RequestIdDep

router = APIRouter(prefix="/api/v1/uploads", tags=["uploads"])


def _store(container: ContainerDep) -> UploadStore:
    store = container.providers.uploads
    if store is None:  # pragma: no cover - always built
        raise IntegrationUnavailableError("Files given to Neo are not available.")
    return store


@router.get("", summary="Files you gave Neo")
async def list_uploads(container: ContainerDep) -> dict[str, Any]:
    store = _store(container)
    uploads = store.list()
    return {
        "uploads": uploads,
        "total_bytes": sum(u["size_bytes"] for u in uploads),
        "folder": str(store.directory),
        "max_bytes": store.max_bytes,
    }


@router.post("", summary="Give Neo files (it keeps its own copy)")
async def add_uploads(
    container: ContainerDep,
    request_id: RequestIdDep,
    files: list[UploadFile] = File(..., description="One or more files"),
) -> dict[str, Any]:
    store = _store(container)
    if not files:
        raise BadRequestError("Choose at least one file.")
    if len(files) > 20:
        raise BadRequestError("Give Neo at most 20 files at a time.")
    added: list[dict[str, Any]] = []
    for upload in files:
        data = await upload.read(store.max_bytes + 1)
        if len(data) > store.max_bytes:
            raise PayloadTooLargeError(
                f"'{upload.filename}' is above the {store.max_bytes:,} byte limit.",
                details={"name": upload.filename, "added": [a["name"] for a in added]},
            )
        item = store.add(upload.filename or "file", data, upload.content_type or "")
        added.append(item)
        container.audit.record(
            AuditAction.UPLOAD_ADDED,
            request_id=request_id,
            detail={"name": item["name"], "size_bytes": item["size_bytes"]},
        )
    return {"uploads": added}


@router.post("/{upload_id}/open", summary="Open Neo's copy in its usual app")
async def open_upload(
    upload_id: str, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    path = _store(container).path(upload_id)
    container.providers.desktop.open_document(path)
    container.audit.record(
        AuditAction.DOCUMENT_OPENED, request_id=request_id, detail={"name": path.name}
    )
    return {"opened": path.name}


@router.delete("/{upload_id}", summary="Delete a file you gave Neo")
async def delete_upload(
    upload_id: str, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    result = _store(container).delete(upload_id)
    container.audit.record(AuditAction.UPLOAD_DELETED, request_id=request_id, detail=result)
    return {"deleted": result}


@router.delete("", summary="Delete every file you gave Neo")
async def delete_all_uploads(
    container: ContainerDep,
    request_id: RequestIdDep,
    confirm: str = Query(default="", description="Must be 'all'"),
) -> dict[str, Any]:
    if confirm != "all":
        raise BadRequestError("Add confirm=all to delete every file you gave Neo.")
    count = _store(container).delete_all()
    container.audit.record(
        AuditAction.UPLOAD_DELETED, request_id=request_id, detail={"all": True, "count": count}
    )
    return {"deleted": count}
