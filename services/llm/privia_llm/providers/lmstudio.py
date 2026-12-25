"""LM Studio provider: a second fully local option, next to Ollama.

LM Studio serves the models it has downloaded through an OpenAI-style API on
this computer (``http://127.0.0.1:1234/v1`` by default), so nothing leaves the
machine. Its server is started in LM Studio (Developer, Start server) or with
``lms server start``.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx

from privia_shared.domain import ModelInfo
from privia_shared.errors import LLMUnavailableError

from ..base import ChatMessage, GenerationOptions, GenerationResult, LLMProvider

START_HINT = "Open LM Studio and start its local server (Developer, Start server)."


class LMStudioProvider(LLMProvider):
    name = "lmstudio"
    location = "local"
    sends_data_off_device = False

    def __init__(
        self,
        model: str,
        base_url: str = "http://127.0.0.1:1234",
        *,
        timeout_seconds: float = 90.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(model)
        self.base_url = base_url.rstrip("/").removesuffix("/v1")
        self.timeout_seconds = timeout_seconds
        self._client = client
        self._owns_client = client is None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(self.timeout_seconds),
                # Loopback only: never send prompts through a proxy from the environment.
                trust_env=False,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    def _payload(
        self,
        messages: Sequence[ChatMessage],
        options: GenerationOptions,
        stream: bool,
        *,
        structured: bool = True,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [m.to_dict() for m in messages],
            "stream": stream,
            "temperature": options.temperature,
            "top_p": options.top_p,
            "max_tokens": options.max_tokens,
        }
        if options.stop:
            payload["stop"] = list(options.stop)
        if options.seed is not None:
            payload["seed"] = options.seed
        if structured and options.json_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "neo_output", "schema": options.json_schema},
            }
        return payload

    async def _post(self, payload: dict[str, Any]) -> httpx.Response:
        try:
            response = await self._get_client().post("/v1/chat/completions", json=payload)
        except httpx.ConnectError as exc:
            raise LLMUnavailableError(
                f"LM Studio is not reachable at {self.base_url}. {START_HINT}",
                details={"base_url": self.base_url},
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMUnavailableError(
                f"The local model did not respond ({type(exc).__name__})."
            ) from exc
        return response

    async def generate(
        self, messages: Sequence[ChatMessage], options: GenerationOptions | None = None
    ) -> GenerationResult:
        options = options or GenerationOptions()
        started = time.perf_counter()
        response = await self._post(self._payload(messages, options, stream=False))
        if response.status_code == 400 and options.json_schema is not None:
            # Some models cannot follow a schema; ask for plain text and let the
            # caller's JSON extraction and validation do the rest.
            response = await self._post(
                self._payload(messages, options, stream=False, structured=False)
            )
        if response.status_code >= 400:
            raise LLMUnavailableError(
                _describe_status(response, self.model), details={"status": response.status_code}
            )
        data = response.json()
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
        options = options or GenerationOptions()
        payload = self._payload(messages, options, stream=True, structured=False)
        try:
            async with self._get_client().stream(
                "POST", "/v1/chat/completions", json=payload
            ) as response:
                if response.status_code >= 400:
                    await response.aread()
                    raise LLMUnavailableError(_describe_status(response, self.model))
                async for line in response.aiter_lines():
                    line = line.strip()
                    if not line.startswith("data:"):
                        continue
                    body = line[5:].strip()
                    if body == "[DONE]":
                        break
                    try:
                        chunk = json.loads(body)
                    except ValueError:
                        continue
                    delta = ((chunk.get("choices") or [{}])[0].get("delta") or {}).get("content")
                    if delta:
                        yield str(delta)
        except httpx.ConnectError as exc:
            raise LLMUnavailableError(
                f"LM Studio is not reachable at {self.base_url}. {START_HINT}",
                details={"base_url": self.base_url},
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMUnavailableError(
                f"The local model stream failed ({type(exc).__name__})."
            ) from exc

    async def list_models(self) -> list[str]:
        """Models LM Studio offers (its downloaded models; embedding models left out)."""
        try:
            response = await self._get_client().get("/v1/models", timeout=5.0)
            response.raise_for_status()
            rows = response.json().get("data", [])
        except Exception:
            return []
        return [
            str(row.get("id"))
            for row in rows
            if row.get("id") and "embed" not in str(row.get("id")).lower()
        ]

    async def health_check(self) -> ModelInfo:
        started = time.perf_counter()
        try:
            response = await self._get_client().get("/v1/models", timeout=5.0)
            response.raise_for_status()
            models = [
                str(r.get("id"))
                for r in response.json().get("data", [])
                if r.get("id") and "embed" not in str(r.get("id")).lower()
            ]
        except Exception as exc:
            return ModelInfo(
                provider=self.name,
                model=self.model,
                available=False,
                location=self.location,
                detail=(
                    f"LM Studio is not running at {self.base_url}. ({type(exc).__name__}) "
                    f"{START_HINT} Neo still works with its offline planner."
                ),
            )
        latency = int((time.perf_counter() - started) * 1000)
        if not models:
            return ModelInfo(
                provider=self.name,
                model=self.model,
                available=False,
                location=self.location,
                detail="LM Studio is running but has no models. Download one in LM Studio.",
                latency_ms=latency,
            )
        if self.model not in models:
            return ModelInfo(
                provider=self.name,
                model=self.model,
                available=False,
                location=self.location,
                detail=(
                    f"LM Studio does not have '{self.model}'. Choose one of its "
                    f"{len(models)} model(s) in Settings."
                ),
                latency_ms=latency,
            )
        return ModelInfo(
            provider=self.name,
            model=self.model,
            available=True,
            location=self.location,
            detail=f"{len(models)} model(s) in LM Studio",
            latency_ms=latency,
        )


def _describe_status(response: httpx.Response, model: str) -> str:
    status = response.status_code
    try:
        message = str((response.json().get("error") or {}).get("message") or "")
    except ValueError:
        message = ""
    if status == 404 or "not found" in message.lower():
        return f"LM Studio does not have '{model}'. Download or load it in LM Studio."
    if message:
        return f"LM Studio returned HTTP {status}: {message[:200]}"
    return f"LM Studio returned HTTP {status}."
