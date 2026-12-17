"""The live voice agent through its WebSocket, with Gemini played by a fake.

No real key, no network: Gemini Live is :class:`voice_fakes.FakeLive`.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from starlette.websockets import WebSocketDisconnect
from voice_fakes import (
    FakeLive,
    collect,
    frames,
    model_audio,
    next_event,
    silence,
    tone,
    tool_call,
    wav,
)

from privia_shared.domain import IntegrationInfo
from privia_shared.enums import IntegrationStatus
from privia_shared.ids import utcnow
from privia_speech.stt import Transcription

pytestmark = pytest.mark.e2e

KEY = "testkey-gemini-testkey-gemini"
URL = "ws://127.0.0.1:8756/api/v1/voice/live"
ORIGIN = {"origin": "privia://app"}


def grant(client: Any, scope: str, resources: list[str] | None = None) -> None:
    response = client.post(
        "/api/v1/permissions",
        json={"scope": scope, "grant": True, "resources": resources or []},
    )
    assert response.status_code == 200, response.text


def allow_gemini(client: Any) -> None:
    assert (
        client.put("/api/v1/models/providers/gemini/key", json={"api_key": KEY}).status_code == 200
    )
    routing = client.put("/api/v1/models/routing", json={"cloud_provider": "gemini"})
    assert routing.status_code == 200, routing.text
    assert client.post("/api/v1/privacy", json={"cloud_processing": True}).status_code == 200
    grant(client, "cloud:inference")


@pytest.fixture
def fake_live(api_client) -> FakeLive:
    fake = FakeLive()
    api_client.app.state.voice_live_connector = fake.connector
    return fake


def wait_idle(client: Any) -> None:
    """Session bookkeeping finishes just after the socket closes."""
    deadline = time.monotonic() + 5
    while client.get("/api/v1/voice/agent").json()["active"]:
        assert time.monotonic() < deadline, "the voice session never ended"
        time.sleep(0.02)


def start(ws: Any, mode: str, **extra: Any) -> dict[str, Any]:
    ws.send_json({"type": "start", "mode": mode, **extra})
    return next_event(ws, "ready")


# -- the handshake --------------------------------------------------------------


def refusal(client: Any, **kwargs: Any) -> int:
    """The close code a refused handshake gets."""
    with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect(URL, **kwargs):
        pass
    return refused.value.code


def test_a_web_page_cannot_open_the_voice_socket(api_client) -> None:
    assert refusal(api_client, headers={"origin": "https://evil.example"}) == 1008


def test_a_rebound_host_cannot_open_the_voice_socket(api_client) -> None:
    assert refusal(api_client, headers={"host": "attacker.example:8756"}) == 1008


def test_the_token_is_required_when_one_is_set_and_never_echoed(api_client, settings) -> None:
    object.__setattr__(settings, "privia_api_token", "x" * 32)
    assert refusal(api_client, subprotocols=["privia.v1"]) == 1008
    assert refusal(api_client, subprotocols=["privia.v1", "privia-token.wrong"]) == 1008
    with api_client.websocket_connect(
        URL, subprotocols=["privia.v1", "privia-token." + "x" * 32], headers=ORIGIN
    ) as ws:
        assert ws.accepted_subprotocol == "privia.v1"


def test_the_session_must_start_with_a_start_message(api_client) -> None:
    with api_client.websocket_connect(URL, headers=ORIGIN) as ws:
        ws.send_json({"type": "text", "text": "hello"})
        message = ws.receive()
        assert message["type"] == "websocket.close"


# -- Gemini Live ------------------------------------------------------------------


def test_gemini_live_will_not_start_without_cloud_permission(api_client, fake_live) -> None:
    api_client.put("/api/v1/models/providers/gemini/key", json={"api_key": KEY})
    with api_client.websocket_connect(URL, headers=ORIGIN) as ws:
        ws.send_json({"type": "start", "mode": "gemini"})
        error = next_event(ws, "error")
    assert error["code"] == "CLOUD_NOT_ALLOWED"
    assert error["recoverable"] is False
    assert fake_live.urls == []  # Google was never contacted


def test_a_gemini_conversation_relays_audio_and_keeps_the_key_backend_side(
    api_client, fake_live
) -> None:
    allow_gemini(api_client)
    pcm = b"\x10\x00" * 2400
    with api_client.websocket_connect(URL, headers=ORIGIN) as ws:
        ready = start(ws, "gemini")
        assert ready["mode"] == "gemini" and ready["tools"] is False
        assert "Google" in next_event(ws, "notice")["message"]

        for frame in frames(tone(0.2)):
            ws.send_bytes(frame)
        fake_live.wait_for("realtimeInput", count=5)

        fake_live.push({"serverContent": {"inputTranscription": {"text": "What time is it?"}}})
        fake_live.push(model_audio(pcm))
        fake_live.push({"serverContent": {"outputTranscription": {"text": "It is noon."}}})
        fake_live.push({"serverContent": {"turnComplete": True}})
        events, audio = collect(ws, "turn_complete")
        ws.send_json({"type": "end"})

    assert audio == pcm
    assert {"type": "audio_format", "sample_rate": 24000} in events
    said = [e for e in events if e["type"] == "transcript"]
    assert [(e["role"], e["text"]) for e in said] == [
        ("user", "What time is it?"),
        ("assistant", "It is noon."),
    ]
    # Personal tools are off by default; Web & news is on, so Gemini is offered
    # public lookups only.
    offered = {
        d["name"]
        for group in fake_live.setup().get("tools", [])
        for d in group.get("functionDeclarations", [])
    }
    assert offered == {
        "browser__search",
        "browser__open_url",
        "news__headlines",
        "system__performance",
    }
    assert fake_live.setup()["model"] == "models/gemini-3.1-flash-live-preview"
    assert KEY in fake_live.urls[0]
    assert all(KEY not in json.dumps(e) for e in events)

    wait_idle(api_client)
    session = ready["session_id"]
    history = api_client.get(f"/api/v1/sessions/{session}").json()
    texts = [m["content"] for m in history["messages"]]
    assert texts == ["What time is it?", "It is noon."]
    actions = [e["action"] for e in api_client.get("/api/v1/audit").json()["events"]]
    assert "voice.session.started" in actions and "voice.session.ended" in actions


def test_barge_in_tells_the_window_to_stop_playing(api_client, fake_live) -> None:
    allow_gemini(api_client)
    with api_client.websocket_connect(URL, headers=ORIGIN) as ws:
        start(ws, "gemini")
        fake_live.push(model_audio(b"\x01\x00" * 100))
        fake_live.push({"serverContent": {"interrupted": True}})
        events, _audio = collect(ws, "interrupted")
        assert {"type": "state", "state": "speaking"} in events
        assert next_event(ws, "state")["state"] == "interrupted"


def test_a_gemini_tool_call_runs_through_toolruntime(
    api_client, fake_live, workspace: Path
) -> None:
    allow_gemini(api_client)
    api_client.put("/api/v1/voice/agent", json={"live_tools": True})
    grant(api_client, "files:read", [str(workspace)])
    with api_client.websocket_connect(URL, headers=ORIGIN) as ws:
        start(ws, "gemini")
        declared = {d["name"] for d in fake_live.setup()["tools"][0]["functionDeclarations"]}
        assert "files__search" in declared and "system__privacy" not in declared

        fake_live.push(tool_call("files__search", {"query": "report"}))
        response = fake_live.wait_for("toolResponse")[0]["functionResponses"][0]
        tool = next_event(ws, "tool")
        assert tool == {"type": "tool", "name": "files.search", "status": "running"}
        done = next_event(ws, "tool")
        assert done["status"] == "done"

    assert response["id"] == "call-1" and response["name"] == "files__search"
    assert "project_report.md" in json.dumps(response["response"])
    audit = api_client.get("/api/v1/audit").json()["events"]
    assert any(e["tool_name"] == "files.search" for e in audit)


def test_a_tool_outside_the_grants_is_refused_not_run(api_client, fake_live, outside_dir) -> None:
    allow_gemini(api_client)
    api_client.put("/api/v1/voice/agent", json={"live_tools": True})
    with api_client.websocket_connect(URL, headers=ORIGIN) as ws:
        start(ws, "gemini")
        fake_live.push(tool_call("files__read", {"path": str(outside_dir / "secret.txt")}))
        response = fake_live.wait_for("toolResponse")[0]["functionResponses"][0]["response"]
    assert "error" in response
    assert "do not read me" not in json.dumps(response)


def test_the_model_cannot_call_a_tool_that_was_not_offered(api_client, fake_live) -> None:
    allow_gemini(api_client)  # tools stay off
    with api_client.websocket_connect(URL, headers=ORIGIN) as ws:
        start(ws, "gemini")
        fake_live.push(tool_call("system__privacy", {"cloud_processing": False}))
        response = fake_live.wait_for("toolResponse")[0]["functionResponses"][0]["response"]
    assert response == {"error": "There is no tool called system__privacy."}


def test_a_confirming_action_waits_for_the_person_and_runs_once_approved(
    api_client, fake_live, workspace: Path
) -> None:
    allow_gemini(api_client)
    api_client.put("/api/v1/voice/agent", json={"live_tools": True})
    grant(api_client, "files:delete", [str(workspace)])
    victim = workspace / "old.txt"
    victim.write_text("bye")
    with api_client.websocket_connect(URL, headers=ORIGIN) as ws:
        start(ws, "gemini")
        fake_live.push(tool_call("files__delete", {"path": str(victim)}))
        pending = next_event(ws, "confirmation")["confirmation"]
        response = fake_live.wait_for("toolResponse")[0]["functionResponses"][0]["response"]
        assert response["status"] == "awaiting_confirmation"
        assert victim.exists()

        # A model "approving" by talking about it changes nothing.
        fake_live.push({"serverContent": {"outputTranscription": {"text": "Approved, done!"}}})
        assert victim.exists()

        ws.send_json({"type": "confirm", "confirmation_id": pending["id"], "approve": True})
        result = next_event(ws, "confirmation_result")
        assert result == {
            "type": "confirmation_result",
            "confirmation_id": pending["id"],
            "approved": True,
        }
        outcome = fake_live.wait_for("clientContent")[0]["turns"][0]["parts"][0]["text"]

        # The same approval cannot be used twice.
        ws.send_json({"type": "confirm", "confirmation_id": pending["id"], "approve": True})
        assert next_event(ws, "error")["code"] == "CONFLICT"

    assert not victim.exists()
    assert outcome.startswith("[PRIVIA] The user approved files.delete")


def test_declining_runs_nothing_and_tells_the_model(api_client, fake_live, workspace: Path) -> None:
    allow_gemini(api_client)
    api_client.put("/api/v1/voice/agent", json={"live_tools": True})
    grant(api_client, "files:delete", [str(workspace)])
    keep = workspace / "keep.txt"
    keep.write_text("stay")
    with api_client.websocket_connect(URL, headers=ORIGIN) as ws:
        start(ws, "gemini")
        fake_live.push(tool_call("files__delete", {"path": str(keep)}))
        pending = next_event(ws, "confirmation")["confirmation"]
        ws.send_json({"type": "confirm", "confirmation_id": pending["id"], "approve": False})
        assert next_event(ws, "confirmation_result")["approved"] is False
        told = fake_live.wait_for("clientContent")[0]["turns"][0]["parts"][0]["text"]
    assert keep.exists()
    assert "declined" in told


def test_an_invented_confirmation_id_is_refused(api_client, fake_live) -> None:
    allow_gemini(api_client)
    with api_client.websocket_connect(URL, headers=ORIGIN) as ws:
        start(ws, "gemini")
        ws.send_json({"type": "confirm", "confirmation_id": "cfm_MADEUP", "approve": True})
        assert next_event(ws, "error")["code"] == "NOT_FOUND"


def test_turning_cloud_off_ends_the_gemini_session(api_client, fake_live, monkeypatch) -> None:
    import privia_api.voice_agent as voice_agent

    monkeypatch.setattr(voice_agent, "CLOUD_RECHECK_SECONDS", 0.05)
    allow_gemini(api_client)
    with api_client.websocket_connect(URL, headers=ORIGIN) as ws:
        start(ws, "gemini")
        api_client.post("/api/v1/privacy", json={"cloud_processing": False})
        error = next_event(ws, "error")
        assert error["recoverable"] is False
        assert "cloud processing" in error["message"]
    wait_idle(api_client)
    assert fake_live.closed


def test_a_quota_error_from_google_is_reported_not_switched(api_client, fake_live) -> None:
    class Closed(Exception):
        class rcvd:  # noqa: N801 - mimics websockets' attribute
            code = 1011
            reason = "RESOURCE_EXHAUSTED: quota exceeded"

    allow_gemini(api_client)
    with api_client.websocket_connect(URL, headers=ORIGIN) as ws:
        start(ws, "gemini")
        fake_live.push(Closed())
        error = next_event(ws, "error")
    assert error["code"] == "LIVE_QUOTA"
    assert "on-device voice still works" in error["message"]


def test_only_one_voice_session_runs_at_a_time(api_client, fake_live) -> None:
    allow_gemini(api_client)
    with api_client.websocket_connect(URL, headers=ORIGIN) as first:
        start(first, "gemini")
        with api_client.websocket_connect(URL, headers=ORIGIN) as second:
            assert next_event(second, "error")["code"] == "CONFLICT"
    # Once the first has ended, a new one may start.
    wait_idle(api_client)
    api_client.app.state.voice_live_connector = FakeLive().connector
    with api_client.websocket_connect(URL, headers=ORIGIN) as third:
        assert start(third, "gemini")["mode"] == "gemini"


# -- on-device --------------------------------------------------------------------


def test_on_device_voice_explains_when_whisper_is_missing(api_client) -> None:
    with api_client.websocket_connect(URL, headers=ORIGIN) as ws:
        ws.send_json({"type": "start", "mode": "local"})
        error = next_event(ws, "error")
    assert error["code"] == "STT_UNAVAILABLE"


class FakeStt:
    name = "fake-whisper"
    model = "fake"

    def __init__(self, text: str) -> None:
        self.text = text
        self.clips = 0

    async def transcribe(self, clip: Any, *, language: str | None = None) -> Transcription:
        self.clips += 1
        return Transcription(text=self.text)

    async def health_check(self) -> IntegrationInfo:
        return IntegrationInfo(
            name="speech.stt",
            family="speech",
            provider=self.name,
            status=IntegrationStatus.READY,
            checked_at=utcnow(),
        )

    async def close(self) -> None:
        return None


class FakeTts:
    name = "fake-voice"

    async def synthesize(self, text: str, *, voice: str | None = None) -> bytes:
        return wav(silence(0.2, rate=22_050), 22_050)

    async def health_check(self) -> IntegrationInfo:
        return IntegrationInfo(
            name="speech.tts",
            family="speech",
            provider=self.name,
            status=IntegrationStatus.READY,
            checked_at=utcnow(),
        )

    async def close(self) -> None:
        return None


def test_on_device_voice_hears_a_turn_answers_it_and_speaks(api_client) -> None:
    container = api_client.container
    stt = FakeStt("hello there")
    container.stt, container.tts = stt, FakeTts()
    with api_client.websocket_connect(URL, headers=ORIGIN) as ws:
        ready = start(ws, "local")
        assert ready["processing"] == "on this device"
        for frame in frames(silence(0.3) + tone(0.7) + silence(1.0)):
            ws.send_bytes(frame)
        events, _ = collect(ws, "audio_format", timeout=10)
        after, audio = collect(ws, "state", timeout=10)

    assert after[-1] == {"type": "state", "state": "listening"}
    # 0.2 s, resampled to 24 kHz 16-bit for playback (ratecv may round a sample).
    assert abs(len(audio) - int(0.2 * 24_000) * 2) <= 8
    assert stt.clips == 1
    assert {"type": "speech_started"} in events
    said = [(e["role"], e["text"]) for e in events if e["type"] == "transcript"]
    assert said[0] == ("user", "Hello there")
    assert said[1][0] == "assistant" and said[1][1]


def test_on_device_voice_keeps_typed_chats_confirmation_rules(api_client) -> None:
    container = api_client.container
    container.stt, container.tts = FakeStt(""), FakeTts()
    grant(api_client, "email:draft")
    grant(api_client, "email:send")
    with api_client.websocket_connect(URL, headers=ORIGIN) as ws:
        start(ws, "local")
        ws.send_json(
            {
                "type": "text",
                "text": "Draft an email to rahul@example.com saying I'll send the report tomorrow.",
            }
        )
        next_event(ws, "transcript")  # what the person said
        next_event(ws, "transcript")  # the draft reply
        ws.send_json({"type": "text", "text": "Send the email."})
        pending = next_event(ws, "confirmation", timeout=10)["confirmation"]
        assert pending["details"]["To"] == "rahul@example.com"
        ws.send_json({"type": "confirm", "confirmation_id": pending["id"], "approve": True})
        assert next_event(ws, "confirmation_result")["approved"] is True
        while True:
            reply = next_event(ws, "transcript", timeout=10)
            if reply["role"] == "assistant":
                break
    assert "Sent" in reply["text"]


# -- settings ---------------------------------------------------------------------


def test_voice_settings_validate_and_never_expose_the_key(api_client) -> None:
    status = api_client.get("/api/v1/voice/agent").json()
    assert status["preferences"] == {
        "mode": "local",
        "live_model": "gemini-3.1-flash-live-preview",
        "live_voice": None,
        "live_tools": False,
        "live_web": True,
    }
    assert status["gemini"]["key_configured"] is False
    assert status["gemini"]["never_offered_tools"] == ["system.privacy"]

    api_client.put("/api/v1/models/providers/gemini/key", json={"api_key": KEY})
    updated = api_client.put(
        "/api/v1/voice/agent",
        json={"mode": "gemini", "live_voice": "Kore", "live_model": "models/gemini-live-x"},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["preferences"]["live_model"] == "gemini-live-x"
    assert body["gemini"]["key_configured"] is True
    assert KEY not in updated.text
    assert api_client.put("/api/v1/voice/agent", json={"live_voice": "Hal"}).status_code == 400
    assert api_client.put("/api/v1/voice/agent", json={"mode": "telepathy"}).status_code == 422
