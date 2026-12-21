"""Turn detection over a live microphone stream, for the on-device voice mode.

The browser sends 16 kHz, 16-bit mono PCM in small frames. :class:`TurnDetector`
decides when the person started talking and when they finished, so Neo can
transcribe one utterance at a time. It is energy-based on purpose: it needs no
model, runs in microseconds per frame, and its behaviour is easy to reason
about. The browser's echo cancellation keeps Neo's own voice out of it.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass, field

from .audio import TARGET_SAMPLE_RATE, AudioClip

with warnings.catch_warnings():
    warnings.simplefilter("ignore", DeprecationWarning)
    import audioop

FRAME_MS = 30
_BYTES_PER_MS = TARGET_SAMPLE_RATE * 2 // 1000


def dbfs(frame: bytes) -> float:
    if len(frame) < 2:
        return -120.0
    rms = audioop.rms(frame[: len(frame) - len(frame) % 2], 2)
    return -120.0 if rms <= 0 else 20 * math.log10(min(rms, 32767) / 32767.0)


@dataclass
class TurnEvent:
    kind: str  # "speech_started" | "utterance"
    clip: AudioClip | None = None


@dataclass
class TurnDetector:
    """Splits a PCM stream into utterances.

    * Speech starts after ``start_ms`` of frames louder than ``threshold_dbfs``.
    * An utterance ends after ``end_silence_ms`` of quieter frames, or when it
      reaches ``max_utterance_ms``.
    * ``preroll_ms`` of audio before the start is kept, so first syllables are
      not clipped.
    """

    threshold_dbfs: float = -45.0
    start_ms: int = 150
    end_silence_ms: int = 800
    max_utterance_ms: int = 30_000
    preroll_ms: int = 300
    _pending: bytearray = field(default_factory=bytearray)
    _preroll: bytearray = field(default_factory=bytearray)
    _utterance: bytearray = field(default_factory=bytearray)
    _loud_ms: int = 0
    _quiet_ms: int = 0
    _in_speech: bool = False

    @property
    def in_speech(self) -> bool:
        return self._in_speech

    def reset(self) -> None:
        self._pending.clear()
        self._preroll.clear()
        self._utterance.clear()
        self._loud_ms = self._quiet_ms = 0
        self._in_speech = False

    def feed(self, pcm: bytes) -> list[TurnEvent]:
        """Add audio; return whatever turn events it completes."""
        self._pending.extend(pcm)
        frame_bytes = FRAME_MS * _BYTES_PER_MS
        events: list[TurnEvent] = []
        while len(self._pending) >= frame_bytes:
            frame = bytes(self._pending[:frame_bytes])
            del self._pending[:frame_bytes]
            event = self._frame(frame)
            if event is not None:
                events.append(event)
        return events

    def flush(self) -> TurnEvent | None:
        """End of stream: return the utterance in progress, if any."""
        if not self._in_speech or not self._utterance:
            self.reset()
            return None
        return self._finish()

    def _frame(self, frame: bytes) -> TurnEvent | None:
        loud = dbfs(frame) > self.threshold_dbfs
        if not self._in_speech:
            self._preroll.extend(frame)
            overflow = len(self._preroll) - self.preroll_ms * _BYTES_PER_MS
            if overflow > 0:
                del self._preroll[:overflow]
            self._loud_ms = self._loud_ms + FRAME_MS if loud else 0
            if self._loud_ms >= self.start_ms:
                self._in_speech = True
                self._quiet_ms = 0
                self._utterance = bytearray(self._preroll)
                self._preroll.clear()
                return TurnEvent("speech_started")
            return None

        self._utterance.extend(frame)
        self._quiet_ms = 0 if loud else self._quiet_ms + FRAME_MS
        length_ms = len(self._utterance) // _BYTES_PER_MS
        if self._quiet_ms >= self.end_silence_ms or length_ms >= self.max_utterance_ms:
            return self._finish()
        return None

    def _finish(self) -> TurnEvent:
        clip = AudioClip(samples=bytes(self._utterance), sample_rate=TARGET_SAMPLE_RATE)
        self.reset()
        return TurnEvent("utterance", clip)
