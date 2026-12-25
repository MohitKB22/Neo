"""Model discovery and selection: the backend of AI Model Hub.

The local model can be changed while Neo runs. The choice is stored in the
local database, so it survives restarts and beats the environment default, the
same way the other user-facing settings do.

Cloud providers (Gemini, Groq, OpenRouter, OpenAI, Anthropic) are managed here
too. Rules this module keeps:

* An API key goes in once, through ``PUT .../key``, straight into the
  SecretStore. No response ever contains it, only where it is kept.
* Saving a key, choosing a model or a routing mode never turns cloud
  processing on. That still takes the Privacy Center switch and the
  ``cloud:inference`` permission.
* Only ``POST .../test`` and ``GET .../models`` contact a provider, and only
  when the user asks. They send the key, never a conversation.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from privia_llm.registry import PROVIDERS, descriptor, validate_model_id
from privia_llm.router import local_provider_for
from privia_shared.enums import AuditAction, PermissionGrantState, Scope
from privia_shared.errors import BadRequestError, LLMUnavailableError

from ..deps import ContainerDep, RequestIdDep

router = APIRouter(prefix="/api/v1/models", tags=["models"])

#: Ollama model references: ``name``, ``name:tag``, ``namespace/name:tag``.
MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/]{0,79}(:[A-Za-z0-9._\-]{1,40})?$")


class LocalModelChoice(BaseModel):
    model: str = Field(min_length=1, max_length=128)
    #: Switch the local app too (2.2). Omitted: keep the current one.
    provider: Literal["ollama", "lmstudio"] | None = None


LOCAL_APPS = {"ollama": "Ollama", "lmstudio": "LM Studio"}


async def _local_apps(container: Any) -> list[dict[str, Any]]:
    """Each local app: whether it answers on this computer and its models."""
    apps: list[dict[str, Any]] = []
    for app_id, label in LOCAL_APPS.items():
        current = container.router.local.name == app_id
        provider = (
            container.router.local
            if current
            else local_provider_for(app_id, container.settings.local_llm_model, container.settings)
        )
        lister = getattr(provider, "list_models", None)
        try:
            info = await provider.health_check()
            models = await lister() if lister else []
        finally:
            if not current:
                await provider.close()
        running = bool(models) or "not running" not in (info.detail or "")
        apps.append(
            {
                "id": app_id,
                "label": label,
                "url": getattr(provider, "base_url", ""),
                "running": running,
                "models": sorted(m for m in models if m),
                "active": current,
            }
        )
    return apps


class ProviderKey(BaseModel):
    #: Write-only. Never echoed, logged or returned.
    api_key: str = Field(min_length=1, max_length=1024, repr=False)


class ModelChoice(BaseModel):
    model: str = Field(min_length=1, max_length=160)


class ActiveModel(BaseModel):
    provider: str = Field(min_length=1, max_length=32)
    model: str = Field(min_length=1, max_length=160)


class RoutingPolicy(BaseModel):
    mode: str | None = Field(default=None, max_length=32)
    cloud_provider: str | None = Field(default=None, max_length=32)
    fallback: list[str] | None = Field(default=None, max_length=8)


def _matches(installed: list[str], wanted: str) -> bool:
    return any(name == wanted or name == f"{wanted}:latest" for name in installed)


@router.get("", summary="Models Neo can use")
async def list_models(container: ContainerDep) -> dict[str, Any]:
    local = await container.router.local_health(force=True)
    cloud = await container.router.cloud_health()
    return {
        "local_provider": container.settings.local_llm_provider,
        "ollama_url": container.settings.ollama_base_url,
        "lmstudio_url": container.settings.lmstudio_base_url,
        "local_apps": await _local_apps(container),
        "local": local.model_dump(mode="json"),
        "installed": await container.router.installed_local_models(),
        "cloud": cloud.model_dump(mode="json") if cloud else None,
        "cloud_enabled": container.settings.cloud_processing_enabled,
    }


@router.put("/local", summary="Choose the local model")
async def choose_local_model(
    body: LocalModelChoice, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    return await _choose_local(body.model, container, request_id, provider=body.provider)


async def _choose_local(
    model: str, container: Any, request_id: str | None, *, provider: str | None = None
) -> dict[str, Any]:
    model = model.strip()
    if not MODEL_NAME.match(model):
        raise BadRequestError("That is not a valid model name.", details={"model": model})
    app = provider or container.settings.local_llm_provider
    if app not in LOCAL_APPS:
        raise BadRequestError(
            "Neo is using its offline planner, so there is no local model to choose."
        )
    label = LOCAL_APPS[app]
    candidate = (
        container.router.local
        if container.router.local.name == app
        else local_provider_for(app, model, container.settings)
    )
    lister = getattr(candidate, "list_models", None)
    try:
        installed = sorted(m for m in (await lister() if lister else []) if m)
    finally:
        if candidate is not container.router.local:
            await candidate.close()
    if not installed:
        start = "Start Ollama" if app == "ollama" else "Open LM Studio and start its server"
        raise BadRequestError(
            f"{label} is not running or has no models. {start}, then try again.",
            details={"url": getattr(candidate, "base_url", "")},
        )
    if not _matches(installed, model):
        hint = f"Run: ollama pull {model}" if app == "ollama" else "Download it in LM Studio."
        raise BadRequestError(
            f"{label} does not have '{model}'. {hint}", details={"installed": installed}
        )

    previous = f"{container.settings.local_llm_provider}:{container.settings.local_llm_model}"
    container.repositories.settings.set("local_llm_provider", app)
    container.repositories.settings.set("local_llm_model", model)
    object.__setattr__(container.settings, "local_llm_provider", app)
    object.__setattr__(container.settings, "local_llm_model", model)
    container.router.set_local_provider(app, model)
    container.audit.record(
        AuditAction.SETTINGS_CHANGED,
        target="local_llm_model",
        request_id=request_id,
        detail={"from": previous, "to": f"{app}:{model}"},
    )
    local = await container.router.local_health(force=True)
    return {"local": local.model_dump(mode="json")}


# --- AI Model Hub -------------------------------------------------------------


def _cloud_permission_granted(container: Any) -> bool:
    grant = container.permissions.get(Scope.CLOUD_INFERENCE)
    return bool(grant and grant.state is PermissionGrantState.GRANTED)


def _hub_state(container: Any) -> dict[str, Any]:
    registry = container.router.registry
    return {
        "local": {
            "id": container.settings.local_llm_provider,
            "label": LOCAL_APPS.get(container.settings.local_llm_provider, "Offline planner"),
            "location": "local",
            "provider": container.settings.local_llm_provider,
            "model": container.settings.local_llm_model,
            "ollama_url": container.settings.ollama_base_url,
            "lmstudio_url": container.settings.lmstudio_base_url,
        },
        "providers": [registry.describe(pid) for pid in PROVIDERS],
        "routing": registry.policy(),
        "cloud_enabled": bool(container.settings.cloud_processing_enabled),
        "cloud_permission": _cloud_permission_granted(container),
        "data_leaving_device": container.router.data_leaves_device(),
    }


def _audit(container: Any, request_id: str | None, target: str, detail: dict[str, Any]) -> None:
    container.audit.record(
        AuditAction.SETTINGS_CHANGED, target=target, request_id=request_id, detail=detail
    )


@router.get("/providers", summary="Cloud providers, their status and the routing policy")
async def list_providers(container: ContainerDep) -> dict[str, Any]:
    """Never contacts a provider and never includes a key."""
    return _hub_state(container)


@router.put("/providers/{provider_id}/key", summary="Save a provider's API key")
async def save_key(
    provider_id: str, body: ProviderKey, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    registry = container.router.registry
    descriptor(provider_id)
    backend = registry.set_key(provider_id, body.api_key)
    if not registry.cloud_provider_id:
        # The first key saved becomes the cloud model Neo would use. This
        # still sends nothing: cloud processing stays off until switched on.
        registry.set_cloud_provider(provider_id)
    container.router.invalidate_health()
    _audit(
        container,
        request_id,
        f"llm.{provider_id}.api_key",
        {"provider": provider_id, "key": "saved", "stored_in": backend},
    )
    return _hub_state(container)


@router.delete("/providers/{provider_id}/key", summary="Remove a provider's API key")
async def delete_key(
    provider_id: str, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    registry = container.router.registry
    descriptor(provider_id)
    if registry.key_source(provider_id) == "environment":
        raise BadRequestError(
            f"This key comes from the environment ({descriptor(provider_id).env_var}). "
            "Remove it from .env and restart Neo."
        )
    registry.delete_key(provider_id)
    container.router.invalidate_health()
    _audit(
        container,
        request_id,
        f"llm.{provider_id}.api_key",
        {"provider": provider_id, "key": "removed"},
    )
    return _hub_state(container)


@router.post("/providers/{provider_id}/test", summary="Check a provider's key")
async def test_provider(provider_id: str, container: ContainerDep) -> dict[str, Any]:
    """Lists the provider's models with the saved key. Sends no conversation."""
    registry = container.router.registry
    descriptor(provider_id)
    if not registry.has_key(provider_id):
        raise BadRequestError(f"No API key is saved for {descriptor(provider_id).label}.")
    provider = registry.provider(provider_id)
    info = await provider.health_check()
    models: list[dict[str, Any]] = []
    if info.available or "choose a model" in info.detail:
        try:
            models = await provider.list_models()
        except LLMUnavailableError as exc:
            info = info.model_copy(update={"available": False, "detail": exc.message})
    chosen = registry.model_for(provider_id)
    ids = [m["id"] for m in models]
    if ids and chosen not in ids:
        # The saved model is not offered to this key (renamed, retired, or a
        # free model that went away). Pick the default if offered, else the
        # first free model, else the first one, and say so.
        default = descriptor(provider_id).default_model
        free = [m["id"] for m in models if m.get("free")]
        replacement = default if default in ids else (free[0] if free else ids[0])
        registry.set_model(provider_id, replacement)
        info = info.model_copy(
            update={
                "model": replacement,
                "available": True,
                "detail": (
                    f"Key accepted. '{chosen}' is not offered to this key, so Neo chose "
                    f"'{replacement}'."
                    if chosen
                    else f"Key accepted. Neo chose '{replacement}'."
                ),
            }
        )
    return {
        "provider": registry.describe(provider_id),
        "health": info.model_dump(mode="json"),
        "models": models,
    }


@router.get("/providers/{provider_id}/models", summary="Models a provider offers this key")
async def provider_models(provider_id: str, container: ContainerDep) -> dict[str, Any]:
    registry = container.router.registry
    descriptor(provider_id)
    if not registry.has_key(provider_id):
        raise BadRequestError(f"No API key is saved for {descriptor(provider_id).label}.")
    models = await registry.provider(provider_id).list_models()
    return {"provider": provider_id, "models": models, "model": registry.model_for(provider_id)}


@router.put("/providers/{provider_id}/model", summary="Choose a provider's model")
async def choose_provider_model(
    provider_id: str, body: ModelChoice, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    registry = container.router.registry
    previous = registry.model_for(provider_id)
    model = registry.set_model(provider_id, body.model)
    container.router.invalidate_health()
    _audit(
        container,
        request_id,
        f"llm.model.{provider_id}",
        {"provider": provider_id, "from": previous, "to": model},
    )
    return _hub_state(container)


@router.put("/active", summary="Switch the model Neo answers with")
async def choose_active(
    body: ActiveModel, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    """The AI Workspace model switcher.

    Choosing a local model means "local first". Choosing a cloud model means
    "use this cloud model for every request", which still only happens while
    cloud processing is on and ``cloud:inference`` is granted.
    """
    registry = container.router.registry
    if body.provider in LOCAL_APPS:
        await _choose_local(body.model, container, request_id, provider=body.provider)
        registry.set_mode("local_first")
    else:
        descriptor(body.provider)
        if not registry.has_key(body.provider):
            raise BadRequestError(
                f"Add an API key for {descriptor(body.provider).label} in AI Model Hub first."
            )
        registry.set_model(body.provider, validate_model_id(body.model))
        registry.set_cloud_provider(body.provider)
        registry.set_mode("selected")
    container.router.invalidate_health()
    _audit(
        container,
        request_id,
        "llm.active",
        {"provider": body.provider, "model": body.model.strip()},
    )
    return _hub_state(container)


@router.put("/routing", summary="Set the routing policy")
async def set_routing(
    body: RoutingPolicy, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    registry = container.router.registry
    changed: dict[str, Any] = {}
    if body.mode is not None:
        registry.set_mode(body.mode)
        changed["mode"] = body.mode
    if body.cloud_provider is not None:
        if body.cloud_provider and not registry.has_key(body.cloud_provider):
            raise BadRequestError(
                f"Add an API key for {descriptor(body.cloud_provider).label} first."
            )
        registry.set_cloud_provider(body.cloud_provider)
        changed["cloud_provider"] = body.cloud_provider or None
    if body.fallback is not None:
        # Backups are an explicit, ordered opt-in. Nothing is added for the user.
        changed["fallback"] = registry.set_fallback(body.fallback)
    if changed:
        container.router.invalidate_health()
        _audit(container, request_id, "llm.routing", changed)
    return _hub_state(container)
