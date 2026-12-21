"""Fakes for the voice agent: a scripted Gemini Live end, audio and a WebSocket helper.

Nothing here talks to Google. The fake records every message Neo sends and
replays whatever the test pushes, so the tests can play Gemini's part.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import queue
import struct
import time
import wave
from typing import Any

import anyio


class FakeLiveClosed(Exception):
    """Raised by ``recv`` once the fake is closed, like a dropped socket."""


class FakeLive:
    """Plays Gemini Live. Thread-safe, so a TestClient thread can drive it."""

    def __init__(self, *, setup_reply: dict[str, Any] | None = None) -> None:
        self.sent: list[dict[str, Any]] = []
        self.urls: list[str] = []
        self.closed = False
        self._inbox: queue.Queue[Any] = queue.Queue()
        self._setup_reply = setup_reply if setup_reply is not None else {"setupComplete": {}}

    # -- the LiveConnection protocol ------------------------------------------

    async def connector(self, url: str) -> FakeLive:
        self.urls.append(url)
        return self

    async def send(self, message: str) -> None:
        if self.closed:
            raise FakeLiveClosed("closed")
        data = json.loads(message)
        self.sent.append(data)
        if "setup" in data and self._setup_reply:
            self.push(self._setup_reply)

    async def recv(self) -> str:
        while True:
            try:
                item = self._inbox.get_nowait()
            except queue.Empty:
                if self.closed:
                    raise FakeLiveClosed("closed") from None
                await asyncio.sleep(0.005)
                continue
            if isinstance(item, BaseException):
                raise item
            return str(item)

    async def close(self) -> None:
        self.closed = True

    # -- test controls ----------------------------------------------------------

    def push(self, message: dict[str, Any] | BaseException) -> None:
        self._inbox.put(message if isinstance(message, BaseException) else json.dumps(message))

    def setup(self) -> dict[str, Any]:
        return next(m["setup"] for m in self.sent if "setup" in m)

    def of_kind(self, key: str) -> list[dict[str, Any]]:
        return [m[key] for m in self.sent if key in m]

    def wait_for(self, key: str, count: int = 1, timeout: float = 5.0) -> list[dict[str, Any]]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            found = self.of_kind(key)
            if len(found) >= count:
                return found
            time.sleep(0.01)
        raise AssertionError(f"Gemini never received {count} x {key}: {self.sent!r}")


def tool_call(name: str, args: dict[str, Any], call_id: str = "call-1") -> dict[str, Any]:
    return {"toolCall": {"functionCalls": [{"id": call_id, "name": name, "args": args}]}}


def model_audio(pcm: bytes, rate: int = 24_000) -> dict[str, Any]:
    return {
        "serverContent": {
            "modelTurn": {
                "parts": [
                    {
                        "inlineData": {
                            "mimeType": f"audio/pcm;rate={rate}",
                            "data": base64.b64encode(pcm).decode("ascii"),
                        }
                    }
                ]
            }
        }
    }


def tone(seconds: float, *, rate: int = 16_000, amplitude: int = 9000, hz: int = 440) -> bytes:
    frames = int(seconds * rate)
    return b"".join(
        struct.pack("<h", int(amplitude * math.sin(2 * math.pi * hz * i / rate)))
        for i in range(frames)
    )


def silence(seconds: float, *, rate: int = 16_000) -> bytes:
    return b"\x00\x00" * int(seconds * rate)


def wav(pcm: bytes, rate: int = 22_050) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm)
    return buffer.getvalue()


def frames(pcm: bytes, size: int = 640) -> list[bytes]:
    return [pcm[i : i + size] for i in range(0, len(pcm), size)]


def receive(ws: Any, timeout: float = 5.0) -> dict[str, Any]:
    """A TestClient WebSocket message, or a clear failure instead of a hang."""

    async def _next() -> Any:
        with anyio.fail_after(timeout):
            return await ws._send_rx.receive()

    message: dict[str, Any] = ws.portal.call(_next)
    return message


def next_event(ws: Any, kind: str, timeout: float = 5.0) -> dict[str, Any]:
    """Skip ahead to the next JSON event of ``kind``; audio frames are skipped."""
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(f"no {kind!r} event arrived")
        message = receive(ws, remaining)
        if message.get("type") == "websocket.close":
            raise AssertionError(f"socket closed while waiting for {kind!r}: {message}")
        text = message.get("text")
        if text is None:
            continue
        event = json.loads(text)
        if event.get("type") == kind:
            return dict(event)


def collect(ws: Any, until: str, timeout: float = 5.0) -> tuple[list[dict[str, Any]], bytes]:
    """Every event and all audio bytes up to and including the event ``until``."""
    events: list[dict[str, Any]] = []
    audio = bytearray()
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(f"no {until!r} event arrived; saw {events}")
        message = receive(ws, remaining)
        if message.get("bytes") is not None:
            audio.extend(message["bytes"])
            continue
        if message.get("text") is None:
            raise AssertionError(f"socket closed while waiting for {until!r}: {events}")
        event = json.loads(message["text"])
        events.append(event)
        if event.get("type") == until:
            return events, bytes(audio)
