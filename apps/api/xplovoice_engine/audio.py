# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Audio helpers. The engine works in 20 ms frames of 16 kHz, 16-bit mono PCM."""

import io
import wave

import numpy as np

RATE = 16000
FRAME_MS = 20
FRAME_SAMPLES = RATE * FRAME_MS // 1000
FRAME_BYTES = FRAME_SAMPLES * 2


def rms(frame: bytes) -> float:
    a = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
    return float(np.sqrt(np.mean(a * a))) if a.size else 0.0


def to_wav(pcm: bytes, rate: int = RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _lowpass(a: np.ndarray, cutoff: float, taps: int = 63) -> np.ndarray:
    """Windowed-sinc low-pass; `cutoff` is a fraction of the sample rate (0..0.5)."""
    n = np.arange(taps) - (taps - 1) / 2
    h = np.sinc(2 * cutoff * n) * np.blackman(taps)
    h /= h.sum()
    return np.convolve(a, h, mode="same")


def resample(pcm: bytes, src_rate: int, dst_rate: int = RATE) -> bytes:
    if src_rate == dst_rate or not pcm:
        return pcm
    a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    if dst_rate < src_rate:  # filter first, or high frequencies fold back as a harsh, metallic edge
        a = _lowpass(a, 0.45 * dst_rate / src_rate)
    n = int(round(a.size * dst_rate / src_rate))
    x = np.linspace(0, a.size - 1, num=n)
    return np.clip(np.interp(x, np.arange(a.size), a), -32768, 32767).astype(np.int16).tobytes()


def from_wav(data: bytes) -> bytes:
    """Decodes a PCM WAV (any rate, mono or stereo, 16-bit) to 16 kHz mono PCM."""
    with wave.open(io.BytesIO(data)) as w:
        if w.getsampwidth() != 2:
            raise ValueError("only 16-bit PCM WAV is supported")
        rate, channels = w.getframerate(), w.getnchannels()
        raw = w.readframes(w.getnframes())
    if channels > 1:
        a = np.frombuffer(raw, dtype=np.int16).reshape(-1, channels).mean(axis=1).astype(np.int16)
        raw = a.tobytes()
    return resample(raw, rate)


def tidy(pcm: bytes, threshold: int = 300, margin_ms: int = 30, fade_ms: int = 8) -> bytes:
    """Prepares one synthesized clause for gap-free playback: trims the provider's own leading and trailing
    silence (it varies by provider and clause, which made the rhythm uneven) and fades the edges so clauses
    join without clicks. The engine then adds its own, consistent pause between clauses."""
    a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    if not a.size:
        return pcm
    loud = np.flatnonzero(np.abs(a) > threshold)
    if not loud.size:
        return b""
    margin = RATE * margin_ms // 1000
    a = a[max(0, loud[0] - margin) : loud[-1] + margin + 1].copy()
    f = min(RATE * fade_ms // 1000, a.size // 2)
    if f:
        ramp = np.linspace(0.0, 1.0, f, dtype=np.float32)
        a[:f] *= ramp
        a[-f:] *= ramp[::-1]
    return a.astype(np.int16).tobytes()


def frames(pcm: bytes) -> list[bytes]:
    """Splits PCM into whole frames, padding the last with silence."""
    out = [pcm[i : i + FRAME_BYTES] for i in range(0, len(pcm), FRAME_BYTES)]
    if out and len(out[-1]) < FRAME_BYTES:
        out[-1] = out[-1] + b"\x00" * (FRAME_BYTES - len(out[-1]))
    return out


def ms(nbytes: int) -> int:
    return nbytes * 1000 // (RATE * 2)


def tone(ms_: int, freq: float = 220.0, amp: int = 6000) -> bytes:
    """Synthetic 'speech' for tests and the benchmark: a voiced tone of the given length."""
    n = RATE * ms_ // 1000
    t = np.arange(n) / RATE
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.int16).tobytes()


def silence(ms_: int) -> bytes:
    return b"\x00\x00" * (RATE * ms_ // 1000)
