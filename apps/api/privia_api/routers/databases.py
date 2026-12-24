"""Settings › Databases: the user's own databases.

Adding a database is the user's explicit choice, so it also grants
``db:read``. Switching on "Allow changes" for a database grants ``db:write``;
every change still waits for the user's approval of the exact SQL. Passwords go
to the SecretStore and are never returned.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from privia_integrations.databases import ConnectionSpec, DatabaseService
from privia_shared.enums import AuditAction, PermissionGrantState, Scope
from privia_shared.errors import IntegrationUnavailableError

from ..container import Container
from ..deps import ContainerDep, RequestIdDep

router = APIRouter(prefix="/api/v1/databases", tags=["databases"])


class ConnectionFields(BaseModel):
    name: str = Field(default="", max_length=40)
    kind: str = Field(default="", max_length=10)
    host: str | None = Field(default=None, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    database_name: str | None = Field(default=None, max_length=128)
    username: str | None = Field(default=None, max_length=128)
    path: str | None = Field(default=None, max_length=1024)
    ssl_mode: str = Field(default="auto", max_length=10)
    allow_writes: bool = False


class ConnectionRequest(ConnectionFields):
    #: Never stored in Neo's database; goes to the SecretStore.
    password: str | None = Field(default=None, max_length=1024)


class ConnectionUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=40)
    host: str | None = Field(default=None, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    database_name: str | None = Field(default=None, max_length=128)
    username: str | None = Field(default=None, max_length=128)
    path: str | None = Field(default=None, max_length=1024)
    ssl_mode: str | None = Field(default=None, max_length=10)
    allow_writes: bool | None = None
    #: Omit to keep the stored password; "" removes it.
    password: str | None = Field(default=None, max_length=1024)


def _service(container: Container) -> DatabaseService:
    service = container.providers.databases
    if service is None:
        raise IntegrationUnavailableError("Databases are not available in this setup.")
    return service


def _sync_permissions(container: Container, service: DatabaseService) -> None:
    """db:read while any database is connected; db:write while any allows changes.

    A scope the user explicitly denied in the Privacy Center stays denied.
    """
    specs = service.connections()
    for scope, wanted in (
        (Scope.DB_READ, bool(specs)),
        (Scope.DB_WRITE, any(s.allow_writes for s in specs)),
    ):
        current = container.permissions.get(scope)
        if current is not None and current.state is PermissionGrantState.DENIED:
            continue
        if wanted and (current is None or current.state is not PermissionGrantState.GRANTED):
            container.permissions.grant(scope, note="Granted when you connected a database.")
            container.persist_grant(scope)
        elif not wanted and current is not None:
            container.permissions.revoke(scope)
            container.repositories.permissions.revoke(scope)


def _audit(
    container: Container, action: str, spec: ConnectionSpec, request_id: str, **detail: Any
) -> None:
    container.audit.record(
        action,
        target=f"database:{spec.name}",
        request_id=request_id,
        detail={"kind": spec.kind, **detail},
    )


@router.get("", summary="Your connected databases")
async def list_databases(container: ContainerDep) -> dict[str, Any]:
    service = _service(container)
    specs = await asyncio.to_thread(service.connections)
    local = await container.router.local_health()
    return {
        "databases": [service.public(s) for s in specs],
        "local_model": {
            "available": local.available,
            "model": local.model,
            "detail": local.detail,
        },
    }


@router.post("/test", summary="Check a connection without saving it")
async def test_database(body: ConnectionRequest, container: ContainerDep) -> dict[str, Any]:
    service = _service(container)
    fields = body.model_dump(exclude={"password"})
    fields["name"] = fields.get("name") or "probe"
    values = await asyncio.to_thread(service._validate, fields, existing=None)
    probe = ConnectionSpec.from_row({**values, "id": "probe"})
    return await asyncio.to_thread(service.test, probe, body.password)


@router.post("", summary="Connect a database")
async def add_database(
    body: ConnectionRequest, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    service = _service(container)
    spec = await asyncio.to_thread(
        service.add, body.model_dump(exclude={"password"}), body.password
    )
    _sync_permissions(container, service)
    _audit(
        container,
        AuditAction.DATABASE_CONNECTED,
        spec,
        request_id,
        allow_writes=spec.allow_writes,
    )
    return {"database": service.public(spec)}


@router.patch("/{connection_id}", summary="Change a connected database")
async def update_database(
    connection_id: str, body: ConnectionUpdate, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    service = _service(container)
    before = await asyncio.to_thread(service.get, connection_id)
    fields = body.model_dump(exclude={"password"}, exclude_none=True)
    spec = await asyncio.to_thread(service.update, connection_id, fields, body.password)
    _sync_permissions(container, service)
    if before.allow_writes != spec.allow_writes:
        _audit(
            container,
            AuditAction.SETTINGS_CHANGED,
            spec,
            request_id,
            allow_writes=spec.allow_writes,
        )
    return {"database": service.public(spec)}


@router.post("/{connection_id}/refresh", summary="Reconnect and reread the tables")
async def refresh_database(connection_id: str, container: ContainerDep) -> dict[str, Any]:
    service = _service(container)
    result = await asyncio.to_thread(service.refresh, connection_id)
    spec = await asyncio.to_thread(service.get, connection_id)
    return {"database": service.public(spec), "test": result}


@router.get("/{connection_id}/schema", summary="Tables and columns")
async def database_schema(connection_id: str, container: ContainerDep) -> dict[str, Any]:
    service = _service(container)
    spec = await asyncio.to_thread(service.get, connection_id)
    tables = await asyncio.to_thread(service.schema, spec)
    return {
        "database": spec.name,
        "tables": [
            {
                "name": t.name,
                "view": t.view,
                "comment": t.comment,
                "columns": [
                    {
                        "name": c.name,
                        "type": c.type,
                        "primary_key": c.primary_key,
                        "references": c.references,
                    }
                    for c in t.columns
                ],
            }
            for t in tables
        ],
    }


@router.delete("/{connection_id}", summary="Disconnect a database")
async def remove_database(
    connection_id: str, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    service = _service(container)
    spec = await asyncio.to_thread(service.remove, connection_id)
    _sync_permissions(container, service)
    _audit(container, AuditAction.DATABASE_REMOVED, spec, request_id)
    return {"removed": spec.name}
