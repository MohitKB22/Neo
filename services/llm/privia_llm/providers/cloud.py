"""Cloud provider adapters.

These are never used unless the user explicitly enables cloud processing *and*
grants the ``cloud:inference`` scope. Every adapter speaks the vendor HTTP API
directly with ``httpx``: no vendor SDK, so there is no hidden telemetry and no
transitive dependency surface.

Most providers Neo supports (OpenAI, Google Gemini, Groq, OpenRouter) expose
the same OpenAI-compatible ``/chat/completions`` API, so they share
:class:`OpenAICompatibleProvider` and differ only in base URL, headers, model
listing and how they report quota. Anthropic has its own API.

Errors are normalised so the router can tell *why* a provider failed:

* :class:`~privia_shared.errors.ProviderAuthError` - the key was rejected,
* :class:`~privia_shared.errors.ProviderRateLimitedError` - slow down,
* :class:`~privia_shared.errors.ProviderQuotaExhaustedError` - a daily or billing
  quota is used up,
* :class:`~privia_shared.errors.LLMUnavailableError` - anything else.

No message ever contains the API key or the provider's raw response body.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import AsyncIterator, Sequence
from typing import Any, ClassVar

import httpx

from privia_shared.domain import ModelInfo
from privia_shared.errors import (
    LLMUnavailableError,
    ProviderAuthError,
    ProviderQuotaExhaustedError,
    ProviderRateLimitedError,
)

from ..base import ChatMessage, GenerationOptions, GenerationResult, LLMProvider

#: Phrases that mark a *daily* or billing quota (not a short burst limit) in a
#: 429 body. Matched case-insensitively. A bare "quota" is deliberately absent:
#: Gemini says "exceeded your current quota" for per-minute limits too, and
#: treating those as a used-up day would hide a model that works again in 30 s.
_QUOTA_MARKERS = (
    "perday",
    "per day",
    "per-day",
    "(rpd)",
    "(tpd)",
    "insufficient_quota",
    "insufficient credits",
)
_BAD_KEY_MARKERS = ("api key not valid", "api_key_invalid", "invalid api key", "invalid_api_key")
_RETRY_DELAY = re.compile(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"')
#: Response headers that carry rate-limit state (OpenAI, Groq and others).
_RATE_HEADERS = {
    "x-ratelimit-limit-requests": "requests_limit",
    "x-ratelimit-remaining-requests": "requests_remaining",
    "x-ratelimit-reset-requests": "requests_reset",
    "x-ratelimit-limit-tokens": "tokens_limit",
    "x-ratelimit-remaining-tokens": "tokens_remaining",
    "x-ratelimit-reset-tokens": "tokens_reset",
}


def provider_error(
    vendor: str,
    status: int,
    body: str = "",
    headers: httpx.Headers | dict[str, str] | None = None,
    *,
    model: str | None = None,
) -> LLMUnavailableError:
    """Turn an HTTP failure into the right Neo error, without leaking the body."""
    text = (body or "")[:4000].lower()
    details: dict[str, Any] = {"provider": vendor, "status": status}
    if status in (401, 403) or (status == 400 and any(m in text for m in _BAD_KEY_MARKERS)):
        return ProviderAuthError(
            f"{vendor} rejected the API key. Check it in AI Model Hub.", details=details
        )
    if status == 402 or (status == 429 and any(m in text for m in _QUOTA_MARKERS)):
        return ProviderQuotaExhaustedError(
            f"{vendor} says the quota for this key is used up. It resets on the provider's "
            "schedule, or you can choose another model.",
            details=details,
        )
    if status == 429:
        retry = _retry_after(headers, body)
        if retry is not None:
            details["retry_after_seconds"] = retry
        return ProviderRateLimitedError(
            f"{vendor} is rate limiting requests. Try again shortly.", details=details
        )
    if status == 404:
        if model:
            details["model"] = model
        return LLMUnavailableError(
            f"{vendor} does not offer the model '{model}'." if model else f"{vendor}: not found.",
            details=details,
        )
    if status >= 500:
        return LLMUnavailableError(
            f"{vendor} is having a problem (HTTP {status}).", details=details
        )
    return LLMUnavailableError(f"{vendor} returned HTTP {status}.", details=details)


def _retry_after(headers: httpx.Headers | dict[str, str] | None, body: str) -> float | None:
    if headers is not None:
        value = headers.get("retry-after")
        if value:
            try:
                return max(0.0, float(value))
            except ValueError:
                pass
    match = _RETRY_DELAY.search(body or "")
    return float(match.group(1)) if match else None


class _CloudProvider(LLMProvider):
    location = "cloud"
    sends_data_off_device = True
    #: Human-readable name used in messages and the UI.
    label: ClassVar[str] = "Cloud"
    #: Path for listing models, relative to ``base_url``.
    models_path: ClassVar[str] = "/models"

    def __init__(
        self,
        model: str,
        api_key: str,
        base_url: str,
        *,
        timeout_seconds: float = 90.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(model)
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self._client = client
        self._owns_client = client is None
        #: The last rate-limit figures the provider sent, if any.
        self.last_quota: dict[str, Any] | None = None

    def _headers(self) -> dict[str, str]:  # pragma: no cover - overridden
        raise NotImplementedError

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(self.timeout_seconds),
                headers=self._headers(),
                # Explicit about where the request goes: no environment proxy
                # silently interposing itself on a request the user opted into.
                trust_env=False,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    def _guard(self) -> None:
        if not self.api_key:
            raise ProviderAuthError(
                f"No API key is configured for {self.label}. Add one in AI Model Hub.",
                details={"provider": self.name},
            )
        if not self.model:
            raise LLMUnavailableError(
                f"No {self.label} model is selected. Choose one in AI Model Hub.",
                details={"provider": self.name},
            )

    def _remember_quota(self, headers: httpx.Headers) -> None:
        figures = {name: headers[h] for h, name in _RATE_HEADERS.items() if h in headers}
        if figures:
            self.last_quota = figures

    def _error(self, response: httpx.Response, body: str = "") -> LLMUnavailableError:
        return provider_error(
            self.label, response.status_code, body, response.headers, model=self.model
        )

    def _unreachable(self, exc: Exception) -> LLMUnavailableError:
        if isinstance(exc, httpx.TimeoutException):
            return LLMUnavailableError(
                f"{self.label} did not answer in time.", details={"provider": self.name}
            )
        return LLMUnavailableError(
            f"{self.label} could not be reached ({type(exc).__name__}).",
            details={"provider": self.name},
        )

    # -- model discovery --------------------------------------------------------

    def _is_chat_model(self, model_id: str, entry: dict[str, Any]) -> bool:
        """Whether a listed model can be used for chat. Providers override."""
        return True

    def _describe_model(self, model_id: str, entry: dict[str, Any]) -> dict[str, Any]:
        return {"id": model_id}

    async def list_models(self) -> list[dict[str, Any]]:
        """Models this key can use, as the provider lists them right now."""
        if not self.api_key:
            raise ProviderAuthError(
                f"No API key is configured for {self.label}.", details={"provider": self.name}
            )
        try:
            response = await self._get_client().get(self.models_path, timeout=15.0)
        except httpx.HTTPError as exc:
            raise self._unreachable(exc) from exc
        if response.is_error:
            raise self._error(response, response.text)
        entries = response.json().get("data") or []
        models: list[dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            model_id = str(entry.get("id") or "").removeprefix("models/")
            if model_id and self._is_chat_model(model_id, entry):
                models.append(self._describe_model(model_id, entry))
        return sorted(models, key=lambda m: m["id"])

    async def health_check(self) -> ModelInfo:
        """Cheap key check: listing models costs nothing and proves the key works."""
        if not self.api_key:
            return ModelInfo(
                provider=self.name,
                model=self.model,
                available=False,
                location="cloud",
                detail=f"No API key for {self.label}.",
            )
        started = time.perf_counter()
        try:
            response = await self._get_client().get(self.models_path, timeout=10.0)
        except httpx.HTTPError as exc:
            return self._unavailable(self._unreachable(exc).message)
        if response.is_error:
            return self._unavailable(self._error(response, response.text).message)
        self._remember_quota(response.headers)
        return ModelInfo(
            provider=self.name,
            model=self.model,
            available=bool(self.model),
            location="cloud",
            detail="API key accepted" if self.model else "API key accepted; choose a model.",
            latency_ms=int((time.perf_counter() - started) * 1000),
            quota=self.last_quota,
        )

    def _unavailable(self, detail: str) -> ModelInfo:
        return ModelInfo(
            provider=self.name, model=self.model, available=False, location="cloud", detail=detail
        )


class OpenAICompatibleProvider(_CloudProvider):
    """Any service with an OpenAI-compatible ``/chat/completions`` endpoint."""

    name = "openai"
    label = "OpenAI"

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def _payload(
        self, messages: Sequence[ChatMessage], options: GenerationOptions, stream: bool
    ) -> dict[str, object]:
        payload: dict[str, object] = {
            "model": self.model,
            "messages": [m.to_dict() for m in messages],
            "temperature": options.temperature,
            "max_tokens": options.max_tokens,
            "top_p": options.top_p,
            "stream": stream,
        }
        if options.stop:
            payload["stop"] = list(options.stop)
        if options.json_schema is not None:
            payload["response_format"] = {"type": "json_object"}
        if stream:
            payload["stream_options"] = {"include_usage": True}
        return payload

    async def generate(
        self, messages: Sequence[ChatMessage], options: GenerationOptions | None = None
    ) -> GenerationResult:
        self._guard()
        options = options or GenerationOptions()
        started = time.perf_counter()
        try:
            response = await self._get_client().post(
                "/chat/completions", json=self._payload(messages, options, False)
            )
        except httpx.HTTPError as exc:
            raise self._unreachable(exc) from exc
        self._remember_quota(response.headers)
        if response.is_error:
            raise self._error(response, response.text)
        try:
            data = response.json()
        except ValueError as exc:
            raise LLMUnavailableError(
                f"{self.label} sent a response Neo could not read.",
                details={"provider": self.name},
            ) from exc
        choice = (data.get("choices") or [{}])[0]
        usage = data.get("usage") or {}
        return GenerationResult(
            text=str((choice.get("message") or {}).get("content") or ""),
            model=str(data.get("model") or self.model),
            provider=self.name,
            location=self.location,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
            latency_ms=int((time.perf_counter() - started) * 1000),
            finish_reason=str(choice.get("finish_reason") or "stop"),
        )

    async def stream(
        self, messages: Sequence[ChatMessage], options: GenerationOptions | None = None
    ) -> AsyncIterator[str]:
        self._guard()
        options = options or GenerationOptions()
        try:
            async with self._get_client().stream(
                "POST", "/chat/completions", json=self._payload(messages, options, True)
            ) as response:
                self._remember_quota(response.headers)
                if response.is_error:
                    body = (await response.aread()).decode("utf-8", "replace")
                    raise self._error(response, body)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    body = line[5:].strip()
                    if body == "[DONE]":
                        break
                    try:
                        chunk = json.loads(body)
                    except ValueError:
                        continue
                    if isinstance(chunk, dict) and chunk.get("error"):
                        # Some providers report a failure mid-stream as an event.
                        raise provider_error(
                            self.label, 429 if "rate" in body.lower() else 502, body
                        )
                    choices = chunk.get("choices") or [{}]
                    delta = (choices[0].get("delta") or {}).get("content") if choices else None
                    if delta:
                        yield delta
        except httpx.HTTPError as exc:
            raise self._unreachable(exc) from exc


class OpenAIProvider(OpenAICompatibleProvider):
    """OpenAI itself. Its model list mixes in embedding, audio and image models."""

    name = "openai"
    label = "OpenAI"

    def _is_chat_model(self, model_id: str, entry: dict[str, Any]) -> bool:
        lowered = model_id.lower()
        if any(
            x in lowered
            for x in (
                "embedding",
                "whisper",
                "tts",
                "dall-e",
                "moderation",
                "image",
                "audio",
                "realtime",
                "transcribe",
            )
        ):
            return False
        return lowered.startswith(("gpt", "o1", "o3", "o4", "o5", "chatgpt"))


class GeminiProvider(OpenAICompatibleProvider):
    """Google Gemini through its OpenAI-compatible endpoint.

    On the free tier Google may use prompts and responses to improve its
    products; the Model Hub shows that notice before a key is saved.
    """

    name = "gemini"
    label = "Google Gemini"

    def _is_chat_model(self, model_id: str, entry: dict[str, Any]) -> bool:
        lowered = model_id.lower()
        if not lowered.startswith("gemini"):
            return False
        return not any(
            x in lowered for x in ("embedding", "image", "tts", "live", "native-audio", "aqa")
        )


class GroqProvider(OpenAICompatibleProvider):
    """Groq's OpenAI-compatible API. It reports rate-limit state in headers."""

    name = "groq"
    label = "Groq"

    def _is_chat_model(self, model_id: str, entry: dict[str, Any]) -> bool:
        if entry.get("active") is False:
            return False
        lowered = model_id.lower()
        return not any(x in lowered for x in ("whisper", "tts", "guard", "playai", "orpheus"))

    def _describe_model(self, model_id: str, entry: dict[str, Any]) -> dict[str, Any]:
        info: dict[str, Any] = {"id": model_id}
        if isinstance(entry.get("context_window"), int):
            info["context_window"] = entry["context_window"]
        return info


class OpenRouterProvider(OpenAICompatibleProvider):
    """OpenRouter: one key, many upstream models.

    Models ending in ``:free`` cost nothing but are tightly limited (OpenRouter
    documents 20 requests a minute and a small daily allowance). The health
    check reads ``GET /key``, which reports this key's own limits, so the Model
    Hub shows the provider's figures instead of guessing.
    """

    name = "openrouter"
    label = "OpenRouter"

    def _headers(self) -> dict[str, str]:
        headers = super()._headers()
        # OpenRouter's documented optional attribution headers. No user data.
        headers["HTTP-Referer"] = "https://mohitkb22.github.io/Neo/"
        headers["X-Title"] = "Neo"
        return headers

    def _is_chat_model(self, model_id: str, entry: dict[str, Any]) -> bool:
        arch = entry.get("architecture") or {}
        outputs = arch.get("output_modalities") if isinstance(arch, dict) else None
        return not outputs or "text" in outputs

    def _describe_model(self, model_id: str, entry: dict[str, Any]) -> dict[str, Any]:
        info: dict[str, Any] = {"id": model_id, "free": model_id.endswith(":free")}
        if isinstance(entry.get("context_length"), int):
            info["context_window"] = entry["context_length"]
        return info

    async def health_check(self) -> ModelInfo:
        info = await super().health_check()
        if not info.available and not self.api_key:
            return info
        try:
            response = await self._get_client().get("/key", timeout=10.0)
        except httpx.HTTPError:
            return info
        if response.is_error:
            return info
        data = (response.json() or {}).get("data") or {}
        quota = {
            k: data[k]
            for k in (
                "limit",
                "limit_remaining",
                "limit_reset",
                "usage",
                "usage_daily",
                "is_free_tier",
            )
            if k in data
        }
        if quota:
            info.quota = quota
            self.last_quota = quota
        return info


class AnthropicProvider(_CloudProvider):
    name = "anthropic"
    label = "Anthropic"
    models_path = "/v1/models"

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _split(messages: Sequence[ChatMessage]) -> tuple[str, list[dict[str, str]]]:
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        turns = [m.to_dict() for m in messages if m.role != "system"]
        return system, turns

    def _payload(
        self, messages: Sequence[ChatMessage], options: GenerationOptions, stream: bool
    ) -> dict[str, object]:
        system, turns = self._split(messages)
        payload: dict[str, object] = {
            "model": self.model,
            "messages": turns or [{"role": "user", "content": "Hello"}],
            "max_tokens": options.max_tokens,
            "temperature": options.temperature,
            "stream": stream,
        }
        if system:
            payload["system"] = system
        if options.stop:
            payload["stop_sequences"] = list(options.stop)
        return payload

    async def generate(
        self, messages: Sequence[ChatMessage], options: GenerationOptions | None = None
    ) -> GenerationResult:
        self._guard()
        options = options or GenerationOptions()
        started = time.perf_counter()
        try:
            response = await self._get_client().post(
                "/v1/messages", json=self._payload(messages, options, False)
            )
        except httpx.HTTPError as exc:
            raise self._unreachable(exc) from exc
        if response.is_error:
            raise self._error(response, response.text)
        data = response.json()
        blocks = data.get("content") or []
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        usage = data.get("usage") or {}
        return GenerationResult(
            text=text,
            model=data.get("model", self.model),
            provider=self.name,
            location=self.location,
            prompt_tokens=usage.get("input_tokens"),
            completion_tokens=usage.get("output_tokens"),
            latency_ms=int((time.perf_counter() - started) * 1000),
            finish_reason=str(data.get("stop_reason") or "stop"),
        )

    async def stream(
        self, messages: Sequence[ChatMessage], options: GenerationOptions | None = None
    ) -> AsyncIterator[str]:
        self._guard()
        options = options or GenerationOptions()
        try:
            async with self._get_client().stream(
                "POST", "/v1/messages", json=self._payload(messages, options, True)
            ) as response:
                if response.is_error:
                    body = (await response.aread()).decode("utf-8", "replace")
                    raise self._error(response, body)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    try:
                        chunk = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    if chunk.get("type") == "content_block_delta":
                        text = (chunk.get("delta") or {}).get("text")
                        if text:
                            yield text
                    elif chunk.get("type") == "error":
                        error = chunk.get("error") or {}
                        status = 429 if "overloaded" in str(error.get("type")) else 502
                        raise provider_error(self.label, status, json.dumps(error))
                    elif chunk.get("type") == "message_stop":
                        break
        except httpx.HTTPError as exc:
            raise self._unreachable(exc) from exc
