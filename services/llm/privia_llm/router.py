"""Model routing.

The router owns one decision: *which model handles this request, and does that
mean data leaves the machine?*

Rules, in order:

1. Cloud is used only when the user enabled it **and** granted
   ``cloud:inference``. Configuration alone is never enough, and neither is a
   saved API key.
2. In ``local_first`` mode (the default) a healthy local model always answers.
   The selected cloud model is used only when the local model is unavailable.
3. In ``selected`` mode the cloud model chosen in AI Model Hub answers every
   request while rule 1 holds; when it does not, the request stays local.
4. When a cloud model fails (quota, rate limit, rejected key, outage), Neo
   moves only to backups the user ticked in AI Model Hub, then to the local
   model. It never picks another cloud provider by itself.
5. If nothing else can answer, the deterministic offline planner runs. Neo
   degrades; it does not fail.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from privia_security.policy import PermissionEngine
from privia_shared.config import Settings
from privia_shared.domain import ModelInfo
from privia_shared.enums import PermissionDecision, ProcessingLocation, RiskLevel, Scope
from privia_shared.errors import CloudDisabledError
from privia_shared.permissions import PolicyRequest

from .base import LLMProvider
from .chain import Listener, ProviderChain
from .providers.heuristic import HeuristicProvider
from .providers.lmstudio import LMStudioProvider
from .providers.ollama import OllamaProvider
from .registry import ProviderRegistry

#: How long a health probe result is trusted before being re-checked.
HEALTH_TTL_SECONDS = 30.0


@dataclass
class RouteDecision:
    provider: LLMProvider
    location: ProcessingLocation
    reason: str
    degraded: bool = False


class LLMRouter:
    """Chooses a provider per request and reports the privacy consequence."""

    def __init__(
        self,
        settings: Settings,
        permissions: PermissionEngine,
        *,
        local: LLMProvider | None = None,
        cloud: LLMProvider | None = None,
        fallback: LLMProvider | None = None,
        registry: ProviderRegistry | None = None,
    ) -> None:
        self.settings = settings
        self.permissions = permissions
        self.local = local if local is not None else build_local_provider(settings)
        self.registry = registry if registry is not None else ProviderRegistry(settings)
        #: A cloud provider passed in directly (tests, embedding) wins over the
        #: registry's selection.
        self._pinned_cloud = cloud
        self.fallback = fallback or HeuristicProvider()
        self._local_health: tuple[float, ModelInfo] | None = None
        self._cloud_health: tuple[float, ModelInfo] | None = None
        self._lock = asyncio.Lock()
        #: Local providers switched away from, closed with the router.
        self._retired: list[LLMProvider] = []

    # -- health ---------------------------------------------------------------

    async def local_health(self, *, force: bool = False) -> ModelInfo:
        now = time.monotonic()
        if not force and self._local_health and now - self._local_health[0] < HEALTH_TTL_SECONDS:
            return self._local_health[1]
        info = await self.local.health_check()
        self._local_health = (now, info)
        return info

    @property
    def cloud(self) -> LLMProvider | None:
        """The cloud provider Neo would use now, if any. Never contacted here."""
        if self._pinned_cloud is not None:
            return self._pinned_cloud
        return self.registry.active_cloud()

    async def cloud_health(self, *, force: bool = False) -> ModelInfo | None:
        cloud = self.cloud
        if cloud is None:
            return None
        if not self.settings.cloud_processing_enabled and not force:
            # While cloud processing is off Neo does not contact the provider
            # at all, not even to check the key. AI Model Hub's Test button
            # does that on request.
            return ModelInfo(
                provider=cloud.name,
                model=cloud.model,
                available=False,
                location="cloud",
                detail="Cloud processing is off.",
            )
        now = time.monotonic()
        cached = self._cloud_health
        if (
            not force
            and cached
            and now - cached[0] < HEALTH_TTL_SECONDS
            and (cached[1].provider, cached[1].model) == (cloud.name, cloud.model)
        ):
            return cached[1]
        info = await cloud.health_check()
        self._cloud_health = (now, info)
        return info

    def invalidate_health(self) -> None:
        self._local_health = None
        self._cloud_health = None

    # -- model selection ------------------------------------------------------

    async def installed_local_models(self) -> list[str]:
        """Models the local runtime has installed. Empty when it is not reachable."""
        lister = getattr(self.local, "list_models", None)
        if lister is None:
            return []
        models: list[str] = await lister()
        return sorted(m for m in models if m)

    def set_local_model(self, model: str) -> None:
        """Switch the local model for every later request."""
        self.local.model = model
        self.invalidate_health()

    def set_local_provider(self, provider: str, model: str) -> None:
        """Switch the local app (Ollama or LM Studio) and its model."""
        if provider == self.local.name:
            self.set_local_model(model)
            return
        self._retired.append(self.local)
        self.local = local_provider_for(provider, model, self.settings)
        self.invalidate_health()

    # -- routing --------------------------------------------------------------

    async def route(
        self,
        *,
        session_id: str,
        prefer: ProcessingLocation | None = None,
        cloud_enabled_override: bool | None = None,
        listener: Listener | None = None,
        local_only: bool = False,
    ) -> RouteDecision:
        """Pick the provider for one request.

        ``listener`` receives an event whenever a cloud provider fails and the
        request moves to a backup or to the local model.

        ``local_only`` is for requests that carry the user's private data (their
        databases, their memories): the local model answers, or the offline
        engine does. No cloud provider is considered, whatever AI Model Hub says.
        """
        if local_only:
            local_health = await self.local_health()
            if local_health.available:
                return RouteDecision(
                    self.local,
                    ProcessingLocation.LOCAL,
                    "Your own data stays on this computer.",
                )
            return RouteDecision(
                self.fallback,
                ProcessingLocation.LOCAL,
                local_health.detail or "No local model is running; using the offline planner.",
                degraded=True,
            )
        cloud_enabled = (
            self.settings.cloud_processing_enabled
            if cloud_enabled_override is None
            else cloud_enabled_override
        )
        cloud = self.cloud

        if prefer is ProcessingLocation.CLOUD:
            decision = self._cloud_permission(session_id)
            if not cloud_enabled:
                raise CloudDisabledError(
                    "Cloud processing is switched off. Turn it on in the Privacy Center first."
                )
            if decision is not PermissionDecision.ALLOW:
                raise CloudDisabledError(
                    "Sending this to a cloud provider needs your permission first.",
                    details={"scope": Scope.CLOUD_INFERENCE.value, "decision": str(decision)},
                )
            if cloud is None:
                raise CloudDisabledError(
                    "No cloud model is selected. Choose one in AI Model Hub first."
                )
            health = await self.cloud_health()
            if health is None or not health.available:
                raise CloudDisabledError(
                    health.detail if health else "The cloud provider is not reachable."
                )
            return RouteDecision(
                self._cloud_chain(cloud, listener),
                ProcessingLocation.CLOUD,
                "You asked for cloud.",
            )

        cloud_allowed = (
            cloud_enabled
            and cloud is not None
            and self._cloud_permission(session_id) is PermissionDecision.ALLOW
        )

        # In "selected" mode the chosen cloud model answers, but only while cloud
        # is allowed; otherwise the request quietly stays on the device.
        if self.registry.mode == "selected" and cloud_allowed and cloud is not None:
            return RouteDecision(
                self._cloud_chain(cloud, listener),
                ProcessingLocation.CLOUD,
                f"You chose {_label(cloud)} for every request in AI Model Hub.",
            )

        local_health = await self.local_health()
        if local_health.available:
            return RouteDecision(self.local, ProcessingLocation.LOCAL, "Local model is available.")

        if cloud_allowed and cloud is not None:
            cloud_health = await self.cloud_health()
            if cloud_health and cloud_health.available:
                return RouteDecision(
                    self._cloud_chain(cloud, listener, include_local=False),
                    ProcessingLocation.CLOUD,
                    "The local model is unavailable and you allowed cloud processing.",
                )

        return RouteDecision(
            self.fallback,
            ProcessingLocation.LOCAL,
            local_health.detail or "No language model is available; using the offline planner.",
            degraded=True,
        )

    def _cloud_chain(
        self, primary: LLMProvider, listener: Listener | None, *, include_local: bool = True
    ) -> ProviderChain:
        """The selected cloud model, the user's ticked backups, then local."""
        stages: list[LLMProvider] = [primary]
        if self._pinned_cloud is None:
            stages.extend(self.registry.fallback_providers(exclude=primary.name))
        if include_local:
            stages.append(self.local)
        return ProviderChain(stages, listener=listener)

    def _cloud_permission(self, session_id: str) -> PermissionDecision:
        result = self.permissions.evaluate(
            PolicyRequest(
                session_id=session_id,
                tool_name="llm.cloud",
                scopes=(Scope.CLOUD_INFERENCE,),
                risk_level=RiskLevel.HIGH,
                requires_confirmation=True,
            )
        )
        return result.decision

    # -- lifecycle ------------------------------------------------------------

    async def close(self) -> None:
        for provider in (self.local, self._pinned_cloud, self.fallback, *self._retired):
            if provider is not None:
                await provider.close()
        await self.registry.close()

    async def describe(self) -> dict[str, object]:
        local = await self.local_health()
        cloud = await self.cloud_health()
        return {
            "local": local.model_dump(mode="json"),
            "cloud": cloud.model_dump(mode="json") if cloud else None,
            "fallback": "offline rule engine (always available)",
            "cloud_enabled": self.settings.cloud_processing_enabled,
            "routing": self.registry.policy(),
        }

    def data_leaves_device(self) -> bool:
        """Whether a request could reach a cloud provider right now."""
        return bool(self.settings.cloud_processing_enabled and self.cloud is not None)


def build_local_provider(settings: Settings) -> LLMProvider:
    return local_provider_for(settings.local_llm_provider, settings.local_llm_model, settings)


def local_provider_for(provider: str, model: str, settings: Settings) -> LLMProvider:
    """The local provider for ``provider``: Ollama, LM Studio or the offline planner."""
    if provider == "heuristic":
        return HeuristicProvider()
    if provider == "lmstudio":
        return LMStudioProvider(
            model, settings.lmstudio_base_url, timeout_seconds=settings.llm_timeout_seconds
        )
    return OllamaProvider(
        model,
        settings.ollama_base_url,
        timeout_seconds=settings.llm_timeout_seconds,
    )


def build_cloud_provider(settings: Settings) -> LLMProvider | None:
    """The cloud provider configured in the environment, if any.

    Kept for scripts and backwards compatibility. The app itself uses
    :class:`~privia_llm.registry.ProviderRegistry`, which also reads keys
    saved in AI Model Hub.
    """
    if not settings.cloud_llm_provider:
        return None
    return ProviderRegistry(settings).provider(settings.cloud_llm_provider)


def _label(provider: LLMProvider) -> str:
    return str(getattr(provider, "label", provider.name))
