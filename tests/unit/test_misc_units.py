"""Identifiers, errors, tool specs, speech, secrets and audit."""

from __future__ import annotations

import io
import math
import struct
import wave
from pathlib import Path

import pytest

from privia_integrations.files.local import summarize_text
from privia_security.audit import AuditLogger, InMemoryAuditSink
from privia_security.secrets import SecretStore
from privia_shared.enums import ErrorCode, RiskLevel, Scope
from privia_shared.errors import PathNotAllowedError, PriviaError
from privia_shared.ids import new_id, ulid, utcnow
from privia_speech import EnergyVad, decode_wav, normalise_transcript
from privia_speech.audio import AudioError
from privia_tools.registry import ToolRegistry
from privia_tools.tools import build_registry

# --- ids --------------------------------------------------------------------


def test_ulids_are_sortable_and_unique() -> None:
    """Ids must sort in creation order even inside a single millisecond."""
    values = [ulid() for _ in range(500)]
    assert len(set(values)) == 500
    assert values == sorted(values)
    assert all(len(v) == 26 for v in values)


def test_prefixed_ids() -> None:
    assert new_id("run").startswith("run_")


def test_utcnow_is_timezone_aware() -> None:
    assert utcnow().tzinfo is not None


# --- errors -----------------------------------------------------------------


def test_error_envelope_shape() -> None:
    payload = PathNotAllowedError("nope", details={"path": "/x"}).to_dict("req_1")
    assert payload["error"]["code"] == "PATH_NOT_ALLOWED"
    assert payload["error"]["request_id"] == "req_1"
    assert payload["error"]["details"] == {"path": "/x"}


def test_every_error_code_is_a_string_enum() -> None:
    assert all(isinstance(code.value, str) for code in ErrorCode)


def test_risk_levels_are_ordered() -> None:
    assert RiskLevel.CRITICAL > RiskLevel.HIGH > RiskLevel.MEDIUM > RiskLevel.LOW > RiskLevel.NONE


def test_base_error_defaults() -> None:
    error = PriviaError()
    assert error.http_status == 500
    assert error.code is ErrorCode.INTERNAL_ERROR


# --- tool registry ----------------------------------------------------------


def test_registry_contains_every_family() -> None:
    registry = build_registry()
    families = {spec.family for spec in registry.specs()}
    assert {"files", "notes", "browser", "news", "terminal", "apps", "system", "memory"} <= families
    # Removed in 2.1 (memory came back in 2.2).
    assert not families & {"calendar", "email"}


def test_every_tool_declares_a_coherent_spec() -> None:
    for spec in build_registry().specs():
        assert spec.name.startswith(f"{spec.family}.")
        assert len(spec.description) >= 10
        assert spec.timeout_seconds > 0
        assert "properties" in spec.input_schema or spec.input_schema.get("type") == "object"
        # Anything that can change the world outside Neo must confirm.
        if spec.risk_level >= RiskLevel.HIGH:
            assert spec.requires_confirmation, f"{spec.name} is high risk but does not confirm"


def test_destructive_tools_never_retry() -> None:
    for spec in build_registry().specs():
        if spec.name in {"files.delete", "terminal.run"}:
            assert spec.retry_policy.max_attempts == 1, spec.name


def test_delete_and_run_require_the_right_scopes() -> None:
    registry = build_registry()
    assert Scope.FILES_DELETE in registry.get("files.delete").spec().scopes
    assert Scope.TERMINAL_EXEC in registry.get("terminal.run").spec().scopes


def test_duplicate_registration_is_refused() -> None:
    registry = ToolRegistry()
    tool = build_registry().get("files.search")
    registry.register(tool)
    with pytest.raises(ValueError, match="already registered"):
        registry.register(tool)


def test_unknown_tool_lookup() -> None:
    from privia_shared.errors import ToolNotFoundError

    with pytest.raises(ToolNotFoundError):
        build_registry().get("nope.nope")


# --- speech -----------------------------------------------------------------


def make_wav(
    seconds: float = 0.5, rate: int = 44_100, amplitude: float = 0.4, channels: int = 2
) -> bytes:
    frames = int(seconds * rate)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(
            b"".join(
                struct.pack(
                    "<" + "h" * channels,
                    *([int(amplitude * 32767 * math.sin(2 * math.pi * 220 * i / rate))] * channels),
                )
                for i in range(frames)
            )
        )
    return buffer.getvalue()


def test_wav_is_resampled_to_mono_16k() -> None:
    clip = decode_wav(make_wav())
    assert clip.sample_rate == 16_000
    assert clip.channels == 1
    assert 0.4 < clip.duration_seconds < 0.6


def test_non_wav_audio_is_refused_rather_than_guessed() -> None:
    with pytest.raises(AudioError, match="Only WAV"):
        decode_wav(b"ID3\x03fake mp3 data")
    with pytest.raises(AudioError):
        decode_wav(b"")


def test_vad_distinguishes_speech_from_silence() -> None:
    vad = EnergyVad()
    assert vad.analyse(decode_wav(make_wav(amplitude=0.4))).speech_detected
    assert not vad.analyse(decode_wav(make_wav(amplitude=0.0))).speech_detected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  um, find   my resume ,  you know ", "Find my resume"),
        ("uh schedule a meeting", "Schedule a meeting"),
        ("I mean, send the email.", "Send the email."),
        ("", ""),
    ],
)
def test_transcript_normalisation(raw: str, expected: str) -> None:
    assert normalise_transcript(raw) == expected


# --- summarisation ----------------------------------------------------------


def test_extractive_summary_is_shorter_and_deterministic() -> None:
    text = " ".join(
        [
            "Revenue grew twelve percent this quarter driven by enterprise deals.",
            "Costs held flat against the plan for the year.",
            "The team shipped four features including the ingest pipeline.",
            "Churn fell to two percent which is the lowest recorded.",
            "Hiring continues for two backend roles in the platform team.",
            "Revenue guidance for the next quarter is unchanged from before.",
            "The board reviewed the revenue plan and approved it.",
        ]
    )
    summary = summarize_text(text, max_sentences=3)
    assert len(summary) < len(text)
    assert summary == summarize_text(text, max_sentences=3)


def test_summary_of_empty_text() -> None:
    assert "empty" in summarize_text("")


# --- secrets ----------------------------------------------------------------


def test_secret_store_round_trip_and_encryption_at_rest(tmp_path: Path) -> None:
    store = SecretStore(tmp_path)
    reference = store.set("smtp_password", "hunter2-very-secret")
    assert store.get("smtp_password") == "hunter2-very-secret"
    assert reference.backend in {"encrypted_file", "keychain"}

    if reference.backend == "encrypted_file":
        blob = (tmp_path / "privia_secrets.enc").read_bytes()
        assert b"hunter2-very-secret" not in blob

    described = store.describe()
    assert "smtp_password" in described["stored_keys"]
    assert "hunter2-very-secret" not in str(described)

    store.delete("smtp_password")
    assert store.get("smtp_password") is None


def test_secret_store_falls_back_to_environment(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SOME_KEY", "from-env")
    assert SecretStore(tmp_path).get("some_key") == "from-env"


# --- audit ------------------------------------------------------------------


def test_audit_redacts_and_truncates() -> None:
    sink = InMemoryAuditSink()
    logger = AuditLogger([sink])
    logger.record(
        "tool.invoked",
        tool_name="notes.create",
        detail={"api_key": "sk-abcdefghijklmnopqrst", "body": "x" * 5000},
    )
    event = sink.events[0]
    assert event.detail["api_key"] == "***redacted***"
    assert len(event.detail["body"]) <= 2100


def test_a_broken_sink_cannot_break_a_request() -> None:
    class Broken:
        def append(self, event):
            raise RuntimeError("disk on fire")

    sink = InMemoryAuditSink()
    logger = AuditLogger([Broken(), sink])
    logger.record("tool.invoked")
    assert len(sink.events) == 1


def test_extractive_summary_drops_markdown_structure() -> None:
    from privia_integrations.files.local import summarize_text

    summary = summarize_text("# Q3 Report\n\n- **Revenue** grew 12 percent this quarter overall.\n")
    assert not summary.startswith("#")
    assert "**" not in summary and "- " not in summary
    assert "Revenue grew 12 percent" in summary


def test_offline_reply_quotes_file_contents() -> None:
    from privia_llm.providers.heuristic import compose_response

    reply = compose_response(
        "read it",
        {
            "tool_results": [
                {
                    "tool_name": "files.read",
                    "success": True,
                    "data": {"path": "/a.md", "text": "# Big\nbody"},
                }
            ]
        },
    )
    assert "> # Big" in reply and "> body" in reply


def test_secret_store_does_not_look_for_the_keychain_at_start_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding the keychain is slow; with the encrypted file preferred it waits
    until a secret is missing from the file, and is asked only once."""
    from privia_security.secrets import KeyringBackend

    probes: list[int] = []

    def probe() -> bool:
        probes.append(1)
        return False

    monkeypatch.setattr(KeyringBackend, "_probe", staticmethod(probe))
    store = SecretStore(tmp_path)
    assert probes == []

    store.set("gemini_api_key", "AIza-test")
    assert store.get("gemini_api_key") == "AIza-test"
    assert probes == []  # found in the file first

    assert store.get("missing_key") is None
    assert store.get("another_missing_key") is None
    assert probes == [1]
    assert "keychain" not in store.backends
