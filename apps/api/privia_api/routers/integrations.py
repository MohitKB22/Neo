"""Integration health and configuration state."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from privia_shared.errors import BadRequestError

from ..deps import ContainerDep, RequestIdDep

router = APIRouter(prefix="/api/v1/integrations", tags=["integrations"])

#: Secrets the UI is allowed to set. Anything else is refused.
ALLOWED_SECRET_KEYS = frozenset({"openai_api_key", "anthropic_api_key"})
#: Model-provider keys set here go to the same place as AI Model Hub keys, so
#: there is one key per provider and the router actually uses it.
_MODEL_KEYS = {"openai_api_key": "openai", "anthropic_api_key": "anthropic"}


class SecretRequest(BaseModel):
    key: str = Field(max_length=64)
    value: str = Field(min_length=1, max_length=4096)


@router.get("", summary="Integration health")
async def list_integrations(container: ContainerDep) -> dict[str, Any]:
    infos = await container.providers.health()
    for info in infos:
        container.repositories.integrations.upsert(info)
    return {"integrations": [i.model_dump(mode="json") for i in infos]}


@router.get("/secrets", summary="Which credentials are stored (never their values)")
async def secrets(container: ContainerDep) -> dict[str, Any]:
    described = container.secrets.describe()
    # Database passwords are managed in Settings › Databases, not listed here.
    stored = {k for k in described.get("stored_keys") or [] if not k.startswith("db_password:")}
    for legacy, provider_id in _MODEL_KEYS.items():
        # The Model Hub name and the older name refer to the same key.
        if f"llm.{provider_id}.api_key" in stored:
            stored.add(legacy)
    described["stored_keys"] = sorted(stored)
    described["settable_keys"] = sorted(ALLOWED_SECRET_KEYS)
    return described


@router.post("/secrets", summary="Store a credential")
async def set_secret(
    body: SecretRequest, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    """Write a credential to the keychain or the encrypted local store.

    The value is never logged, never returned, and never written to the database.
    """
    key = body.key.strip().lower()
    if key not in ALLOWED_SECRET_KEYS:
        raise BadRequestError(
            f"'{key}' is not a credential Neo manages.",
            details={"allowed": sorted(ALLOWED_SECRET_KEYS)},
        )
    if key in _MODEL_KEYS:
        backend = container.router.registry.set_key(_MODEL_KEYS[key], body.value)
        container.router.invalidate_health()
    else:
        backend = container.secrets.set(key, body.value).backend
    container.audit.record(
        "settings.changed",
        request_id=request_id,
        target=key,
        detail={"action": "secret_stored", "backend": backend},
    )
    return {"stored": key, "backend": backend}


@router.delete("/secrets/{key}", summary="Delete a stored credential")
async def delete_secret(
    key: str, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    normalised = key.strip().lower()
    if normalised not in ALLOWED_SECRET_KEYS:
        raise BadRequestError(f"'{normalised}' is not a credential Neo manages.")
    if normalised in _MODEL_KEYS:
        container.router.registry.delete_key(_MODEL_KEYS[normalised])
    else:
        container.secrets.delete(normalised)
    container.audit.record(
        "settings.changed",
        request_id=request_id,
        target=normalised,
        detail={"action": "secret_deleted"},
    )
    return {"deleted": normalised}
