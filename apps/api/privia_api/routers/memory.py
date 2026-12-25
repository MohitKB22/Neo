"""Settings > Memory (2.2): what Neo remembers, its suggestions, and the switches.

Memories never leave this computer: the agent only gives them to the local
model. This router is how the person sees, adds, edits, keeps, dismisses and
deletes them; there are no memory cards in conversations.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from privia_integrations.memory import MemoryService
from privia_shared.enums import AuditAction, PermissionGrantState, Scope
from privia_shared.errors import BadRequestError, IntegrationUnavailableError

from ..container import Container
from ..deps import ContainerDep, RequestIdDep

router = APIRouter(prefix="/api/v1/memory", tags=["memory"])

Kind = Literal["about_you", "preference", "data"]


class MemorySettingsUpdate(BaseModel):
    enabled: bool | None = None
    suggest: bool | None = None
    history: bool | None = None


class NewMemory(BaseModel):
    content: str = Field(min_length=1, max_length=500)
    kind: Kind | None = None
    subject: str | None = Field(default=None, max_length=120)


class MemoryUpdate(BaseModel):
    content: str | None = Field(default=None, min_length=1, max_length=500)
    kind: Kind | None = None
    subject: str | None = Field(default=None, max_length=120)
    pinned: bool | None = None


class KeepSuggestion(BaseModel):
    content: str | None = Field(default=None, min_length=1, max_length=500)


def _service(container: Container) -> MemoryService:
    service = container.providers.memory
    if service is None:  # pragma: no cover - always built
        raise IntegrationUnavailableError("Memory is not available.")
    return service


def _sync_permission(container: Container, enabled: bool) -> None:
    """memory:write while memory is on. A scope the user denied stays denied."""
    current = container.permissions.get(Scope.MEMORY_WRITE)
    if current is not None and current.state is PermissionGrantState.DENIED:
        return
    if enabled and (current is None or current.state is not PermissionGrantState.GRANTED):
        container.permissions.grant(Scope.MEMORY_WRITE, note="Granted when you turned memory on.")
        container.persist_grant(Scope.MEMORY_WRITE)
    elif not enabled and current is not None:
        container.permissions.revoke(Scope.MEMORY_WRITE)
        container.repositories.permissions.revoke(Scope.MEMORY_WRITE)


def _audit(container: Container, action: AuditAction, request_id: str, **detail: Any) -> None:
    container.audit.record(action, target="memory", request_id=request_id, detail=detail)


@router.get("", summary="What Neo remembers, its suggestions and the switches")
async def overview(container: ContainerDep) -> dict[str, Any]:
    return _service(container).overview()


@router.put("/settings", summary="Turn memory, suggestions or past-conversation search on or off")
async def update_settings(
    body: MemorySettingsUpdate, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    service = _service(container)
    settings = service.update_settings(
        enabled=body.enabled, suggest=body.suggest, history=body.history
    )
    if body.enabled is not None:
        _sync_permission(container, body.enabled)
    container.audit.record(
        AuditAction.SETTINGS_CHANGED,
        target="memory",
        request_id=request_id,
        detail={k: v for k, v in body.model_dump().items() if v is not None},
    )
    return {"settings": asdict(settings)}


@router.post("", summary="Add a memory")
async def add_memory(
    body: NewMemory, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    memory = _service(container).remember(
        body.content, kind=body.kind, subject=body.subject, source="added"
    )
    _audit(container, AuditAction.MEMORY_SAVED, request_id, id=memory["id"], source="added")
    return {"memory": memory}


@router.patch("/{memory_id}", summary="Edit or pin a memory")
async def edit_memory(
    memory_id: str, body: MemoryUpdate, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    memory = _service(container).edit(memory_id, body.model_dump())
    _audit(container, AuditAction.MEMORY_CHANGED, request_id, id=memory_id)
    return {"memory": memory}


@router.post("/{memory_id}/keep", summary="Keep a suggestion, as it is or edited")
async def keep_suggestion(
    memory_id: str, body: KeepSuggestion, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    memory = _service(container).keep(memory_id, body.content)
    _audit(container, AuditAction.MEMORY_SAVED, request_id, id=memory_id, source="suggested")
    return {"memory": memory}


@router.post("/{memory_id}/dismiss", summary="Dismiss a suggestion")
async def dismiss_suggestion(memory_id: str, container: ContainerDep) -> dict[str, Any]:
    _service(container).dismiss(memory_id)
    return {"dismissed": memory_id}


@router.delete("/{memory_id}", summary="Delete a memory")
async def delete_memory(
    memory_id: str, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    _service(container).forget(memory_id)
    _audit(container, AuditAction.MEMORY_FORGOTTEN, request_id, id=memory_id)
    return {"deleted": memory_id}


@router.delete("", summary="Delete every memory and suggestion")
async def delete_all_memories(
    container: ContainerDep,
    request_id: RequestIdDep,
    confirm: str = Query(default="", description="Must be 'all'"),
) -> dict[str, Any]:
    if confirm != "all":
        raise BadRequestError("Add confirm=all to delete every memory.")
    count = _service(container).delete_all()
    _audit(container, AuditAction.MEMORY_FORGOTTEN, request_id, all=True, count=count)
    return {"deleted": count}


@router.get("/export", summary="Every memory, as JSON")
async def export_memories(container: ContainerDep, request_id: RequestIdDep) -> dict[str, Any]:
    service = _service(container)
    container.audit.record(AuditAction.DATA_EXPORTED, target="memory", request_id=request_id)
    return {"memories": service.list(), "suggestions": service.suggestions()}
