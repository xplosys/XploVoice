# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Hearing the caller in noise: Silero speech detection and noise suppression (ADR-0006). Uses a short recorded
synthetic voice (tests/fixtures/speech.wav) and generated noise, with a fixed random seed."""

import pathlib

import numpy as np
import pytest

from xplovoice_engine import listening
from xplovoice_engine.audio import FRAME_BYTES, RATE, frames, from_wav, rms
from xplovoice_engine.listening import NoiseSuppressor, SileroVad, build_cleaner, build_vad
from xplovoice_engine.turns import EnergyVad, TurnDetector

SPEECH = np.frombuffer(
    from_wav((pathlib.Path(__file__).parent / "fixtures" / "speech.wav").read_bytes()), np.int16
).astype(np.float32)
SPEECH_MS = SPEECH.size * 1000 // RATE


def _noise(kind: str, n: int, rng: np.random.Generator) -> np.ndarray:
    if kind == "white":
        x = rng.normal(0, 1, n)
    elif kind == "fan":
        t = np.arange(n) / RATE
        x = sum(np.sin(2 * np.pi * 100 * k * t) / k for k in range(1, 6)) + 0.5 * rng.normal(0, 1, n)
    else:  # background voices: the recording, overlapped with itself at random offsets
        x = np.zeros(n)
        for _ in range(3):
            r = np.tile(SPEECH, n // SPEECH.size + 2)
            o = int(rng.integers(0, SPEECH.size))
            x += r[o : o + n]
    return x / np.sqrt(np.mean(x * x))


def _call(noise: str, snr_db: float, level: float = 3000.0) -> tuple[bytes, tuple[int, int]]:
    """3 s of noise, the caller's sentence, 3 s of noise. Returns the audio and when the caller spoke."""
    rng = np.random.default_rng(7)
    voiced = SPEECH[np.abs(SPEECH) > 300]
    s = SPEECH / np.sqrt(np.mean(voiced * voiced)) * level
    sig = np.concatenate([np.zeros(RATE * 3), s, np.zeros(RATE * 3)])
    sig += _noise(noise, sig.size, rng) * level / 10 ** (snr_db / 20)
    return np.clip(sig, -32768, 32767).astype(np.int16).tobytes(), (3000, 3000 + SPEECH_MS)


def _utterances(vad, pcm: bytes, cleaner=None):
    td, out = TurnDetector(vad, 600), []
    for f in frames(pcm):
        if cleaner is not None:
            f = cleaner.process(f)
        _, u = td.feed(f)
        if u is not None:
            out.append(u)
    return out


def _coverage(utts, span: tuple[int, int]) -> float:
    hit = [u for u in utts if u.start_ms < span[1] and u.end_ms > span[0]]
    if not hit:
        return 0.0
    return (min(max(u.end_ms for u in hit), span[1]) - max(min(u.start_ms for u in hit), span[0])) / (span[1] - span[0])


def test_silero_hears_the_sentence_and_nothing_else_in_quiet():
    pcm, span = _call("white", 40)
    utts = _utterances(SileroVad(), pcm)
    assert len(utts) == 1
    assert _coverage(utts, span) > 0.85


@pytest.mark.parametrize("noise", ["white", "fan"])
def test_silero_understands_a_caller_in_loud_noise_where_energy_does_not(noise):
    """At 5 dB (noise almost as loud as the voice) the energy detector misses most of the sentence."""
    pcm, span = _call(noise, 5)
    utts = _utterances(SileroVad(), pcm, NoiseSuppressor())
    assert [u for u in utts if u.end_ms < span[0] or u.start_ms > span[1]] == []  # noise opened no turn
    assert _coverage(utts, span) > 0.85
    assert _coverage(_utterances(EnergyVad(), pcm), span) < 0.5


def test_noise_alone_opens_no_turn():
    rng = np.random.default_rng(3)
    for kind in ("white", "fan"):
        pcm = (_noise(kind, RATE * 8, rng) * 1500).astype(np.int16).tobytes()
        assert _utterances(SileroVad(), pcm, NoiseSuppressor()) == []


def test_background_voices_do_not_make_one_endless_turn():
    """A television is speech too. The caller, nearer the microphone, still gets a turn that ends."""
    pcm, span = _call("voices", 10)
    utts = _utterances(SileroVad(), pcm, NoiseSuppressor())
    assert _coverage(utts, span) > 0.6
    assert any(u.end_ms < span[1] + 2000 for u in utts if u.end_ms > span[0])  # answered, not held open


def test_silero_adds_at_most_one_window_of_delay():
    vad = SileroVad()
    seen = [vad.is_speech(f) for f in frames(SPEECH.astype(np.int16).tobytes())]
    first = seen.index(True)
    loud = next(i for i, f in enumerate(frames(SPEECH.astype(np.int16).tobytes())) if rms(f) > 1000)
    assert first - loud <= 4  # 80 ms


def test_noise_suppressor_lowers_steady_noise_and_keeps_speech():
    rng = np.random.default_rng(5)
    noise = (rng.normal(0, 800, RATE * 4)).astype(np.int16).tobytes()
    ns = NoiseSuppressor()
    out = [ns.process(f) for f in frames(noise)]
    assert all(len(f) == FRAME_BYTES for f in out)
    after = float(np.mean([rms(f) for f in out[100:]]))  # once it has learnt the noise
    assert after < 800 / 2  # at least 6 dB quieter
    s = SPEECH.astype(np.int16).tobytes()
    kept = b"".join(ns.process(f) for f in frames(s))
    assert rms(kept) > 0.6 * rms(s)


def test_switches_and_fallback(monkeypatch, tmp_path):
    monkeypatch.delenv("XV_VAD", raising=False)
    monkeypatch.delenv("XV_NOISE_SUPPRESSION", raising=False)
    assert isinstance(build_vad({}), SileroVad)
    assert isinstance(build_cleaner({}), NoiseSuppressor)
    assert isinstance(build_vad({"vad": "energy"}), EnergyVad)
    assert build_cleaner({"noise_suppression": False}) is None
    monkeypatch.setenv("XV_VAD", "energy")
    monkeypatch.setenv("XV_NOISE_SUPPRESSION", "off")
    assert isinstance(build_vad({}), EnergyVad)
    assert build_cleaner({}) is None
    monkeypatch.delenv("XV_VAD")
    monkeypatch.setattr(listening, "MODEL", tmp_path / "missing.onnx")
    assert isinstance(build_vad({}), EnergyVad)  # a worker without the model still takes calls


def test_the_call_hears_cleaned_audio():
    """The cleaner runs on every caller frame before the speech detector and speech-to-text."""
    import asyncio

    from tests.test_engine import FakeBackend, boot
    from xplovoice_engine.audio import silence, tone
    from xplovoice_engine.channel import ScriptedChannel
    from xplovoice_engine.session import CallSession

    class Counting:
        n = 0

        def process(self, frame: bytes) -> bytes:
            self.n += 1
            return frame

    c = Counting()
    ch = ScriptedChannel([silence(500), tone(800), silence(2000)], speed=20.0, tail_ms=500)
    asyncio.run(CallSession(FakeBackend(), ch, boot(), worker_id="w-test", cleaner=c).run())
    assert c.n >= (500 + 800 + 2000) // 20
