"""The Privacy Center: what Neo knows, where it runs, and how to erase it."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel

from privia_shared.domain import PrivacyState
from privia_shared.enums import AuditAction, PermissionGrantState, Scope
from privia_shared.errors import BadRequestError
from privia_shared.ids import utcnow_iso

from ..deps import ContainerDep, RequestIdDep

router = APIRouter(prefix="/api/v1/privacy", tags=["privacy"])


class PrivacyUpdate(BaseModel):
    cloud_processing: bool | None = None
    telemetry_enabled: bool | None = None
    cloud_consent: bool | None = None
    data_retention_days: int | None = None


@router.get("", response_model=PrivacyState, summary="Current privacy posture")
async def state(container: ContainerDep) -> PrivacyState:
    settings = container.settings
    local = await container.router.local_health()
    integrations = await container.providers.health()
    stt = await container.stt.health_check()
    tts = await container.tts.health_check()
    grants = container.permissions.all_grants()
    recent = container.repositories.audit.query(limit=25)
    overrides = container.repositories.settings.all()

    return PrivacyState(
        local_processing=True,
        cloud_processing=bool(settings.cloud_processing_enabled),
        cloud_provider=container.router.registry.cloud_provider_id or None,
        cloud_consent_given=bool(overrides.get("cloud_consent", False)),
        current_llm=local,
        stt_available=stt.status.value == "ready",
        tts_available=tts.status.value == "ready",
        telemetry_enabled=settings.telemetry_enabled,
        data_leaving_device=container.router.data_leaves_device(),
        data_retention_days=overrides.get("data_retention_days"),
        allowed_directories=tuple(str(p) for p in container.providers.path_guard.roots),
        terminal_roots=tuple(str(p) for p in container.providers.command_guard.workspace_roots),
        integrations=tuple(integrations),
        grants=tuple(
            {
                "scope": g.scope.value,
                "state": str(g.state),
                "resources": list(g.resources),
                "granted": g.state is PermissionGrantState.GRANTED,
            }
            for g in grants
        ),
        recent_activity=tuple(recent),
        database_path=str(settings.database_path or ":memory:"),
        retired_data=container.repositories.retired.counts(),
    )


@router.post("", summary="Change the privacy settings")
async def update(
    body: PrivacyUpdate, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    changed: dict[str, Any] = {}
    settings = container.settings

    if body.cloud_processing is not None:
        registry = container.router.registry
        if body.cloud_processing and not registry.cloud_provider_id:
            raise BadRequestError(
                "No cloud model is selected. Add a key and choose a model in AI Model Hub first."
            )
        if body.cloud_processing and not registry.has_key(registry.cloud_provider_id):
            raise BadRequestError(
                f"No API key is saved for {registry.cloud_provider_id}. Add one in AI Model Hub."
            )
        container.repositories.settings.set("cloud_processing_enabled", body.cloud_processing)
        object.__setattr__(settings, "cloud_processing_enabled", body.cloud_processing)
        changed["cloud_processing_enabled"] = body.cloud_processing
        container.router.invalidate_health()

    for field, key in (
        (body.telemetry_enabled, "telemetry_enabled"),
        (body.cloud_consent, "cloud_consent"),
    ):
        if field is not None:
            container.repositories.settings.set(key, field)
            if hasattr(settings, key):
                object.__setattr__(settings, key, field)
            changed[key] = field

    if body.data_retention_days is not None:
        if body.data_retention_days < 0:
            raise BadRequestError("Retention cannot be negative.")
        container.repositories.settings.set("data_retention_days", body.data_retention_days)
        changed["data_retention_days"] = body.data_retention_days

    if changed:
        container.audit.record(AuditAction.SETTINGS_CHANGED, request_id=request_id, detail=changed)
    return {"changed": changed}


@router.get("/export", summary="Export everything Neo stores about you")
async def export(container: ContainerDep, request_id: RequestIdDep) -> dict[str, Any]:
    """A complete, portable copy of the local data. Secrets are never included."""
    repositories = container.repositories
    payload = {
        "exported_at": utcnow_iso(),
        "version": "1.0.0",
        "user": repositories.users.get(),
        "sessions": repositories.sessions.list(limit=1000),
        "messages": [
            m
            for session in repositories.sessions.list(limit=1000)
            for m in repositories.messages.history(session["id"], limit=1000)
        ],
        "notes": [n.model_dump(mode="json") for n in repositories.notes.list(limit=10_000)],
        # Memories, email drafts and notebooks from before those features were
        # removed. Nothing else reads them; they stay until erased.
        "retired_features": repositories.retired.export(),
        "runs": repositories.runs.recent(limit=1000),
        "audit": [e.model_dump(mode="json") for e in repositories.audit.query(limit=10_000)],
        "settings": repositories.settings.all(),
        # Connection settings only. Passwords stay in the keychain or the
        # encrypted store and are never exported.
        "databases": repositories.databases.list(),
        "memories": repositories.memories.list("kept"),
        "memory_suggestions": repositories.memories.list("suggested"),
        # What each file is, not its contents: the copies stay in the uploads folder.
        "uploads": [
            {k: row[k] for k in ("name", "size_bytes", "media_type", "sha256", "created_at")}
            for row in repositories.uploads.list()
        ],
        "permissions": [
            {"scope": g.scope.value, "state": str(g.state), "resources": list(g.resources)}
            for g in repositories.permissions.list()
        ],
        "note": "Credentials are stored in the OS keychain or an encrypted file and are "
        "deliberately excluded from this export.",
    }
    container.audit.record(
        AuditAction.DATA_EXPORTED,
        request_id=request_id,
        detail={"bytes": len(json.dumps(payload, default=str))},
    )
    return payload


@router.post("/purge", summary="Delete local history")
async def purge(
    container: ContainerDep,
    request_id: RequestIdDep,
    # Every category is opt-in: a request that names none deletes nothing.
    conversations: bool = Query(default=False),
    audit_log: bool = Query(default=False),
    retired: bool = Query(
        default=False, description="Email drafts and notebooks from removed features"
    ),
    databases: bool = Query(
        default=False, description="Disconnect every database and delete its stored password"
    ),
    uploads: bool = Query(
        default=False, description="Delete Neo's copies of every file you gave it"
    ),
    memories: bool = Query(default=False, description="Delete every memory and suggestion"),
) -> dict[str, Any]:
    """Erase local data. Each category is opt-in so nothing goes by accident."""
    repositories = container.repositories
    removed: dict[str, int] = {}
    if conversations:
        removed["runs"] = repositories.runs.delete_all()
        removed["sessions"] = repositories.sessions.delete_all()
    if retired:
        for kind, count in repositories.retired.purge().items():
            removed[kind] = count
    if databases and container.providers.databases is not None:
        removed["databases"] = container.providers.databases.remove_all()
        for scope in (Scope.DB_READ, Scope.DB_WRITE):
            container.permissions.revoke(scope)
            repositories.permissions.revoke(scope)
    if memories and container.providers.memory is not None:
        removed["memories"] = container.providers.memory.delete_all()
    if uploads and container.providers.uploads is not None:
        removed["uploads"] = container.providers.uploads.delete_all()
    if audit_log:
        removed["audit_events"] = repositories.audit.delete_all()
    container.audit.record(AuditAction.DATA_PURGED, request_id=request_id, detail=removed)
    container.database.vacuum()
    return {"deleted": removed}
