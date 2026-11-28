# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Voice quality measures used by the voice test harness (Phase 9, master prompt section 27 "Voice tests").

- Word error rate, with normalization that works for Devanagari Hindi, romanized Hinglish and English, so the
  same reference set can score any STT vendor in hi-IN, Hinglish, en-IN and en-US.
- Audio levels of synthesized speech (TTS): loudness, peak, clipping and DC offset, to catch a vendor or a
  resampling step that returns clipped, silent or offset audio.
- Noise: mixing white noise into synthetic speech at a chosen SNR, for the noise-tolerance tests of the VAD and
  end-of-turn detector.

Development and tests use synthetic audio only. Real vendor accuracy is measured with
`scripts/voice_quality.py` once vendor accounts exist."""

import re
import unicodedata
from dataclasses import dataclass

import numpy as np

_PUNCT = re.compile(r"[।॥.,!?;:\"'()\[\]{}\-–—…/\\]")
_SPACE = re.compile(r"\s+")


def normalize(text: str) -> list[str]:
    """NFC, lower case, punctuation (including the Devanagari danda) removed, whitespace collapsed. Nukta and
    vowel signs are kept: they change meaning in Hindi."""
    t = unicodedata.normalize("NFC", text).lower()
    t = _PUNCT.sub(" ", t)
    return [w for w in _SPACE.split(t) if w]


def wer(reference: str, hypothesis: str) -> float:
    """Word error rate: (substitutions + deletions + insertions) / reference words (Levenshtein over words)."""
    r, h = normalize(reference), normalize(hypothesis)
    if not r:
        return 0.0 if not h else 1.0
    prev = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        cur = [i] + [0] * len(h)
        for j, hw in enumerate(h, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (rw != hw))
        prev = cur
    return prev[-1] / len(r)


@dataclass
class AudioReport:
    seconds: float
    rms_dbfs: float
    peak_dbfs: float
    clipped_percent: float
    dc_offset: float
    ok: bool
    problems: list[str]


def _dbfs(x: float) -> float:
    return float(20 * np.log10(max(x, 1e-9) / 32768.0))


def audio_report(pcm: bytes, rate: int = 16000) -> AudioReport:
    """Levels of 16-bit mono PCM. Problems: silent (below -50 dBFS), too quiet (below -35), clipped (over 0.1%
    of samples at full scale) or DC offset (mean over 2% of full scale)."""
    a = np.frombuffer(pcm, dtype=np.int16).astype(np.float64)
    if a.size == 0:
        return AudioReport(0.0, -180.0, -180.0, 0.0, 0.0, False, ["no audio"])
    rms_v = float(np.sqrt(np.mean(a * a)))
    peak = float(np.max(np.abs(a)))
    clipped = float(np.mean(np.abs(a) >= 32767) * 100)
    dc = float(np.mean(a) / 32768.0)
    problems = []
    r_db = _dbfs(rms_v)
    if r_db < -50:
        problems.append("silent")
    elif r_db < -35:
        problems.append("too quiet")
    if clipped > 0.1:
        problems.append("clipped")
    if abs(dc) > 0.02:
        problems.append("dc offset")
    return AudioReport(
        round(a.size / rate, 3),
        round(r_db, 1),
        round(_dbfs(peak), 1),
        round(clipped, 3),
        round(dc, 4),
        not problems,
        problems,
    )


def with_noise(pcm: bytes, snr_db: float, seed: int = 7) -> bytes:
    """Adds white noise so that signal-to-noise is `snr_db` over the voiced part of `pcm`."""
    a = np.frombuffer(pcm, dtype=np.int16).astype(np.float64)
    voiced = a[np.abs(a) > 0]
    signal = float(np.sqrt(np.mean(voiced * voiced))) if voiced.size else 0.0
    noise_rms = signal / (10 ** (snr_db / 20)) if signal else 0.0
    rng = np.random.default_rng(seed)
    out = a + rng.normal(0.0, noise_rms, a.size)
    return np.clip(out, -32768, 32767).astype(np.int16).tobytes()


def noise(ms_: int, dbfs: float, rate: int = 16000, seed: int = 11) -> bytes:
    """Background white noise at a given level (for example -45 dBFS, a quiet office)."""
    n = rate * ms_ // 1000
    level = 32768.0 * 10 ** (dbfs / 20)
    rng = np.random.default_rng(seed)
    return np.clip(rng.normal(0.0, level, n), -32768, 32767).astype(np.int16).tobytes()
