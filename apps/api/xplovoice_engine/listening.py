# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""How the engine hears the caller: noise suppression on the way in, then a speech detector (ADR-0006).

`SileroVad` is a small neural speech detector (Silero VAD, MIT licence, bundled as ONNX in `models/`). Unlike
the energy detector it tells a voice from a fan, traffic or a door slam, so background noise no longer opens
turns or interrupts the agent, and quiet speakers in a loud room are still heard.

`NoiseSuppressor` is WebRTC's noise suppressor and high-pass filter, run through the LiveKit SDK the worker
already uses. It cleans caller audio before both the detector and speech-to-text see it. It is deliberately
moderate: speech-to-text models are trained on noisy speech and cope worse with heavy-handed denoising.

Both are on for real calls. `XV_VAD=energy` and `XV_NOISE_SUPPRESSION=off` switch them off without a deploy of
new code, and if the ONNX runtime or the model is missing the engine falls back to the energy detector."""

import logging
import os
from collections import deque
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from .audio import FRAME_MS, FRAME_SAMPLES, RATE, rms
from .turns import EnergyVad, Vad

log = logging.getLogger("xplovoice.engine")
RATIO = 2.5
QUANTILE = 0.3
MODEL = Path(__file__).parent / "models" / "silero_vad_16k_op15.onnx"


class Cleaner(Protocol):
    def process(self, frame: bytes) -> bytes: ...


class SileroVad:
    """Silero VAD over 20 ms frames. The model reads 32 ms windows (512 samples, with 64 samples of context),
    so frames are buffered and each frame takes the latest decision: at most one window of added delay.

    Hysteresis as Silero recommends: speech starts above `threshold` and only ends below `threshold - 0.15`,
    so a soft syllable mid-word does not split an utterance. `min_rms` ignores near-digital silence.

    Background voices (a television, people nearby) are real speech to the model, so on their own they would
    make one endless utterance and the caller would never get an answer. People pause; a voice that has not
    stopped for `STUCK_MS` is treated as background, and from then on a frame also has to be `ratio` times
    louder than that background (the quiet end of the last few seconds) to count. The caller is nearer the
    microphone than the television, so their speech still gets through. Once the model hears no voice for
    `CLEAR_MS`, the background is gone and the level test stops."""

    WINDOW = 512
    CONTEXT = 64
    STUCK_MS = 3000
    CLEAR_MS = 1000

    def __init__(
        self,
        threshold: float = 0.5,
        min_rms: float = 60.0,
        ratio: float = RATIO,
        quantile: float = QUANTILE,
        model: Path = MODEL,
    ) -> None:
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1  # many calls share a worker; one thread each keeps latency predictable
        opts.intra_op_num_threads = 1
        opts.log_severity_level = 3
        self.session = ort.InferenceSession(str(model), sess_options=opts, providers=["CPUExecutionProvider"])
        self.threshold = threshold
        self.release = threshold - 0.15
        self.min_rms = min_rms
        self.ratio = ratio
        self.quantile = quantile
        self.sr = np.array(RATE, dtype=np.int64)
        self.reset()

    def reset(self) -> None:
        self.state = np.zeros((2, 1, 128), dtype=np.float32)
        self.context = np.zeros(self.CONTEXT, dtype=np.float32)
        self.pending = np.zeros(0, dtype=np.float32)
        self.prob = 0.0
        self.voice = False  # the model hears a voice (anyone's)
        self.run = 0  # frames the model has heard a voice without a break
        self.quiet = 0  # frames without a voice
        self.levels: deque[float] = deque(maxlen=self.STUCK_MS // FRAME_MS)
        self.background: float | None = None  # level of a background voice, while there is one

    def _infer(self, window: np.ndarray) -> float:
        x = np.concatenate([self.context, window])[None, :]
        out, self.state = self.session.run(None, {"input": x, "state": self.state, "sr": self.sr})
        self.context = window[-self.CONTEXT :]
        return float(out[0][0])

    def is_speech(self, frame: bytes) -> bool:
        a = np.frombuffer(frame, dtype=np.int16).astype(np.float32) / 32768.0
        self.pending = np.concatenate([self.pending, a])
        while self.pending.size >= self.WINDOW:
            self.prob = self._infer(self.pending[: self.WINDOW])
            self.pending = self.pending[self.WINDOW :]
            self.voice = self.prob >= (self.release if self.voice else self.threshold)
        level = rms(frame)
        self.levels.append(level)
        if not self.voice:
            self.run = 0
            self.quiet += 1
            if self.quiet * FRAME_MS >= self.CLEAR_MS:
                self.background = None
            return False
        self.quiet = 0
        self.run += 1
        if self.run * FRAME_MS >= self.STUCK_MS:
            self.run = 0
            self.background = float(np.quantile(self.levels, self.quantile))
        if level < self.min_rms:
            return False
        if self.background is None:
            return True
        speech = level > self.background * self.ratio
        if not speech:  # follow the background voice as it gets louder or softer
            self.background = 0.9 * self.background + 0.1 * level
        return speech


class NoiseSuppressor:
    """WebRTC noise suppression and high-pass filter on 20 ms, 16 kHz mono frames (processed as two 10 ms
    halves, the size WebRTC works in). Adaptive: it learns the room's noise in the first second or so."""

    def __init__(self) -> None:
        from livekit import rtc

        self._rtc = rtc
        self.apm = rtc.AudioProcessingModule(noise_suppression=True, high_pass_filter=True)
        self.half = FRAME_SAMPLES // 2

    def process(self, frame: bytes) -> bytes:
        if len(frame) != FRAME_SAMPLES * 2:
            return frame
        out = bytearray()
        for i in (0, self.half * 2):
            f = self._rtc.AudioFrame(frame[i : i + self.half * 2], RATE, 1, self.half)
            self.apm.process_stream(f)
            out += bytes(f.data.cast("B"))
        return bytes(out)


def _on(name: str, default: str) -> str:
    return os.environ.get(name, default).strip().lower()


def build_vad(cfg: dict[str, Any] | None = None) -> Vad:
    """The detector for a real call: Silero unless switched off, or unavailable on this worker."""
    cfg = cfg or {}
    kind = str(cfg.get("vad") or _on("XV_VAD", "silero"))
    if kind == "silero":
        try:
            return SileroVad(threshold=float(cfg.get("vad_threshold", 0.5)), model=MODEL)
        except Exception:
            log.exception("Silero VAD unavailable; falling back to the energy detector")
    return EnergyVad()


def build_cleaner(cfg: dict[str, Any] | None = None) -> Cleaner | None:
    cfg = cfg or {}
    wanted = cfg.get("noise_suppression")
    if wanted is None:
        wanted = _on("XV_NOISE_SUPPRESSION", "on") not in ("off", "0", "false", "no")
    if not wanted:
        return None
    try:
        return NoiseSuppressor()
    except Exception:
        log.exception("noise suppression unavailable; caller audio goes to speech-to-text as it is")
        return None
