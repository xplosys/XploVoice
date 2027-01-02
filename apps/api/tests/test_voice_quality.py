# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Phase 9: voice quality. The per-call score and per-agent report built from real calls through the API (mock
provider, synthetic audio), and the voice test harness: word error rate in Hindi, Hinglish and English, audio
level checks for synthesized speech, noise tolerance of turn detection, and the four launch languages through
the engine. Synthetic audio only."""

import asyncio

import numpy as np
import pytest

from xplovoice_api.core.config import get_settings
from xplovoice_api.modules.m16_analytics.quality import percentile, score
from xplovoice_engine.audio import frames, silence, tone
from xplovoice_engine.channel import ScriptedChannel
from xplovoice_engine.quality import audio_report, noise, normalize, wer, with_noise
from xplovoice_engine.session import CallSession
from xplovoice_engine.turns import EnergyVad, TurnDetector

from .conftest import auth, register
from .test_ai import mock_routes
from .test_engine import FakeBackend, boot
from .test_tenancy import invite_and_join
from .test_voice import _reset, _run_call, make_agent, redis_client  # noqa: F401 - fixtures

TARGET = 1500


# ------------------------------------------------------------------ the score
def _turn(ms, kind="reply", interrupted=False):
    return {"kind": kind, "first_audible_ms": ms, "interrupted": interrupted}


def test_score_rewards_fast_replies_and_explains_every_deduction():
    fast = score(
        [_turn(300, "greeting"), *[_turn(600 + i * 20) for i in range(10)]],
        barge_ins=0,
        no_provider=0,
        recoveries=0,
        end_reason="caller_hangup",
        target_ms=TARGET,
    )
    assert fast.grade == "good" and fast.score == 100 and fast.reasons == []
    assert fast.greeting_ms == 300 and fast.p50_ms == 680 and fast.p95_ms == 780 and fast.within_target_percent == 100

    slow = score(
        [_turn(1000), _turn(2400), _turn(3000)],
        barge_ins=0,
        no_provider=0,
        recoveries=0,
        end_reason="caller_hangup",
        target_ms=TARGET,
    )
    assert slow.p95_ms == 3000 and slow.score == 60 and slow.grade == "fair"
    assert "over the 1500 ms target" in slow.reasons[0] and slow.within_target_percent == 33.3

    broken = score([_turn(900)], barge_ins=0, no_provider=1, recoveries=2, end_reason="no_provider", target_ms=TARGET)
    assert broken.grade == "poor" and broken.score == 20 and len(broken.reasons) == 3

    talky = score(
        [_turn(800, interrupted=True), _turn(800, interrupted=True), _turn(800)],
        barge_ins=2,
        no_provider=0,
        recoveries=0,
        end_reason="caller_hangup",
        target_ms=TARGET,
    )
    assert talky.score == 90 and "interrupted most replies" in talky.reasons[0]
    # Interrupted replies never count towards latency: only what the caller heard to the end.
    assert talky.replies == 1

    empty = score(
        [_turn(500, "greeting")], barge_ins=0, no_provider=0, recoveries=0, end_reason="caller_hangup", target_ms=TARGET
    )
    assert empty.grade == "not_enough_data" and empty.score is None


def test_percentile_is_nearest_rank():
    assert percentile([], 95) is None
    assert percentile([5.0], 95) == 5.0
    assert percentile([float(i) for i in range(1, 101)], 95) == 95.0
    assert percentile([float(i) for i in range(1, 21)], 50) == 10.0


# ------------------------------------------------------------------ from real calls
def test_quality_of_a_real_call_and_per_agent_report(client, owner_engine, redis_client):  # noqa: F811
    t = register(client)
    mock_routes(client, t, owner_engine)
    a = make_agent(client, t)
    script = [silence(2500), tone(900), silence(5000), tone(900), silence(5000)]
    call_id, reason, _ = _run_call(client, redis_client, t, a["id"], script)
    assert reason == "caller_hangup"
    q = client.get(f"/v1/calls/{call_id}/quality", headers=auth(t)).json()
    assert q["replies"] == 2 and q["greeting_ms"] is not None and q["p95_ms"] is not None
    assert q["target_ms"] == 1500 and q["grade"] in ("good", "fair") and q["score"] is not None
    assert q["barge_ins"] == 0 and q["no_provider"] == 0 and q["ended_by"] == "caller_hangup"

    rep = client.get("/v1/analytics/voice-quality?days=7", headers=auth(t)).json()
    assert rep["calls"] == 1 and rep["replies"] == 2 and rep["target_ms"] == 1500
    assert rep["p95_ms"] == q["p95_ms"] and rep["within_target_percent"] is not None
    assert set(rep["stages_p95_ms"]) == {"stt", "llm_first_token", "tts_first_audio"}
    row = next(r for r in rep["by_agent"] if r["agent_id"] == a["id"])
    assert row["calls"] == 1 and row["replies"] == 2 and row["p95_ms"] == q["p95_ms"]
    assert rep["by_language"][0]["replies"] == 2

    # Another organisation sees none of it, and a viewer may read it (timings only, no content).
    other = register(client, org="Other Clinic")
    assert client.get("/v1/analytics/voice-quality", headers=auth(other)).json()["calls"] == 0
    assert client.get(f"/v1/calls/{call_id}/quality", headers=auth(other)).status_code == 404
    viewer = invite_and_join(client, t, "viewer")
    assert client.get(f"/v1/calls/{call_id}/quality", headers=auth(viewer)).status_code == 200


def test_a_call_no_provider_could_answer_scores_poor(client, redis_client):  # noqa: F811
    t = register(client)  # no AI routes at all
    a = make_agent(client, t)
    from prometheus_client import REGISTRY

    def counted() -> float:
        return REGISTRY.get_sample_value("xv_voice_events_total", {"event": "no_provider"}) or 0.0

    before = counted()
    call_id, reason, _ = _run_call(client, redis_client, t, a["id"], [silence(3000)])
    assert reason == "no_provider"
    assert counted() > before  # what the NoProviderOnCalls alert watches (once per failed turn)
    q = client.get(f"/v1/calls/{call_id}/quality", headers=auth(t)).json()
    assert q["grade"] == "poor" and q["no_provider"] >= 1
    assert any("No AI provider" in r for r in q["reasons"])
    rep = client.get("/v1/analytics/voice-quality", headers=auth(t)).json()
    assert rep["by_agent"][0]["calls_without_provider"] == 1


# ------------------------------------------------------------------ voice test harness
@pytest.mark.parametrize(
    ("lang", "ref", "hyp", "expected"),
    [
        ("en-US", "I'd like to book a cleaning on Friday.", "i'd like to book a cleaning on friday", 0.0),
        ("en-IN", "Please reschedule my appointment to Monday", "please schedule my appointment monday", 2 / 6),
        ("hi-IN", "मुझे कल सुबह का अपॉइंटमेंट चाहिए।", "मुझे कल सुबह का अपॉइंटमेंट चाहिए", 0.0),
        ("hi-IN", "मुझे कल सुबह का अपॉइंटमेंट चाहिए।", "मुझे परसों सुबह अपॉइंटमेंट चाहिए", 2 / 6),
        ("hi-Latn-IN", "Mujhe kal ka appointment chahiye, please", "mujhe kal ka appointment chahiye please", 0.0),
        ("hi-Latn-IN", "Doctor sahab se baat karni hai", "doctor saab se baat karni hai", 1 / 6),
    ],
)
def test_word_error_rate_in_each_launch_language(lang, ref, hyp, expected):
    assert wer(ref, hyp) == pytest.approx(expected), lang


def test_normalization_keeps_hindi_vowel_signs_and_drops_the_danda():
    assert normalize("नमस्ते। आप कैसे हैं?") == ["नमस्ते", "आप", "कैसे", "हैं"]
    assert wer("कल", "काल") == 1.0  # a different vowel sign is a different word
    assert wer("", "") == 0.0 and wer("", "extra") == 1.0


def test_audio_report_flags_silent_clipped_and_offset_speech():
    good = audio_report(tone(1000, 220, 6000))
    assert good.ok and -20 < good.rms_dbfs < -10 and good.clipped_percent == 0
    assert audio_report(silence(1000)).problems == ["silent"]
    assert audio_report(tone(1000, 220, 300)).problems == ["too quiet"]
    clipped = bytes(tone(1000, 220, 32767))
    assert "clipped" in audio_report(clipped).problems
    offset = (np.frombuffer(tone(1000, 220, 3000), dtype=np.int16).astype(np.int32) + 2000).astype(np.int16)
    assert "dc offset" in audio_report(offset.tobytes()).problems
    assert audio_report(b"").problems == ["no audio"]


def _utterances(pcm: bytes) -> list[tuple[int, int]]:
    td = TurnDetector(EnergyVad(), endpoint_silence_ms=500)
    out = []
    for f in frames(pcm):
        _, utt = td.feed(f)
        if utt:
            out.append((utt.start_ms, utt.end_ms))
    return out


def test_background_noise_does_not_start_a_turn():
    for level in (-60, -50, -45):
        assert _utterances(noise(5000, level)) == [], level


def test_speech_in_noise_is_detected_with_its_timing():
    floor = noise(6000, -45)
    speech = silence(1500) + tone(1200, 220, 2000) + silence(3300)  # about -27 dBFS: 18 dB over the noise
    mixed = (
        (np.frombuffer(speech, dtype=np.int16).astype(np.int32) + np.frombuffer(floor, dtype=np.int16))
        .astype(np.int16)
        .tobytes()
    )
    utts = _utterances(mixed)
    assert len(utts) == 1
    start, end = utts[0]
    assert 1200 <= start <= 1520 and 2600 <= end <= 2760  # within a frame or two of the real edges, plus pre-roll


def test_loud_steady_noise_is_learned_and_speech_at_10_db_snr_is_one_turn():
    # Noise about -27 dBFS: louder than the detector's fixed threshold, as in a busy room or near traffic.
    pcm = with_noise(silence(4000) + tone(1500, 300, 4000) + silence(2500), snr_db=10)
    utts = _utterances(pcm)
    # The noise is learned within the first 0.2 s; after that only the speech is a turn.
    assert len([u for u in utts if u[0] >= 300]) == 1 and all(u[1] <= 300 for u in utts[:-1]), utts
    start, end = utts[-1]
    assert 3600 <= start <= 4100 and 5300 <= end <= 5600, utts


@pytest.mark.parametrize(
    ("lang", "name", "greeting"),
    [
        ("hi-IN", "Hindi", "नमस्ते, सनराइज़ डेंटल में आपका स्वागत है।"),
        ("hi-Latn-IN", "Hinglish", "Namaste, Sunrise Dental mein aapka swagat hai."),
        ("en-IN", "Indian English", "Hello, welcome to Sunrise Dental."),
        ("en-US", "US English", "Hi, thanks for calling Sunrise Dental."),
    ],
)
def test_each_launch_language_runs_through_the_engine(lang, name, greeting):
    seen: list[tuple[str, str | None]] = []

    class LangBackend(FakeBackend):
        async def stt(self, wav, language, request_id):
            seen.append(("stt", language))
            return await super().stt(wav, language, request_id)

        async def tts(self, text, language, voice, request_id):
            seen.append(("tts", language))
            return await super().tts(text, language, voice, request_id)

    reply = "जी हाँ। शुक्रवार सुबह दस बजे खाली है।" if lang == "hi-IN" else "Yes. Friday at ten is free."
    be = LangBackend(reply=reply)
    ch = ScriptedChannel([silence(2500), tone(900), silence(4000)], speed=20.0, tail_ms=1500)
    reason = asyncio.run(CallSession(be, ch, boot(language=lang, greeting=greeting), worker_id="w").run())
    assert reason == "caller_hangup"
    assert {lng for _, lng in seen} == {lang}  # STT and TTS were asked for this language every time
    system = be.llm_messages[0][0]["content"]
    assert f"Reply in {name}" in system
    agent = [s["text"] for s in be.segments if s["speaker"] == "agent"]
    assert agent[0] == greeting and all(s["language"] == lang for s in be.segments)
    # A Hindi reply is spoken clause by clause at the danda, like any other sentence end.
    if lang == "hi-IN":
        assert sum(1 for k, _ in seen if k == "tts") >= 3  # greeting + two clauses


def test_latency_target_is_configurable(client, monkeypatch, owner_engine, redis_client):  # noqa: F811
    monkeypatch.setattr(get_settings(), "voice_latency_target_ms", 1)
    t = register(client)
    mock_routes(client, t, owner_engine)
    a = make_agent(client, t)
    call_id, _, _ = _run_call(client, redis_client, t, a["id"], [silence(2500), tone(900), silence(5000)])
    q = client.get(f"/v1/calls/{call_id}/quality", headers=auth(t)).json()
    assert q["target_ms"] == 1 and q["within_target_percent"] == 0 and q["score"] < 100
