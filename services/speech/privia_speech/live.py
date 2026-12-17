"""Gemini Live: real-time spoken conversation over Google's WebSocket API.

PRIVIA's backend holds this connection, never the desktop window, so the API
key stays in the backend. The desktop streams microphone audio to the backend;
the backend relays it here and relays the spoken reply back.

Protocol facts (Gemini Developer API, checked 6 Dec 2026):

* endpoint ``wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent``
  with the key in the ``key`` query parameter;
* the first client message is ``setup``; wait for ``setupComplete``;
* audio in: ``realtimeInput.audio`` with ``mimeType`` ``audio/pcm;rate=16000``
  (16-bit little-endian mono);
* audio out: ``serverContent.modelTurn.parts[].inlineData`` (16-bit PCM, 24 kHz
  unless the part's mime type says otherwise);
* ``serverContent.interrupted`` when the person talks over the reply;
* ``toolCall.functionCalls[]`` (``id``, ``name``, ``args``), answered with
  ``toolResponse.functionResponses[]`` (``id``, ``name``, ``response``).

Error text from this module never contains the key or the URL: websockets'
own exceptions can quote the URI, so they are mapped, never stringified.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlencode

import httpx

from privia_shared.tls import client_context

LIVE_URL = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)
MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
#: Free-tier Live models on the Gemini Developer API (Google's pricing page,
#: Dec 2026). The first is the default; PRIVIA lists what a key can really use.
FREE_LIVE_MODELS = (
    "gemini-3.1-flash-live-preview",
    "gemini-2.5-flash-native-audio-preview-12-2025",
)
DEFAULT_LIVE_MODEL = FREE_LIVE_MODELS[0]
#: Google's prebuilt voices that every Live model offers.
VOICES = ("Puck", "Charon", "Kore", "Fenrir", "Aoede", "Leda", "Orus", "Zephyr")
INPUT_MIME = "audio/pcm;rate=16000"
DEFAULT_OUTPUT_RATE = 24_000
SETUP_TIMEOUT_SECONDS = 15.0
MAX_MESSAGE_BYTES = 16 * 1024 * 1024
_RATE = re.compile(r"rate=(\d{4,6})")


class LiveConnection(Protocol):
    async def send(self, message: str) -> None: ...

    async def recv(self) -> str | bytes: ...

    async def close(self) -> None: ...


Connector = Callable[[str], Awaitable[LiveConnection]]


class LiveError(Exception):
    """A Live session failed. ``kind`` is auth, quota, model, network or closed."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message


async def default_connector(url: str) -> LiveConnection:
    from websockets.asyncio.client import connect

    try:
        # proxy=None: PRIVIA's own HTTP clients ignore environment proxies too, so
        # nothing silently interposes itself on a connection the user opted into.
        # The packaged macOS app has no usable system certificate store, so wss://
        # gets a context that carries its own (privia_shared.tls). websockets
        # refuses an ssl argument for plain ws://, which only the tests use.
        tls = client_context() if url.startswith("wss://") else None
        connection = await connect(
            url,
            ssl=tls,
            proxy=None,
            open_timeout=SETUP_TIMEOUT_SECONDS,
            max_size=MAX_MESSAGE_BYTES,
            ping_interval=20,
            ping_timeout=20,
        )
    except Exception as exc:
        # The original exception can quote the URL, and with it the key, so it
        # is not chained: the error is raised after the except block ends.
        failure = type(exc).__name__
    else:
        return connection  # type: ignore[return-value]
    raise LiveError("network", f"Could not reach Gemini Live ({failure}).")


def explain_close(code: int | None, reason: str) -> LiveError:
    """Map a WebSocket close from Google to a message a person can act on."""
    text = (reason or "").lower()
    if "api key" in text or "api_key" in text or "permission" in text or code == 1007:
        return LiveError("auth", "Google rejected the Gemini API key. Check it in AI Model Hub.")
    if "quota" in text or "resource_exhausted" in text or "rate" in text:
        return LiveError(
            "quota",
            "Gemini Live's limit for this key is reached. It resets on Google's schedule; "
            "the on-device voice still works.",
        )
    if "not found" in text or "not supported" in text or "model" in text:
        return LiveError(
            "model", "This Gemini model does not support live voice. Choose another one."
        )
    return LiveError("closed", f"Gemini Live ended the session (code {code or 'unknown'}).")


@dataclass
class FunctionCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class LiveEvent:
    kind: str
    #: Raw 16-bit PCM for ``audio``.
    audio: bytes = b""
    sample_rate: int = DEFAULT_OUTPUT_RATE
    #: Text for ``input_transcript`` and ``output_transcript``.
    text: str = ""
    calls: list[FunctionCall] = field(default_factory=list)
    cancelled: list[str] = field(default_factory=list)


def parse_server_message(raw: str | bytes) -> list[LiveEvent]:
    """One server message can carry several things (audio and a transcript)."""
    try:
        message = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
    except (ValueError, UnicodeDecodeError):
        return []
    if not isinstance(message, dict):
        return []
    events: list[LiveEvent] = []
    if "setupComplete" in message:
        events.append(LiveEvent("setup_complete"))
    content = message.get("serverContent")
    if isinstance(content, dict):
        turn = content.get("modelTurn") or {}
        for part in turn.get("parts") or []:
            inline = part.get("inlineData") if isinstance(part, dict) else None
            if isinstance(inline, dict) and inline.get("data"):
                rate = _RATE.search(str(inline.get("mimeType") or ""))
                try:
                    pcm = base64.b64decode(inline["data"])
                except (ValueError, TypeError):
                    continue
                events.append(
                    LiveEvent(
                        "audio",
                        audio=pcm,
                        sample_rate=int(rate.group(1)) if rate else DEFAULT_OUTPUT_RATE,
                    )
                )
        for key, kind in (
            ("inputTranscription", "input_transcript"),
            ("outputTranscription", "output_transcript"),
        ):
            transcript = content.get(key)
            if isinstance(transcript, dict) and transcript.get("text"):
                events.append(LiveEvent(kind, text=str(transcript["text"])))
        if content.get("interrupted"):
            events.append(LiveEvent("interrupted"))
        if content.get("turnComplete"):
            events.append(LiveEvent("turn_complete"))
    tool_call = message.get("toolCall")
    if isinstance(tool_call, dict):
        calls = [
            FunctionCall(
                id=str(c.get("id") or ""),
                name=str(c.get("name") or ""),
                args=dict(c["args"]) if isinstance(c.get("args"), dict) else {},
            )
            for c in tool_call.get("functionCalls") or []
            if isinstance(c, dict)
        ]
        if calls:
            events.append(LiveEvent("tool_call", calls=calls))
    cancellation = message.get("toolCallCancellation")
    if isinstance(cancellation, dict):
        events.append(
            LiveEvent("tool_cancel", cancelled=[str(i) for i in cancellation.get("ids") or []])
        )
    if "goAway" in message:
        events.append(LiveEvent("go_away"))
    return events


class GeminiLiveClient:
    """One Live session. Not reusable: make a new client to reconnect."""

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_LIVE_MODEL,
        *,
        system_instruction: str = "",
        functions: Sequence[dict[str, Any]] = (),
        voice: str | None = None,
        language: str | None = None,
        connector: Connector = default_connector,
        url: str = LIVE_URL,
    ) -> None:
        if not api_key:
            raise LiveError("auth", "No Gemini API key is saved. Add one in AI Model Hub.")
        self._api_key = api_key
        self.model = model.removeprefix("models/")
        self.system_instruction = system_instruction
        self.functions = list(functions)
        self.voice = voice if voice in VOICES else None
        self.language = language
        self._connector = connector
        self._url = url
        self._connection: LiveConnection | None = None
        self._send_lock = asyncio.Lock()

    def _setup(self) -> dict[str, Any]:
        speech: dict[str, Any] = {}
        if self.voice:
            speech["voiceConfig"] = {"prebuiltVoiceConfig": {"voiceName": self.voice}}
        if self.language:
            speech["languageCode"] = self.language
        generation: dict[str, Any] = {"responseModalities": ["AUDIO"]}
        if speech:
            generation["speechConfig"] = speech
        setup: dict[str, Any] = {
            "model": f"models/{self.model}",
            "generationConfig": generation,
            "inputAudioTranscription": {},
            "outputAudioTranscription": {},
        }
        if self.system_instruction:
            setup["systemInstruction"] = {"parts": [{"text": self.system_instruction}]}
        if self.functions:
            setup["tools"] = [{"functionDeclarations": self.functions}]
        return {"setup": setup}

    async def connect(self) -> None:
        url = f"{self._url}?{urlencode({'key': self._api_key})}"
        self._connection = await self._connector(url)
        await self._send(self._setup())
        try:
            await asyncio.wait_for(self._await_setup(), SETUP_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            await self.close()
            raise LiveError("network", "Gemini Live did not answer the session setup.") from None
        except LiveError:
            await self.close()
            raise
        except Exception as exc:
            await self.close()
            raise self._closed(exc) from None

    async def _await_setup(self) -> None:
        assert self._connection is not None
        while True:
            events = parse_server_message(await self._connection.recv())
            if any(e.kind == "setup_complete" for e in events):
                return

    async def _send(self, payload: dict[str, Any]) -> None:
        if self._connection is None:
            raise LiveError("closed", "The Gemini Live session is not open.")
        async with self._send_lock:
            try:
                await self._connection.send(json.dumps(payload))
            except Exception as exc:
                raise self._closed(exc) from None

    async def send_audio(self, pcm: bytes) -> None:
        await self._send(
            {
                "realtimeInput": {
                    "audio": {"data": base64.b64encode(pcm).decode("ascii"), "mimeType": INPUT_MIME}
                }
            }
        )

    async def end_audio(self) -> None:
        await self._send({"realtimeInput": {"audioStreamEnd": True}})

    async def send_text(self, text: str) -> None:
        await self._send({"realtimeInput": {"text": text}})

    async def send_context(self, text: str) -> None:
        """A turn from PRIVIA itself (a confirmation outcome) for the model to speak about."""
        await self._send(
            {
                "clientContent": {
                    "turns": [{"role": "user", "parts": [{"text": text}]}],
                    "turnComplete": True,
                }
            }
        )

    async def send_tool_responses(self, responses: Sequence[dict[str, Any]]) -> None:
        await self._send({"toolResponse": {"functionResponses": list(responses)}})

    async def events(self) -> AsyncIterator[LiveEvent]:
        if self._connection is None:
            raise LiveError("closed", "The Gemini Live session is not open.")
        while True:
            try:
                raw = await self._connection.recv()
            except Exception as exc:
                raise self._closed(exc) from None
            for event in parse_server_message(raw):
                yield event

    async def close(self) -> None:
        connection, self._connection = self._connection, None
        if connection is not None:
            try:
                await connection.close()
            except Exception:  # already closed: nothing to do
                return

    @staticmethod
    def _closed(exc: Exception) -> LiveError:
        code = getattr(getattr(exc, "rcvd", None), "code", None)
        reason = getattr(getattr(exc, "rcvd", None), "reason", "") or ""
        if code is None and reason == "":
            # A plain ConnectionClosed without a close frame, or a socket error.
            return LiveError("network", "The connection to Gemini Live dropped.")
        return explain_close(code, reason)


async def list_live_models(api_key: str, *, client: httpx.AsyncClient | None = None) -> list[str]:
    """Models this key can use for live voice, as Google lists them."""
    own = client is None
    http = client or httpx.AsyncClient(timeout=15.0, trust_env=False)
    try:
        response = await http.get(
            MODELS_URL, params={"pageSize": 200}, headers={"x-goog-api-key": api_key}
        )
    except httpx.HTTPError:
        raise LiveError("network", "Could not reach Google to list models.") from None
    finally:
        if own:
            await http.aclose()
    if response.status_code in (400, 401, 403):
        raise LiveError("auth", "Google rejected the Gemini API key. Check it in AI Model Hub.")
    if response.is_error:
        raise LiveError("network", f"Google returned HTTP {response.status_code}.")
    models = []
    for entry in (response.json() or {}).get("models") or []:
        methods = entry.get("supportedGenerationMethods") or []
        if "bidiGenerateContent" in methods:
            models.append(str(entry.get("name", "")).removeprefix("models/"))
    return sorted(m for m in models if m)
