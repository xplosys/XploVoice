# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Voice activity detection and end-of-turn detection, measured in audio time (frame counts) so behaviour is the
same at any playback speed and fully deterministic in tests.

The default detector is energy-based with an adaptive noise floor. The design names Silero VAD; it plugs in
behind the same `Vad` interface once its runtime is packaged for the worker image (ADR-0006)."""

from collections import deque
from dataclasses import dataclass
from typing import Protocol

from .audio import FRAME_MS, rms


class Vad(Protocol):
    def is_speech(self, frame: bytes) -> bool: ...


class EnergyVad:
    """Energy against an adaptive noise floor. The floor follows background noise while nobody speaks. People
    pause between words, so if nothing has dipped below the threshold for `STUCK_MS`, the "speech" is really
    steady noise (a fan, traffic, a mic boosted by automatic gain): the floor jumps up to it. Without that, a
    noisy room counted as one endless utterance, so the agent kept being interrupted and never got a turn."""

    STUCK_MS = 3000

    def __init__(self, min_rms: float = 400.0, ratio: float = 3.0) -> None:
        self.floor = 100.0
        self.min_rms = min_rms
        self.ratio = ratio
        self.recent: deque[float] = deque(maxlen=self.STUCK_MS // FRAME_MS)
        self.run = 0  # consecutive frames classed as speech

    def is_speech(self, frame: bytes) -> bool:
        level = rms(frame)
        speech = level > max(self.min_rms, self.floor * self.ratio)
        self.recent.append(level)
        if not speech:  # track background noise only while nobody speaks
            self.floor = 0.95 * self.floor + 0.05 * max(level, 1.0)
            self.run = 0
            return False
        self.run += 1
        if self.run >= self.recent.maxlen:  # type: ignore[operator]
            self.floor = min(self.recent)
            self.run = 0
            return level > max(self.min_rms, self.floor * self.ratio)
        return True


@dataclass
class Utterance:
    pcm: bytes
    start_ms: int
    end_ms: int  # audio time of the last voiced frame
    voiced_ms: int = 0  # how much of it was speech, not pauses


class TurnDetector:
    """Feeds frames; reports when speech starts, how long it has lasted, and a finished utterance once the
    caller has been silent for `endpoint_silence_ms`. Keeps 200 ms of pre-roll so first syllables survive.

    Speech starts only after `ONSET_MS` of consecutive voiced frames, so a click, a cough or a burst of echo
    does not open an utterance. `speech_ms` (used for barge-in) is the current stretch of speech, allowing
    short gaps between words; scattered noise no longer adds up until it interrupts the agent."""

    PREROLL_MS = 200
    MIN_SPEECH_MS = 120
    ONSET_MS = 60
    GAP_MS = 160

    def __init__(self, vad: Vad, endpoint_silence_ms: int) -> None:
        self.vad = vad
        self.endpoint_silence_ms = endpoint_silence_ms
        self.clock_ms = 0
        self.preroll: deque[bytes] = deque(maxlen=self.PREROLL_MS // FRAME_MS)
        self.buf: list[bytes] = []
        self.speaking = False
        self.start_ms = 0
        self.last_voice_ms = 0
        self.voiced_ms = 0
        self.onset = 0
        self.stretch_ms = 0

    @property
    def speech_ms(self) -> int:
        """The current stretch of speech in this utterance (used for barge-in)."""
        return self.stretch_ms if self.speaking else 0

    def reset(self) -> None:
        self.buf, self.speaking, self.voiced_ms, self.onset, self.stretch_ms = [], False, 0, 0, 0
        self.preroll.clear()

    def feed(self, frame: bytes) -> tuple[bool, Utterance | None]:
        """Returns (speech_started_now, finished_utterance)."""
        self.clock_ms += FRAME_MS
        voiced = self.vad.is_speech(frame)
        started = False
        if not self.speaking:
            self.preroll.append(frame)
            self.onset = self.onset + 1 if voiced else 0
            if self.onset * FRAME_MS >= self.ONSET_MS:
                self.speaking, started = True, True
                self.start_ms = self.clock_ms - FRAME_MS * len(self.preroll)
                self.buf = list(self.preroll)
                self.preroll.clear()
                self.voiced_ms = self.stretch_ms = self.onset * FRAME_MS
                self.onset = 0
                self.last_voice_ms = self.clock_ms
            return started, None
        self.buf.append(frame)
        if voiced:
            self.voiced_ms += FRAME_MS
            if self.clock_ms - self.last_voice_ms > self.GAP_MS + FRAME_MS:
                self.stretch_ms = 0
            self.stretch_ms += FRAME_MS
            self.last_voice_ms = self.clock_ms
            return False, None
        if self.clock_ms - self.last_voice_ms < self.endpoint_silence_ms:
            return False, None
        utt = Utterance(b"".join(self.buf), self.start_ms, self.last_voice_ms, self.voiced_ms)
        enough = self.voiced_ms >= self.MIN_SPEECH_MS
        self.reset()
        return False, utt if enough else None
