"""A provider that moves to the next one when the current one cannot answer.

The router builds a chain only from providers the user already allowed: the
cloud provider they selected, the backups they ticked in AI Model Hub (empty
by default), and finally the local model, which keeps data on the device. A
chain never adds a cloud provider on its own.

Behaviour, per call:

* A rate limit (HTTP 429 that is not a used-up daily quota) is retried once on
  the same provider after the delay the provider asked for, capped at a few
  seconds.
* A rejected key, a used-up quota, a missing model or an outage moves to the
  next stage. Every switch is reported through ``listener`` so the user sees it
  and it lands in Activity.
* A schema failure (:class:`LLMInvalidOutputError`) is not a provider failure
  and is never retried on another provider.
* A stream that already produced text is never switched mid-reply: splicing two
  models' text would be worse than an honest error.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from functools import partial
from typing import Any, TypeVar

from privia_shared.domain import ModelInfo
from privia_shared.errors import (
    LLMUnavailableError,
    ProviderAuthError,
    ProviderQuotaExhaustedError,
    ProviderRateLimitedError,
)

from .base import ChatMessage, GenerationOptions, GenerationResult, LLMProvider

T = TypeVar("T")
Listener = Callable[[dict[str, Any]], None]

#: Longest Neo waits before its one retry after a rate limit.
MAX_RETRY_WAIT_SECONDS = 8.0
DEFAULT_RETRY_WAIT_SECONDS = 2.0


def failure_reason(exc: LLMUnavailableError) -> str:
    if isinstance(exc, ProviderQuotaExhaustedError):
        return "quota_exhausted"
    if isinstance(exc, ProviderRateLimitedError):
        return "rate_limited"
    if isinstance(exc, ProviderAuthError):
        return "auth"
    return "unavailable"


def _describe(provider: LLMProvider) -> str:
    return f"{provider.name}:{provider.model}"


def _label(provider: LLMProvider) -> str:
    return str(getattr(provider, "label", provider.name))


class ProviderChain(LLMProvider):
    """Tries each stage in order; see the module docstring for the rules."""

    def __init__(
        self,
        stages: Sequence[LLMProvider],
        *,
        listener: Listener | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if not stages:
            raise ValueError("A provider chain needs at least one stage.")
        super().__init__(stages[0].model)
        self.stages = list(stages)
        self.listener = listener
        self._sleep = sleep
        self._index = 0
        #: Switches made so far, for the run record.
        self.switches: list[dict[str, Any]] = []

    # The chain reports whichever stage is answering now.

    @property
    def current(self) -> LLMProvider:
        return self.stages[self._index]

    @property  # type: ignore[override]
    def name(self) -> str:
        return self.current.name

    @name.setter
    def name(self, value: str) -> None:  # pragma: no cover - set by the base class only
        return None

    @property  # type: ignore[override]
    def model(self) -> str:
        return self.current.model

    @model.setter
    def model(self, value: str) -> None:
        # LLMProvider.__init__ assigns the model; the chain reads it from stages.
        return None

    @property  # type: ignore[override]
    def location(self) -> str:
        return self.current.location

    @location.setter
    def location(self, value: str) -> None:  # pragma: no cover - never assigned
        return None

    @property  # type: ignore[override]
    def sends_data_off_device(self) -> bool:
        return any(s.sends_data_off_device for s in self.stages[self._index :])

    @sends_data_off_device.setter
    def sends_data_off_device(self, value: bool) -> None:  # pragma: no cover - never assigned
        return None

    @property
    def label(self) -> str:
        return _label(self.current)

    # -- switching -------------------------------------------------------------

    def _advance(self, exc: LLMUnavailableError) -> bool:
        """Move to the next stage. False when there is none."""
        if self._index + 1 >= len(self.stages):
            return False
        failed = self.current
        self._index += 1
        nxt = self.current
        reason = failure_reason(exc)
        stays_local = not nxt.sends_data_off_device
        why = {
            "quota_exhausted": "its quota is used up",
            "rate_limited": "it is rate limiting requests",
            "auth": "it rejected the API key",
            "unavailable": "it could not answer",
        }[reason]
        message = f"{_label(failed)} could not be used ({why}). Switched to {_label(nxt)}"
        message += (
            ", which runs on this device."
            if stays_local
            else ", a backup you allowed in AI Model Hub."
        )
        event = {
            "type": "model_switch",
            "from": _describe(failed),
            "to": _describe(nxt),
            "reason": reason,
            "to_location": nxt.location,
            "message": message,
        }
        self.switches.append(event)
        if self.listener is not None:
            self.listener(event)
        return True

    async def _retrying(self, call: Callable[[], Awaitable[T]]) -> T:
        try:
            return await call()
        except ProviderRateLimitedError as exc:
            wait = exc.retry_after if exc.retry_after is not None else DEFAULT_RETRY_WAIT_SECONDS
            if wait > MAX_RETRY_WAIT_SECONDS:
                raise
            await self._sleep(wait)
            return await call()

    # -- LLMProvider -------------------------------------------------------------

    async def generate(
        self, messages: Sequence[ChatMessage], options: GenerationOptions | None = None
    ) -> GenerationResult:
        while True:
            stage = self.current
            try:
                return await self._retrying(partial(stage.generate, messages, options))
            except LLMUnavailableError as exc:
                if not self._advance(exc):
                    raise

    async def stream(
        self, messages: Sequence[ChatMessage], options: GenerationOptions | None = None
    ) -> AsyncIterator[str]:
        retried = False
        while True:
            stage = self.current
            produced = False
            try:
                async for chunk in stage.stream(messages, options):
                    produced = True
                    yield chunk
                return
            except ProviderRateLimitedError as exc:
                if produced:
                    raise
                wait = (
                    exc.retry_after if exc.retry_after is not None else DEFAULT_RETRY_WAIT_SECONDS
                )
                if not retried and wait <= MAX_RETRY_WAIT_SECONDS:
                    retried = True
                    await self._sleep(wait)
                    continue
                if not self._advance(exc):
                    raise
                retried = False
            except LLMUnavailableError as exc:
                if produced or not self._advance(exc):
                    raise
                retried = False

    async def health_check(self) -> ModelInfo:
        return await self.current.health_check()

    async def close(self) -> None:
        # Stages belong to the router and the registry, which close them.
        return None
