# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Voice engine behaviour with synthetic audio and a fake platform backend (no LiveKit, no network).
Audio runs at 20x real time; turn-taking is measured in audio time, so results do not depend on speed."""

import asyncio

import pytest

from xplovoice_engine.audio import from_wav, silence, to_wav, tone
from xplovoice_engine.backend import AiResult, Bootstrap, NoProviderError
from xplovoice_engine.channel import ScriptedChannel
from xplovoice_engine.clauses import ClauseSplitter
from xplovoice_engine.session import MESSAGES, CallSession
from xplovoice_engine.turns import EnergyVad, TurnDetector

SPEED = 20.0
WORD_MS = 200


class FakeBackend:
    def __init__(
        self,
        reply: str = "Sure. Your appointment is moved to Friday at ten.",
        fail: set[str] | None = None,
        heard: list[str] | None = None,
    ):
        self.reply, self.fail = reply, fail or set()
        self.heard = heard  # what STT "hears" on each caller turn, in order
        self.states: list[tuple[str, str | None]] = []
        self.events: list[dict] = []
        self.segments: list[dict] = []
        self.llm_messages: list[list[dict]] = []
        self.stt_calls = 0

    async def set_state(self, status, reason=None):
        self.states.append((status, reason))

    async def record(self, events=None, segments=None):
        self.events += events or []
        self.segments += segments or []

    async def stt(self, wav, language, request_id):
        if "stt" in self.fail:
            raise NoProviderError("stt")
        self.stt_calls += 1
        if self.heard is not None:
            return AiResult("Mock", "mock-stt", text=self.heard[self.stt_calls - 1])
        return AiResult("Mock", "mock-stt", text=f"caller turn {self.stt_calls}")

    async def llm(self, messages, language, request_id, info):
        if "llm" in self.fail:
            raise NoProviderError("llm")
        self.llm_messages.append(list(messages))
        for i, w in enumerate(self.reply.split(" ")):
            await asyncio.sleep(0.001)
            yield w if i == 0 else " " + w
        info.update(provider="Mock", model="mock-chat")

    async def tts(self, text, language, voice, request_id):
        if "tts" in self.fail:
            raise NoProviderError("tts")
        return AiResult(
            "Mock", "mock-tts", audio=to_wav(tone(WORD_MS * len(text.split()), 330, 1500)), mime="audio/wav"
        )


def boot(**cfg) -> Bootstrap:
    config = {
        "greeting": "Hello there.",
        "instructions": "Be brief.",
        "language": "en-IN",
        "max_call_seconds": 300,
        "silence_timeout_seconds": 15,
        "endpoint_silence_ms": 500,
        "barge_in_min_ms": 250,
        "interruptible": True,
    } | cfg
    return Bootstrap(
        "c1", "t1", "corr", "connecting", "Test agent", 1, config, "room", "ws://x", "tok", False, [], 0, 0.0
    )


def run(backend, script, b=None, tail_ms=1500):
    ch = ScriptedChannel(script, speed=SPEED, tail_ms=tail_ms)
    reason = asyncio.run(CallSession(backend, ch, b or boot(), worker_id="w-test").run())
    return reason, ch


def agent_lines(backend):
    return [s for s in backend.segments if s["speaker"] == "agent"]


def test_turn_detector_endpoints_after_silence_and_ignores_clicks():
    td = TurnDetector(EnergyVad(), endpoint_silence_ms=500)
    from xplovoice_engine.audio import frames

    out = [td.feed(f)[1] for f in frames(silence(300) + tone(60) + silence(700))]
    assert not any(out)  # 60 ms click is below the minimum speech length
    out = [td.feed(f)[1] for f in frames(tone(800) + silence(600))]
    utts = [u for u in out if u]
    assert len(utts) == 1 and 780 <= utts[0].end_ms - utts[0].start_ms <= 1020


def test_clause_splitter_starts_speech_on_first_clause():
    sp = ClauseSplitter()
    got = []
    for d in ["Sure", ".", " Your appointment", " is on Friday", ".", " Anything", " else?"]:
        got += sp.feed(d)
    assert got == ["Sure."]  # the first clause goes at once, to start speaking quickly
    assert sp.flush() == ["Your appointment is on Friday. Anything else?"]


def test_clause_splitter_groups_later_sentences_for_an_even_rhythm():
    sp = ClauseSplitter()
    text = (
        "Sure. Your appointment is on Friday at ten in the morning with Doctor Rao. Please arrive a little early. "
        "Bring your old reports. Is there anything else I can help with today?"
    )
    got = [c for w in text.split(" ") for c in sp.feed(w + " ")] + sp.flush()
    assert got[0] == "Sure."
    assert all(len(c) >= 40 for c in got[1:])  # no tiny chunks after the first
    assert " ".join(got) == text


def test_turn_detector_needs_sustained_speech_and_scattered_noise_does_not_barge_in():
    from xplovoice_engine.audio import frames

    td = TurnDetector(EnergyVad(), endpoint_silence_ms=500)
    blips = (tone(40) + silence(200)) * 10  # door knocks, clicks: never 60 ms of speech in a row
    assert not any(td.feed(f)[0] for f in frames(silence(300) + blips))
    td = TurnDetector(EnergyVad(), endpoint_silence_ms=2000)
    peak = 0
    for f in frames(silence(300) + (tone(100) + silence(300)) * 8):  # bursts of echo, far apart
        td.feed(f)
        peak = max(peak, td.speech_ms)
    assert peak < 250  # under the barge-in threshold, however many bursts there are


def test_steady_background_noise_is_learned_as_the_floor():
    from xplovoice_engine.audio import frames

    vad = EnergyVad()
    hum = tone(5000, freq=120, amp=1500)  # a loud fan or boosted mic hiss that never pauses
    voiced = [vad.is_speech(f) for f in frames(hum)]
    assert not any(voiced[-50:])  # after a few seconds it is background, not speech
    assert vad.is_speech(frames(tone(200, amp=9000))[3])  # someone actually talking is still heard


def test_full_conversation_turn():
    be = FakeBackend()
    reason, ch = run(be, [silence(2500), tone(900), silence(4000)])
    assert reason == "caller_hangup"
    assert be.states[0] == ("active", None) and be.states[-1] == ("completed", "caller_hangup")
    speakers = [(s["speaker"], s["text"]) for s in be.segments]
    assert speakers == [
        ("agent", "Hello there."),
        ("caller", "caller turn 1"),
        ("agent", "Sure. Your appointment is moved to Friday at ten."),
    ]
    assert [s["seq"] for s in be.segments] == [0, 1, 2]
    reply = [e["data"] for e in be.events if e["type"] == "turn.metrics" and e["data"]["kind"] == "reply"][0]
    for k in ("stt_ms", "llm_first_token_ms", "tts_first_audio_ms", "first_audible_ms", "endpoint_ms"):
        assert k in reply
    assert reply["providers"] == {"stt": "Mock / mock-stt", "llm": "Mock / mock-chat", "tts": "Mock / mock-tts"}
    # The model saw the caller's words after the greeting that was actually spoken.
    assert be.llm_messages[0][-2:] == [
        {"role": "assistant", "content": "Hello there."},
        {"role": "user", "content": "caller turn 1"},
    ]


def test_barge_in_cuts_reply_and_keeps_only_spoken_words():
    long_reply = " ".join(["word"] * 40) + "."  # one 8 second clause
    be = FakeBackend(reply=long_reply)
    # Caller asks, then interrupts about 2 s into the reply with 1 s of speech.
    reason, ch = run(be, [silence(1500), tone(800), silence(2500), tone(1000), silence(12000)])
    agent = agent_lines(be)
    interrupted = [a for a in agent if a["interrupted"]]
    assert len(interrupted) == 1
    n = len(interrupted[0]["text"].split())
    assert 3 <= n <= 15  # cut about 2 s in (10 words), not the full 40-word reply
    assert any(e["type"] == "barge_in" for e in be.events)
    # The second LLM call sees only what the caller heard of the interrupted reply.
    second = be.llm_messages[1]
    assert second[-2] == {"role": "assistant", "content": interrupted[0]["text"]}
    assert second[-1]["content"] == "caller turn 2"
    # The agent stopped talking soon after the caller started: well under the 8 s the reply would take.
    assert len(ch.heard) / 32000 < 30


def test_barge_in_during_a_long_many_clause_reply_does_not_freeze_the_call():
    """A long reply is synthesized ahead of playback until the clause queue is full. Interrupting it then must still
    stop the reply at once: the agent answers the caller's next words and notices the hang-up, instead of sitting in
    silence until the call's time limit (a 46-word answer froze a phone call this way)."""
    long_reply = " ".join(f"Clause {i} has a few words." for i in range(12))
    be = FakeBackend(reply=long_reply)
    reason, ch = run(
        be, [silence(1500), tone(800), silence(3000), tone(1000), silence(6000)], b=boot(max_call_seconds=3000)
    )
    assert reason == "caller_hangup"
    assert any(e["type"] == "barge_in" for e in be.events)
    agent = agent_lines(be)
    assert agent[1]["interrupted"] and len(agent) == 3  # greeting, the cut reply, then the reply to turn 2
    assert len(be.llm_messages) == 2  # the caller's second turn got its own reply
    assert be.llm_messages[1][-1]["content"] == "caller turn 2"


def test_short_backchannel_does_not_interrupt():
    be = FakeBackend(reply=" ".join(["word"] * 20) + ".")
    run(be, [silence(1500), tone(800), silence(2000), tone(100), silence(6000)])
    assert not any(a["interrupted"] for a in agent_lines(be))
    assert not any(e["type"] == "barge_in" for e in be.events)


def test_not_interruptible_agent_finishes_its_reply():
    be = FakeBackend(reply=" ".join(["word"] * 20) + ".")
    run(be, [silence(1500), tone(800), silence(2000), tone(1000), silence(6000)], b=boot(interruptible=False))
    assert not any(a["interrupted"] for a in agent_lines(be))


@pytest.mark.parametrize("stage", ["stt", "llm"])
def test_no_provider_plays_fixed_message_and_ends(stage):
    be = FakeBackend(fail={stage})
    reason, _ = run(be, [silence(1500), tone(800), silence(5000)])
    assert reason == "no_provider" and be.states[-1] == ("failed", "no_provider")
    assert agent_lines(be)[-1]["text"] == MESSAGES["unavailable"]


def test_no_tts_ends_cleanly_without_audio():
    be = FakeBackend(fail={"tts"})
    reason, ch = run(be, [silence(3000)])
    assert reason == "no_provider" and len(ch.heard) == 0


def test_silence_prompts_then_ends():
    be = FakeBackend()
    reason, _ = run(be, [silence(1000)], b=boot(silence_timeout_seconds=5), tail_ms=20000)
    assert reason == "silence_timeout"
    texts = [a["text"] for a in agent_lines(be)]
    assert texts == ["Hello there.", MESSAGES["still_there"], MESSAGES["silence_bye"]]


def test_max_duration_guard():
    be = FakeBackend()
    reason, _ = run(be, [silence(1000)], b=boot(max_call_seconds=30, silence_timeout_seconds=60), tail_ms=60000)
    assert reason == "max_duration"
    assert agent_lines(be)[-1]["text"] == MESSAGES["time_limit"]


def test_resumed_call_keeps_history_and_apologises():
    be = FakeBackend()
    b = boot()
    b.resumed, b.next_seq = True, 5
    b.history = [{"speaker": "agent", "text": "Hello there."}, {"speaker": "caller", "text": "I need a cleaning."}]
    run(be, [silence(2500), tone(800), silence(4000)], b=b)
    assert be.segments[0] == {**be.segments[0], "speaker": "agent", "text": MESSAGES["resumed"], "seq": 5}
    assert {"role": "user", "content": "I need a cleaning."} in be.llm_messages[0]


def test_audio_roundtrip_resamples_to_16k():
    pcm24 = tone(500)  # pretend it is 24 kHz
    wav = to_wav(pcm24, 24000)
    assert abs(len(from_wav(wav)) - len(pcm24) * 16000 / 24000) <= 2


# ---------------------------------------------------------------------------------------------- Phase 4 settings
ESCALATION = {
    "enabled": True,
    "phrases": ["speak to a human", "manager"],
    "max_unclear_turns": 2,
    "action": "take_message",
    "message": "I'll pass your message to the team.",
}
TWO_TURNS = [silence(1500), tone(800), silence(3500), tone(800), silence(5000)]


def test_caller_asking_for_a_person_is_escalated():
    be = FakeBackend(heard=["Can I speak to a HUMAN please"])
    reason, _ = run(be, [silence(1500), tone(800), silence(5000)], b=boot(escalation=ESCALATION))
    assert reason == "escalated" and be.states[-1] == ("completed", "escalated")
    assert agent_lines(be)[-1]["text"] == "I'll pass your message to the team."
    ev = [e["data"] for e in be.events if e["type"] == "escalation.requested"][0]
    assert ev["trigger"] == "speak to a human" and ev["action"] == "take_message"
    assert be.llm_messages == []  # handed over without asking the model


def test_transfer_escalation_ends_with_transfer_requested():
    be = FakeBackend(heard=["get me the manager"])
    esc = ESCALATION | {"action": "transfer", "message": "Please hold while I connect you."}
    reason, _ = run(be, [silence(1500), tone(800), silence(5000)], b=boot(escalation=esc))
    assert reason == "transfer_requested"
    assert agent_lines(be)[-1]["text"] == "Please hold while I connect you."


def test_unclear_turns_get_the_fallback_line_then_escalate():
    be = FakeBackend(heard=["", ""])
    cfg = boot(escalation=ESCALATION, messages={"unclear": "Pardon, could you repeat that?"})
    reason, _ = run(be, TWO_TURNS, b=cfg)
    texts = [a["text"] for a in agent_lines(be)]
    assert texts[1] == "Pardon, could you repeat that?"
    assert reason == "escalated" and texts[-1] == "I'll pass your message to the team."
    assert [e["data"]["trigger"] for e in be.events if e["type"] == "escalation.requested"] == ["unclear"]


def test_escalation_off_never_hands_over():
    be = FakeBackend(heard=["manager", "manager"])
    reason, _ = run(be, TWO_TURNS, b=boot(escalation=ESCALATION | {"enabled": False}))
    assert reason == "caller_hangup" and not any(e["type"] == "escalation.requested" for e in be.events)


def test_after_hours_plays_closed_message_and_ends():
    be = FakeBackend()
    reason, _ = run(be, [silence(1000)], b=boot(closed="We're closed. Please call back tomorrow."), tail_ms=8000)
    assert reason == "after_hours"
    assert [a["text"] for a in agent_lines(be)] == ["We're closed. Please call back tomorrow."]
    assert any(e["type"] == "after_hours" for e in be.events)


def test_agent_fallback_message_replaces_the_default():
    be = FakeBackend(fail={"llm"})
    reason, _ = run(
        be, [silence(1500), tone(800), silence(5000)], b=boot(messages={"unavailable": "Our line is busy."})
    )
    assert reason == "no_provider" and agent_lines(be)[-1]["text"] == "Our line is busy."


def test_backend_passes_tool_events_and_notices_to_the_session():
    """The worker's SSE reader hands tool progress and notices (such as tools being unavailable) to the session,
    which forwards them to the browser as data messages."""
    import httpx

    from xplovoice_engine.backend import HttpBackend

    sse = (
        'data: {"t": "One moment."}\n\n'
        'data: {"tool": {"name": "book_appointment", "label": "Booking", "status": "succeeded"}}\n\n'
        'data: {"notice": {"code": "tools_unavailable", "message": "x"}}\n\n'
        'data: {"done": true, "provider": "Mock", "model": "mock-chat"}\n\n'
    )
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=sse))

    async def go():
        b = HttpBackend("http://api", "k", "c1", "tok", transport=transport)
        tools, notices = [], []
        info = {"on_tool": tools.append, "on_notice": notices.append}
        said = [t async for t in b.llm([], "en-IN", "r1", info)]
        await b.aclose()
        return said, tools, notices, info

    said, tools, notices, info = asyncio.run(go())
    assert said == ["One moment."] and tools[0]["status"] == "succeeded"
    assert notices == [{"code": "tools_unavailable", "message": "x"}] and info["provider"] == "Mock"


def test_empty_model_reply_is_never_silence():
    """A model that answers with nothing (or only runs a tool) must not leave the caller in silence."""
    be = FakeBackend(reply="")
    reason, _ = run(be, [silence(2500), tone(900), silence(4000)])
    assert reason == "caller_hangup"
    assert agent_lines(be)[-1]["text"] == MESSAGES["no_reply"]
    assert any(e["type"] == "empty_reply" for e in be.events)


class FlakyBackend(FakeBackend):
    """The first speech-to-text request fails with an unexpected error (a timeout, a 500)."""

    async def stt(self, wav, language, request_id):
        if self.stt_calls == 0:
            self.stt_calls += 1
            raise RuntimeError("upstream timeout")
        return await super().stt(wav, language, request_id)


def test_a_failed_turn_apologises_and_the_call_goes_on():
    be = FlakyBackend()
    reason, _ = run(be, [silence(2500), tone(900), silence(4000), tone(900), silence(4000)])
    assert reason == "caller_hangup"
    texts = [a["text"] for a in agent_lines(be)]
    assert texts[1] == MESSAGES["hiccup"] and texts[-1] == be.reply
    assert any(e["type"] == "turn_failed" for e in be.events)


def test_short_noise_that_transcribes_to_nothing_is_ignored_not_answered():
    be = FakeBackend(heard=["", "I need a cleaning."])
    run(
        be, [silence(1500), tone(200), silence(2000), tone(900), silence(4000)], b=boot(messages={"unclear": "Pardon?"})
    )
    texts = [a["text"] for a in agent_lines(be)]
    assert "Pardon?" not in texts and len(texts) == 2  # the greeting, then the real answer
    assert any(e["type"] == "noise_ignored" for e in be.events)


class SlowSttBackend(FakeBackend):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.wav_ms: list[int] = []

    async def stt(self, wav, language, request_id):
        await asyncio.sleep(1.0 / SPEED)  # one second of audio time
        self.wav_ms.append(len(from_wav(wav)) * 1000 // 32000)
        return await super().stt(wav, language, request_id)


def test_caller_pausing_mid_sentence_is_answered_once_for_the_whole_sentence():
    be = SlowSttBackend(heard=["I need a cleaning on Friday."])
    run(be, [silence(1500), tone(800), silence(550), tone(800), silence(5000)])
    assert be.stt_calls == 1 and be.wav_ms[0] >= 1600  # both halves went to speech-to-text together
    assert [s["speaker"] for s in be.segments] == ["agent", "caller", "agent"]
