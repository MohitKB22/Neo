"""Provider registry: which cloud providers Neo knows, their keys and models.

The registry is the only place that reads a provider's API key. Keys come from
Neo's :class:`~privia_security.secrets.SecretStore` first (the OS keychain or
the encrypted local store, written from AI Model Hub), then from the
environment (``GEMINI_API_KEY`` and friends) for headless setups. A key is
never returned by any method here except :meth:`ProviderRegistry._api_key`,
which only the provider factory calls.

Model choices and the routing policy live in the settings table, so they
survive a restart without touching ``.env``.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from privia_shared.config import Settings
from privia_shared.errors import BadRequestError

from .base import LLMProvider
from .providers.cloud import (
    AnthropicProvider,
    GeminiProvider,
    GroqProvider,
    OpenAIProvider,
    OpenRouterProvider,
    _CloudProvider,
)

RoutingMode = Literal["local_first", "selected"]
ROUTING_MODES: tuple[str, ...] = ("local_first", "selected")

#: Settings-table keys. Values are JSON; none of them is ever a secret.
KEY_CLOUD_PROVIDER = "llm.cloud_provider"
KEY_MODE = "llm.routing_mode"
KEY_FALLBACK = "llm.fallback"
_KEY_MODEL = "llm.model.{id}"

#: Model ids are short and printable. Anything else is refused before it is
#: stored or sent to a provider.
MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,159}$")
#: API keys are opaque, but they are never this short, never this long and
#: never contain whitespace or control characters.
_API_KEY = re.compile(r"^[\x21-\x7e]{12,512}$")
#: Reading the encrypted store runs scrypt, so lookups are cached briefly.
#: Saving or removing a key through the registry clears the cache at once.
KEY_CACHE_SECONDS = 60.0


class SettingsStore(Protocol):
    """The slice of the settings repository the registry needs."""

    def get(self, key: str, default: Any = None) -> Any: ...

    def set(self, key: str, value: Any) -> None: ...

    def delete(self, key: str) -> None: ...


class SecretSource(Protocol):
    """The slice of :class:`~privia_security.secrets.SecretStore` used here."""

    def get(self, key: str, default: str | None = None) -> str | None: ...

    def set(self, key: str, value: str) -> Any: ...

    def delete(self, key: str) -> None: ...


class _MemoryStore:
    """Settings store used when no database is wired (tests, scripts)."""

    def __init__(self) -> None:
        self._values: dict[str, Any] = {}

    def get(self, key: str, default: Any = None) -> Any:
        return self._values.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self._values[key] = value

    def delete(self, key: str) -> None:
        self._values.pop(key, None)


@dataclass(frozen=True)
class ProviderDescriptor:
    """Static facts about one cloud provider. Contains no secrets."""

    id: str
    label: str
    factory: type[_CloudProvider]
    #: Settings attribute holding the default base URL.
    base_url_setting: str
    #: Settings attribute read when no key is in the secret store (``.env``).
    env_key_setting: str
    #: Environment variable name shown to people configuring by hand.
    env_var: str
    default_model: str
    key_url: str
    docs_url: str
    #: What happens to data sent there. Shown before a key is saved.
    privacy_note: str
    #: Cost and limits, in plain words. Never a promise of free capacity.
    limits_note: str
    #: Extra warning shown prominently in the Model Hub, if any.
    warning: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)

    @property
    def secret_key(self) -> str:
        return f"llm.{self.id}.api_key"

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "location": "cloud",
            "default_model": self.default_model,
            "env_var": self.env_var,
            "key_url": self.key_url,
            "docs_url": self.docs_url,
            "privacy_note": self.privacy_note,
            "limits_note": self.limits_note,
            "warning": self.warning,
            "tags": list(self.tags),
        }


PROVIDERS: dict[str, ProviderDescriptor] = {
    d.id: d
    for d in (
        ProviderDescriptor(
            id="gemini",
            label="Google Gemini",
            factory=GeminiProvider,
            base_url_setting="gemini_base_url",
            env_key_setting="gemini_api_key",
            env_var="GEMINI_API_KEY",
            default_model="gemini-2.5-flash",
            key_url="https://aistudio.google.com/apikey",
            docs_url="https://ai.google.dev/gemini-api/docs/openai",
            privacy_note=(
                "Your messages are sent to Google. On the free tier Google uses what you send "
                "and the replies to improve its products, and human reviewers may read them."
            ),
            limits_note=(
                "Free tier with per-minute and per-day limits that Google sets per model and "
                "may change. Paid tier is billed per token."
            ),
            warning=(
                "Google asks people not to send sensitive, confidential or personal "
                "information on the free tier."
            ),
            tags=("free tier", "fast"),
        ),
        ProviderDescriptor(
            id="groq",
            label="Groq",
            factory=GroqProvider,
            base_url_setting="groq_base_url",
            env_key_setting="groq_api_key",
            env_var="GROQ_API_KEY",
            default_model="llama-3.3-70b-versatile",
            key_url="https://console.groq.com/keys",
            docs_url="https://console.groq.com/docs/openai",
            privacy_note="Your messages are sent to Groq and handled under Groq's data policy.",
            limits_note=(
                "Free tier with per-minute and per-day request and token limits per model. "
                "Neo shows the limits Groq reports after each call."
            ),
            tags=("free tier", "very fast"),
        ),
        ProviderDescriptor(
            id="openrouter",
            label="OpenRouter",
            factory=OpenRouterProvider,
            base_url_setting="openrouter_base_url",
            env_key_setting="openrouter_api_key",
            env_var="OPENROUTER_API_KEY",
            default_model="",
            key_url="https://openrouter.ai/settings/keys",
            docs_url="https://openrouter.ai/docs/quickstart",
            privacy_note=(
                "Your messages are sent to OpenRouter and on to the company that runs the "
                "model you pick. Both data policies apply, and some free models log prompts."
            ),
            limits_note=(
                "Models ending in :free cost nothing but allow few requests a minute and a "
                "small daily allowance. Other models are billed from your credits."
            ),
            tags=("many models", "free models"),
        ),
        ProviderDescriptor(
            id="openai",
            label="OpenAI",
            factory=OpenAIProvider,
            base_url_setting="openai_base_url",
            env_key_setting="openai_api_key",
            env_var="OPENAI_API_KEY",
            default_model="gpt-4o-mini",
            key_url="https://platform.openai.com/api-keys",
            docs_url="https://platform.openai.com/docs/api-reference/chat",
            privacy_note="Your messages are sent to OpenAI and handled under its API data policy.",
            limits_note="Paid and billed per token. Limits depend on your account tier.",
            tags=("paid",),
        ),
        ProviderDescriptor(
            id="anthropic",
            label="Anthropic",
            factory=AnthropicProvider,
            base_url_setting="anthropic_base_url",
            env_key_setting="anthropic_api_key",
            env_var="ANTHROPIC_API_KEY",
            default_model="claude-sonnet-4-20250514",
            key_url="https://console.anthropic.com/settings/keys",
            docs_url="https://docs.claude.com/en/api/messages",
            privacy_note=(
                "Your messages are sent to Anthropic and handled under its API data policy."
            ),
            limits_note="Paid and billed per token. Limits depend on your account tier.",
            tags=("paid",),
        ),
    )
}


def descriptor(provider_id: str) -> ProviderDescriptor:
    try:
        return PROVIDERS[provider_id]
    except KeyError:
        raise BadRequestError(
            f"Unknown model provider '{provider_id}'.",
            details={"known": sorted(PROVIDERS)},
        ) from None


def validate_model_id(model: str) -> str:
    model = model.strip()
    if not MODEL_ID.match(model):
        raise BadRequestError("That does not look like a model name.")
    return model


class ProviderRegistry:
    """Keys, models and routing policy for the cloud providers.

    Provider instances are cached per (provider, model) and rebuilt when the
    key changes, so switching models at runtime is cheap and a new key takes
    effect on the next request without a restart.
    """

    def __init__(
        self,
        settings: Settings,
        secrets: SecretSource | None = None,
        store: SettingsStore | None = None,
    ) -> None:
        self.settings = settings
        self.secrets = secrets
        self.store: SettingsStore = store if store is not None else _MemoryStore()
        self._instances: dict[tuple[str, str], tuple[str, _CloudProvider]] = {}
        self._retired: list[_CloudProvider] = []
        self._key_cache: dict[str, tuple[float, str]] = {}

    # -- keys -------------------------------------------------------------------

    def key_source(self, provider_id: str) -> Literal["secret_store", "environment"] | None:
        """Where this provider's key comes from, without revealing it."""
        d = descriptor(provider_id)
        if self._stored_key(d):
            return "secret_store"
        if getattr(self.settings, d.env_key_setting, ""):
            return "environment"
        return None

    def has_key(self, provider_id: str) -> bool:
        return self.key_source(provider_id) is not None

    def _stored_key(self, d: ProviderDescriptor) -> str:
        if self.secrets is None:
            return ""
        now = time.monotonic()
        cached = self._key_cache.get(d.secret_key)
        if cached is not None and now - cached[0] < KEY_CACHE_SECONDS:
            return cached[1]
        try:
            value = self.secrets.get(d.secret_key) or ""
        except Exception:
            # A broken keychain must not take routing down with it; the key
            # simply counts as absent.
            value = ""
        self._key_cache[d.secret_key] = (now, value)
        return value

    def _api_key(self, provider_id: str) -> str:
        d = descriptor(provider_id)
        return self._stored_key(d) or str(getattr(self.settings, d.env_key_setting, "") or "")

    def backend_key(self, provider_id: str) -> str:
        """The key itself, for a backend component that calls the provider directly.

        Only the voice agent's Gemini Live connection uses this; it runs in the
        backend, so the key never reaches the desktop window. No API route
        returns what this returns.
        """
        return self._api_key(provider_id)

    def set_key(self, provider_id: str, api_key: str) -> str:
        """Store a key in the secret store. Returns the backend name, never the key."""
        d = descriptor(provider_id)
        api_key = api_key.strip()
        if not _API_KEY.match(api_key):
            raise BadRequestError(
                "That does not look like an API key. Paste the whole key, with no spaces."
            )
        if self.secrets is None:
            raise BadRequestError("No secret store is available to keep the key.")
        ref = self.secrets.set(d.secret_key, api_key)
        self._key_cache.pop(d.secret_key, None)
        self._drop(provider_id)
        return str(getattr(ref, "backend", "secret_store"))

    def delete_key(self, provider_id: str) -> None:
        d = descriptor(provider_id)
        if self.secrets is not None:
            self.secrets.delete(d.secret_key)
        self._key_cache.pop(d.secret_key, None)
        self._drop(provider_id)

    # -- models -----------------------------------------------------------------

    def model_for(self, provider_id: str) -> str:
        d = descriptor(provider_id)
        chosen = self.store.get(_KEY_MODEL.format(id=provider_id))
        if isinstance(chosen, str) and chosen:
            return chosen
        if provider_id == self.settings.cloud_llm_provider and self.settings.cloud_llm_model:
            return self.settings.cloud_llm_model
        return d.default_model

    def set_model(self, provider_id: str, model: str) -> str:
        descriptor(provider_id)
        model = validate_model_id(model)
        self.store.set(_KEY_MODEL.format(id=provider_id), model)
        return model

    # -- policy -----------------------------------------------------------------

    @property
    def cloud_provider_id(self) -> str:
        """The cloud provider Neo uses when it uses the cloud ("" for none)."""
        chosen = self.store.get(KEY_CLOUD_PROVIDER)
        if isinstance(chosen, str) and chosen in PROVIDERS:
            return chosen
        if chosen == "":
            return ""
        return self.settings.cloud_llm_provider or ""

    def set_cloud_provider(self, provider_id: str) -> None:
        if provider_id:
            descriptor(provider_id)
        self.store.set(KEY_CLOUD_PROVIDER, provider_id)

    @property
    def mode(self) -> RoutingMode:
        value = self.store.get(KEY_MODE)
        return "selected" if value == "selected" else "local_first"

    def set_mode(self, mode: str) -> None:
        if mode not in ROUTING_MODES:
            raise BadRequestError(
                f"Unknown routing mode '{mode}'.", details={"modes": list(ROUTING_MODES)}
            )
        self.store.set(KEY_MODE, mode)

    @property
    def fallback(self) -> list[str]:
        """Cloud providers the user allowed as backups, in order. Empty by default."""
        value = self.store.get(KEY_FALLBACK)
        if not isinstance(value, list):
            return []
        return [p for p in value if isinstance(p, str) and p in PROVIDERS]

    def set_fallback(self, providers: list[str]) -> list[str]:
        cleaned: list[str] = []
        for provider_id in providers:
            descriptor(provider_id)
            if provider_id not in cleaned:
                cleaned.append(provider_id)
        self.store.set(KEY_FALLBACK, cleaned)
        return cleaned

    # -- instances --------------------------------------------------------------

    def provider(self, provider_id: str, model: str | None = None) -> _CloudProvider:
        """A ready provider for ``provider_id``. Cheap: instances are cached."""
        d = descriptor(provider_id)
        model = model or self.model_for(provider_id)
        key = self._api_key(provider_id)
        cached = self._instances.get((provider_id, model))
        if cached is not None and cached[0] == _fingerprint(key):
            return cached[1]
        if cached is not None:
            self._retired.append(cached[1])
        instance = d.factory(
            model,
            key,
            str(getattr(self.settings, d.base_url_setting)),
            timeout_seconds=self.settings.llm_timeout_seconds,
        )
        self._instances[(provider_id, model)] = (_fingerprint(key), instance)
        return instance

    def active_cloud(self) -> _CloudProvider | None:
        """The selected cloud provider, if one is chosen and has a key."""
        provider_id = self.cloud_provider_id
        if not provider_id or not self.has_key(provider_id):
            return None
        return self.provider(provider_id)

    def fallback_providers(self, exclude: str = "") -> list[LLMProvider]:
        """Backup cloud providers the user ticked that have a key, in order."""
        return [self.provider(p) for p in self.fallback if p != exclude and self.has_key(p)]

    def _drop(self, provider_id: str) -> None:
        for key in [k for k in self._instances if k[0] == provider_id]:
            self._retired.append(self._instances.pop(key)[1])

    async def close(self) -> None:
        for instance in [*self._retired, *(v[1] for v in self._instances.values())]:
            await instance.close()
        self._retired.clear()
        self._instances.clear()

    # -- description ------------------------------------------------------------

    def describe(self, provider_id: str) -> dict[str, Any]:
        d = descriptor(provider_id)
        return {
            **d.public(),
            "configured": self.has_key(provider_id),
            "key_source": self.key_source(provider_id),
            "model": self.model_for(provider_id),
            "selected": provider_id == self.cloud_provider_id,
            "fallback": provider_id in self.fallback,
        }

    def policy(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "cloud_provider": self.cloud_provider_id or None,
            "fallback": self.fallback,
        }


def _fingerprint(key: str) -> str:
    """A non-reversible tag that changes when the key changes. Never logged."""
    import hashlib

    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
