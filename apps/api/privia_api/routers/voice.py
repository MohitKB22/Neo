"""Voice endpoints.

Push-to-talk: audio arrives, is decoded and checked for actual speech, is
transcribed locally, and is then discarded. The server never writes audio to
disk.

Voice agent: ``/api/v1/voice/live`` is a WebSocket carrying a live spoken
conversation (see :mod:`privia_api.voice_agent`). HTTP middleware does not run
for WebSockets, so this route checks the Host, the Origin and the API token
itself, before it accepts the connection.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hmac
import time
from typing import Any, Literal

from fastapi import APIRouter, File, Form, Request, UploadFile, WebSocket
from pydantic import BaseModel, Field

from privia_llm.registry import validate_model_id
from privia_shared.enums import IntegrationStatus
from privia_shared.errors import BadRequestError, ConflictError, PayloadTooLargeError, PriviaError
from privia_speech import AudioError, EnergyVad, decode_wav, normalise_transcript
from privia_speech.live import (
    DEFAULT_LIVE_MODEL,
    FREE_LIVE_MODELS,
    VOICES,
    LiveError,
    default_connector,
    list_live_models,
)

from ..container import Container
from ..deps import ContainerDep, RequestIdDep
from ..middleware.core import _host_name
from ..voice_agent import (
    FREE_TIER_NOTICE,
    LIVE_EXCLUDED_TOOLS,
    MAX_AUDIO_FRAME_BYTES,
    MAX_SESSION_SECONDS,
    GeminiVoiceSession,
    LocalVoiceSession,
    VoicePreferences,
    VoiceSession,
    VoiceStartError,
    cloud_inference_allowed,
    cloud_voice_permission,
    parse_client_message,
)

#: The subprotocol PRIVIA's window asks for. Browsers cannot set headers on a
#: WebSocket, so the API token travels as a second offered subprotocol,
#: ``privia-token.<token>``. The server only ever selects ``privia.v1``, so the
#: token is never echoed back.
SUBPROTOCOL = "privia.v1"
# A prefix, not a secret.
TOKEN_PREFIX = "privia-token."  # noqa: S105  # nosec B105
START_TIMEOUT_SECONDS = 10.0
MAX_TEXT_MESSAGE_BYTES = 16 * 1024

router = APIRouter(prefix="/api/v1/voice", tags=["voice"])


class SynthesizeRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    voice: str | None = None


@router.get("/status", summary="Speech availability")
async def status(container: ContainerDep) -> dict[str, Any]:
    stt = await container.stt.health_check()
    tts = await container.tts.health_check()
    return {
        "stt": stt.model_dump(mode="json"),
        "tts": tts.model_dump(mode="json"),
        "accepted_format": "16-bit PCM WAV, any sample rate (resampled to 16 kHz mono)",
        "max_seconds": 300,
        "recording_policy": (
            "Audio is only captured while push-to-talk is held, is processed in memory, "
            "and is never written to disk or transmitted."
        ),
    }


@router.post("/transcribe", summary="Transcribe speech to text")
async def transcribe(
    container: ContainerDep,
    request_id: RequestIdDep,
    audio: UploadFile = File(..., description="16-bit PCM WAV"),
    language: str | None = Form(default=None),
) -> dict[str, Any]:
    payload = await audio.read()
    if len(payload) > container.settings.max_upload_bytes:
        raise PayloadTooLargeError(
            f"The clip exceeds the {container.settings.max_upload_bytes:,} byte limit."
        )
    try:
        clip = decode_wav(payload)
    except AudioError as exc:
        raise BadRequestError(str(exc)) from exc

    vad = EnergyVad().analyse(clip)
    if not vad.speech_detected:
        return {
            "text": "",
            "speech_detected": False,
            "duration_seconds": round(clip.duration_seconds, 2),
            "message": "I did not hear anything. Check the microphone input level.",
            "vad": vad.__dict__,
        }

    transcription = await container.stt.transcribe(clip, language=language)
    text = normalise_transcript(transcription.text)
    container.metrics.observe("stt.latency", transcription.latency_ms)
    container.logger.info(
        "voice.transcribed",
        duration_seconds=round(clip.duration_seconds, 2),
        latency_ms=transcription.latency_ms,
        characters=len(text),
        request_id=request_id,
    )
    return {
        "text": text,
        "raw_text": transcription.text,
        "language": transcription.language,
        "speech_detected": True,
        "duration_seconds": round(clip.duration_seconds, 2),
        "latency_ms": transcription.latency_ms,
        "model": transcription.model,
        "confidence": transcription.confidence,
        "segments": [s.__dict__ for s in transcription.segments],
        "processed": "locally",
    }


@router.post("/synthesize", summary="Speak text")
async def synthesize(
    body: SynthesizeRequest, container: ContainerDep, request_id: RequestIdDep
) -> dict[str, Any]:
    audio = await container.tts.synthesize(body.text, voice=body.voice)
    return {
        "audio_base64": base64.b64encode(audio).decode("ascii"),
        "format": "wav",
        "bytes": len(audio),
        "processed": "locally",
    }


# -- voice agent ----------------------------------------------------------------


class VoiceAgentSettings(BaseModel):
    mode: Literal["local", "gemini"] | None = None
    live_model: str | None = Field(default=None, max_length=128)
    live_voice: str | None = Field(default=None, max_length=32)
    live_tools: bool | None = None
    live_web: bool | None = None


@router.get("/agent", summary="Voice agent settings and availability")
async def agent_status(container: ContainerDep, request: Request) -> dict[str, Any]:
    prefs = VoicePreferences.load(container)
    stt = await container.stt.health_check()
    tts = await container.tts.health_check()
    allowed, reason = cloud_voice_permission(container, "")
    return {
        "preferences": prefs.public(),
        "local": {
            "available": stt.status == IntegrationStatus.READY,
            "detail": stt.detail,
            "speech_output": tts.status == IntegrationStatus.READY,
            "speech_output_detail": tts.detail,
        },
        "gemini": {
            "key_configured": container.router.registry.has_key("gemini"),
            "cloud_processing": container.settings.cloud_processing_enabled,
            "cloud_inference": cloud_inference_allowed(container, ""),
            "allowed": allowed,
            "reason": reason,
            "default_model": DEFAULT_LIVE_MODEL,
            "free_tier_models": list(FREE_LIVE_MODELS),
            "voices": list(VOICES),
            "notice": FREE_TIER_NOTICE,
            "never_offered_tools": sorted(LIVE_EXCLUDED_TOOLS),
        },
        "active": getattr(request.app.state, "voice_session", None) is not None,
    }


@router.put("/agent", summary="Change voice agent settings")
async def update_agent(
    body: VoiceAgentSettings, container: ContainerDep, request: Request
) -> dict[str, Any]:
    prefs = VoicePreferences.load(container)
    if body.mode is not None:
        prefs.mode = body.mode
    if body.live_model is not None:
        prefs.live_model = validate_model_id(body.live_model).removeprefix("models/")
    if body.live_voice is not None:
        if body.live_voice and body.live_voice not in VOICES:
            raise BadRequestError("Choose one of the listed voices.")
        prefs.live_voice = body.live_voice or None
    if body.live_tools is not None:
        prefs.live_tools = body.live_tools
    if body.live_web is not None:
        prefs.live_web = body.live_web
    prefs.save(container)
    container.audit.record(
        "voice.settings.updated",
        detail={
            "mode": prefs.mode,
            "model": prefs.live_model,
            "tools": prefs.live_tools,
            "web": prefs.live_web,
        },
    )
    return await agent_status(container, request)


@router.get("/agent/models", summary="Live models this Gemini key can use")
async def agent_models(container: ContainerDep) -> dict[str, Any]:
    registry = container.router.registry
    if not registry.has_key("gemini"):
        raise BadRequestError("Add a Gemini API key in AI Model Hub first.")
    try:
        models = await list_live_models(registry.backend_key("gemini"))
    except LiveError as exc:
        raise BadRequestError(exc.message) from None
    return {"models": models, "free_tier_models": list(FREE_LIVE_MODELS)}


def _refusal(websocket: WebSocket, container: Container) -> str | None:
    """Why this handshake must be refused, or ``None`` to accept it."""
    settings = container.settings
    host = _host_name(websocket.headers.get("host", ""))
    if host not in settings.allowed_host_list:
        return "host_not_allowed"
    origin = websocket.headers.get("origin")
    if origin is not None and origin not in settings.cors_origin_list:
        return "origin_not_allowed"
    token = settings.privia_api_token
    if token:
        offered = list(websocket.scope.get("subprotocols") or [])
        presented = next(
            (p[len(TOKEN_PREFIX) :] for p in offered if p.startswith(TOKEN_PREFIX)), ""
        )
        header = websocket.headers.get("authorization", "")
        if not presented and header.lower().startswith("bearer "):
            presented = header[7:]
        if not presented or not hmac.compare_digest(presented, token):
            return "unauthorised"
    return None


async def _next_message(websocket: WebSocket, stop: asyncio.Event) -> dict[str, Any] | None:
    """The next client message, or ``None`` once the session has been stopped."""
    receive = asyncio.ensure_future(websocket.receive())
    halt = asyncio.ensure_future(stop.wait())
    done, pending = await asyncio.wait({receive, halt}, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    if receive in done:
        return dict(receive.result())
    return None


@router.websocket("/live")
async def live(websocket: WebSocket) -> None:
    """A live voice conversation. See docs/API.md for the message protocol."""
    container: Container = websocket.app.state.container
    refusal = _refusal(websocket, container)
    if refusal is not None:
        container.logger.warning("voice.live.refused", reason=refusal)
        await websocket.close(code=1008)  # before accept: the handshake gets HTTP 403
        return
    offered = list(websocket.scope.get("subprotocols") or [])
    await websocket.accept(subprotocol=SUBPROTOCOL if SUBPROTOCOL in offered else None)

    state = websocket.app.state
    if getattr(state, "voice_session", None) is not None:
        await websocket.send_json(
            {
                "type": "error",
                "code": "CONFLICT",
                "message": "A voice session is already running in another window.",
                "recoverable": False,
            }
        )
        await websocket.close(code=1013)
        return

    try:
        start = await asyncio.wait_for(websocket.receive_json(), START_TIMEOUT_SECONDS)
    except Exception:
        await websocket.close(code=1008)
        return
    if not isinstance(start, dict) or start.get("type") != "start":
        await websocket.close(code=1008)
        return

    prefs = VoicePreferences.load(container)
    mode = start.get("mode") or prefs.mode
    requested = start.get("session_id")
    session_id = (
        container.repositories.sessions.ensure(requested)
        if isinstance(requested, str) and requested
        else container.repositories.sessions.create("Voice conversation")
    )

    stop = asyncio.Event()

    async def on_fatal(_message: str) -> None:
        stop.set()

    session: VoiceSession
    if mode == "gemini":
        # Tests swap in a fake Gemini; nothing outside the process can set this.
        connector = getattr(state, "voice_live_connector", None) or default_connector
        session = GeminiVoiceSession(
            container, websocket, session_id, prefs, connector=connector, on_fatal=on_fatal
        )
    elif mode == "local":
        session = LocalVoiceSession(container, websocket, session_id)
    else:
        await websocket.close(code=1008)
        return

    state.voice_session = session
    reason = "ended"
    try:
        try:
            await session.start()
        except VoiceStartError as exc:
            await session.set_state(session.state.ERROR)
            await session.emit_error(exc.code, exc.message, recoverable=False)
            reason = "start_failed"
            return

        while not stop.is_set() and not session.closed:
            if time.monotonic() - session.started > MAX_SESSION_SECONDS:
                await session.emit(
                    {"type": "notice", "message": "This voice session reached its time limit."}
                )
                reason = "time_limit"
                break
            message = await _next_message(websocket, stop)
            if message is None:
                reason = "provider_failed"
                break
            if message.get("type") == "websocket.disconnect":
                reason = "window_closed"
                break
            data = message.get("bytes")
            if data is not None:
                if len(data) > MAX_AUDIO_FRAME_BYTES:
                    await session.emit_error("PAYLOAD_TOO_LARGE", "Audio frames must be small.")
                    continue
                await session.on_audio(data[: len(data) - len(data) % 2])
                continue
            text = message.get("text")
            if text is None:
                continue
            if len(text) > MAX_TEXT_MESSAGE_BYTES:
                await session.emit_error("PAYLOAD_TOO_LARGE", "That message is too long.")
                continue
            try:
                await _dispatch(session, parse_client_message(text))
            except _EndSession:
                break
            except PriviaError as exc:
                await session.emit_error(str(exc.code), exc.message)
    finally:
        # Free the slot first: if this handler is being cancelled (shutdown), the
        # awaits below may not finish, and a stale slot would block every new
        # session. The close itself is shielded so it completes regardless.
        if getattr(state, "voice_session", None) is session:
            state.voice_session = None
        closing = asyncio.ensure_future(session.close(reason))
        with contextlib.suppress(BaseException):
            await asyncio.shield(closing)
        with contextlib.suppress(BaseException):
            await websocket.close()


class _EndSession(Exception):
    pass


async def _dispatch(session: VoiceSession, message: dict[str, Any]) -> None:
    kind = message["type"]
    if kind == "audio_end":
        await session.on_audio_end()
    elif kind == "text":
        text = message.get("text")
        if not isinstance(text, str) or not text.strip():
            raise BadRequestError("Say or type something first.")
        await session.on_text(text)
    elif kind == "interrupt":
        await session.on_interrupt()
    elif kind == "confirm":
        confirmation_id = message.get("confirmation_id")
        if not isinstance(confirmation_id, str) or not confirmation_id:
            raise BadRequestError("Which confirmation?")
        await session.on_confirm(confirmation_id, message.get("approve") is True)
    elif kind == "end":
        raise _EndSession
    elif kind == "start":
        raise ConflictError("This voice session has already started.")
    else:
        raise BadRequestError(f"Unknown message type: {kind}.")
