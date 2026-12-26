# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Adapter contract tests (M03): each vendor adapter is exercised against recorded response shapes through an
httpx MockTransport. No network, no real keys. Verifies parsing, usage in provider units, auth headers and error
classification."""

import asyncio
import base64
import io
import json
import wave

import httpx
import pytest

from xplovoice_api.modules.m03_ai.adapters import base
from xplovoice_api.modules.m03_ai.adapters.anthropic import AnthropicChat
from xplovoice_api.modules.m03_ai.adapters.base import (
    ChatMessage,
    Endpoint,
    LLMRequest,
    LLMUsage,
    ProviderError,
    wav_seconds,
)
from xplovoice_api.modules.m03_ai.adapters.deepgram import DeepgramSTT
from xplovoice_api.modules.m03_ai.adapters.elevenlabs import ElevenLabsTTS
from xplovoice_api.modules.m03_ai.adapters.openai import OpenAIChat, OpenAISpeech, OpenAITranscribe, split_text
from xplovoice_api.modules.m03_ai.adapters.sarvam import SarvamSTT, SarvamTTS

REQ = LLMRequest(model="m", messages=[ChatMessage("system", "Be brief."), ChatMessage("user", "Namaste")])


def wav(seconds: float = 1.0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * int(16000 * seconds))
    return buf.getvalue()


@pytest.fixture
def transport():
    seen: list[httpx.Request] = []
    handler: dict = {}

    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler["fn"](request)

    base.set_transport(httpx.MockTransport(route))
    yield seen, handler
    base.set_transport(None)


def collect(agen):
    async def go():
        return [e async for e in agen]

    return asyncio.run(go())


def sse(events: list[str]) -> httpx.Response:
    return httpx.Response(
        200, content="".join(f"data: {e}\n\n" for e in events).encode(), headers={"content-type": "text/event-stream"}
    )


def test_openai_stream_parses_text_and_reported_usage(transport):
    seen, h = transport
    h["fn"] = lambda r: sse(
        [
            json.dumps({"choices": [{"delta": {"content": "Hello"}}]}),
            json.dumps({"choices": [{"delta": {"content": " there"}}]}),
            json.dumps({"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 2}}),
            "[DONE]",
        ]
    )
    events = collect(OpenAIChat().stream_chat(Endpoint("https://api.example/v1", "sk-test"), REQ))
    assert "".join(e.text for e in events if hasattr(e, "text")) == "Hello there"
    assert events[-1] == LLMUsage(12, 2)
    req = seen[0]
    assert req.url.path == "/v1/chat/completions" and req.headers["authorization"] == "Bearer sk-test"
    body = json.loads(req.content)
    assert body["stream"] is True and body["stream_options"] == {"include_usage": True}


def test_self_hosted_openai_compatible_sends_no_auth_header(transport):
    seen, h = transport
    h["fn"] = lambda r: sse([json.dumps({"choices": [{"delta": {"content": "ok"}}]}), "[DONE]"])
    collect(OpenAIChat().stream_chat(Endpoint("http://ollama:11434/v1", None), REQ))
    assert "authorization" not in seen[0].headers


def test_anthropic_stream_usage_split_across_events(transport):
    seen, h = transport
    h["fn"] = lambda r: sse(
        [
            json.dumps({"type": "message_start", "message": {"usage": {"input_tokens": 20}}}),
            json.dumps({"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hi"}}),
            json.dumps({"type": "message_delta", "usage": {"output_tokens": 3}}),
            json.dumps({"type": "message_stop"}),
        ]
    )
    events = collect(AnthropicChat().stream_chat(Endpoint("https://api.anthropic.example", "ak"), REQ))
    assert events[0].text == "Hi" and events[-1] == LLMUsage(20, 3)
    body = json.loads(seen[0].content)
    assert body["system"] == "Be brief." and all(m["role"] != "system" for m in body["messages"])
    assert seen[0].headers["x-api-key"] == "ak" and "anthropic-version" in seen[0].headers


def test_openai_transcription_meters_reported_duration(transport):
    _, h = transport
    h["fn"] = lambda r: httpx.Response(200, json={"text": "namaste", "language": "hindi", "duration": 2.5})
    r = asyncio.run(
        OpenAITranscribe().transcribe(
            Endpoint("https://api.example/v1", "k"), model="w", audio=wav(), mime="audio/wav", language="hi-IN"
        )
    )
    assert r.text == "namaste" and r.audio_seconds == 2.5


def test_deepgram_parses_transcript_and_duration(transport):
    seen, h = transport
    h["fn"] = lambda r: httpx.Response(
        200,
        json={
            "metadata": {"duration": 1.75},
            "results": {"channels": [{"alternatives": [{"transcript": "hello world"}]}]},
        },
    )
    r = asyncio.run(
        DeepgramSTT().transcribe(
            Endpoint("https://dg.example", "dgk"), model="nova", audio=wav(), mime="audio/wav", language="en-US"
        )
    )
    assert (r.text, r.audio_seconds) == ("hello world", 1.75)
    assert seen[0].headers["authorization"] == "Token dgk" and seen[0].url.params["language"] == "en-US"


def test_elevenlabs_returns_wav_audio_and_characters(transport):
    seen, h = transport
    h["fn"] = lambda r: httpx.Response(200, content=b"\x00\x00" * 1600, headers={"content-type": "audio/pcm"})
    r = asyncio.run(
        ElevenLabsTTS().synthesize(
            Endpoint("https://el.example", "xik"), model="multi", text="Hello!", voice="v1", language="en-US"
        )
    )
    assert r.mime == "audio/wav" and wav_seconds(r.audio) == 0.1 and r.characters == 6
    assert seen[0].url.path == "/v1/text-to-speech/v1" and seen[0].headers["xi-api-key"] == "xik"
    assert seen[0].url.params["output_format"] == "pcm_16000"


def test_groq_tts_splits_long_text_and_joins_wavs(transport):
    seen, h = transport
    h["fn"] = lambda r: httpx.Response(200, content=wav(0.5), headers={"content-type": "audio/wav"})
    ep = Endpoint("https://api.groq.com/openai/v1", "gsk")
    text = "Thank you for calling the clinic. " * 10  # about 340 characters, over Groq's 200 limit
    r = asyncio.run(
        OpenAISpeech().synthesize(ep, model="canopylabs/orpheus-v1-english", text=text, voice=None, language="en")
    )
    assert len(seen) == 2 and wav_seconds(r.audio) == 1.0 and r.characters == len(text)
    bodies = [json.loads(s.content) for s in seen]
    assert all(len(b["input"]) <= 200 and b["voice"] == "troy" and b["response_format"] == "wav" for b in bodies)
    assert " ".join(b["input"] for b in bodies) == text.strip()
    assert seen[0].url.path == "/openai/v1/audio/speech" and seen[0].headers["authorization"] == "Bearer gsk"


def test_openai_transcribe_uploads_a_file_name_with_an_extension(transport):
    seen, h = transport
    h["fn"] = lambda r: httpx.Response(200, json={"text": "hi", "duration": 1.0})
    ep = Endpoint("https://api.groq.com/openai/v1", "gsk")
    asyncio.run(
        OpenAITranscribe().transcribe(ep, model="whisper-large-v3-turbo", audio=wav(), mime="audio/wav", language="en")
    )
    asyncio.run(OpenAITranscribe().transcribe(ep, model="w", audio=b"x", mime="audio/webm;codecs=opus", language=None))
    assert b'filename="audio.wav"' in seen[0].content and b'filename="audio.webm"' in seen[1].content


def test_split_text_keeps_pieces_under_limit():
    assert split_text("short", 200) == ["short"]
    assert [len(p) for p in split_text("a" * 450, 200)] == [200, 200, 50]


def test_sarvam_tts_decodes_base64_and_stt_meters_wav_length(transport):
    _, h = transport
    h["fn"] = lambda r: httpx.Response(200, json={"audios": [base64.b64encode(b"RIFFdata").decode()]})
    t = asyncio.run(
        SarvamTTS().synthesize(
            Endpoint("https://sv.example", "s"), model="bulbul", text="नमस्ते", voice=None, language="hi-IN"
        )
    )
    assert t.audio == b"RIFFdata" and t.characters == len("नमस्ते")
    h["fn"] = lambda r: httpx.Response(200, json={"transcript": "नमस्ते", "language_code": "hi-IN"})
    s = asyncio.run(
        SarvamSTT().transcribe(
            Endpoint("https://sv.example", "s"), model="saarika", audio=wav(3.0), mime="audio/wav", language="hi-IN"
        )
    )
    assert s.text == "नमस्ते" and abs(s.audio_seconds - 3.0) < 0.01


def test_sarvam_bulbul_v4_flash_request_matches_documented_contract(transport):
    seen, h = transport
    h["fn"] = lambda r: httpx.Response(200, json={"request_id": "r1", "audios": [base64.b64encode(wav(0.2)).decode()]})
    ep = Endpoint("https://sv.example", "sk-sarvam")
    r = asyncio.run(
        SarvamTTS().synthesize(
            ep, model="bulbul:v4-flash", text="Aapka appointment confirm hai", voice=None, language="hi-Latn-IN"
        )
    )
    assert r.mime == "audio/wav" and wav_seconds(r.audio) == 0.2 and r.characters == 29
    req = seen[0]
    assert req.method == "POST" and req.url.path == "/text-to-speech"
    assert req.headers["api-subscription-key"] == "sk-sarvam" and "authorization" not in req.headers
    body = json.loads(req.content)
    assert body["model"] == "bulbul:v4-flash" and body["language_code"] == "hi-IN"  # Hinglish is sent as hi-IN
    assert body["speaker"] == "shubh_enhi_ads"  # documented v4 Flash default, always sent
    assert body["speech_sample_rate"] == 16000 and body["output_audio_codec"] == "wav"

    asyncio.run(
        SarvamTTS().synthesize(ep, model="bulbul:v4-flash", text="Hello", voice="simran_en_customer", language="en-US")
    )
    body = json.loads(seen[1].content)
    assert body["speaker"] == "simran_en_customer" and body["language_code"] == "en-IN"


@pytest.mark.parametrize(
    ("language", "sent"),
    [(None, "hi-IN"), ("ta-IN", "ta-IN"), ("te", "te-IN"), ("or-IN", "od-IN"), ("en-US", "en-IN"), ("fr-FR", "hi-IN")],
)
def test_sarvam_tts_language_is_one_the_api_accepts(language, sent):
    from xplovoice_api.modules.m03_ai.adapters.sarvam import tts_language

    assert tts_language(language) == sent


def test_sarvam_v4_flash_refuses_v3_voice_and_overlong_text_without_calling(transport):
    seen, _ = transport
    ep = Endpoint("https://sv.example", "s")
    with pytest.raises(ProviderError) as e:
        asyncio.run(SarvamTTS().synthesize(ep, model="bulbul:v4-flash", text="Hi", voice="shubh", language="hi-IN"))
    assert "v3 voice" in str(e.value) and not e.value.retryable and not e.value.availability
    with pytest.raises(ProviderError) as e:
        asyncio.run(SarvamTTS().synthesize(ep, model="bulbul:v4-flash", text="a" * 2501, voice=None, language="hi-IN"))
    assert "2500" in str(e.value) and not e.value.retryable
    assert seen == []


def test_sarvam_bulbul_v3_request_sends_a_documented_speaker(transport):
    seen, h = transport
    h["fn"] = lambda r: httpx.Response(200, json={"request_id": "r", "audios": [base64.b64encode(wav(0.1)).decode()]})
    ep = Endpoint("https://sv.example", "s")
    asyncio.run(SarvamTTS().synthesize(ep, model="bulbul:v3", text="Namaste", voice=None, language="hi-IN"))
    asyncio.run(SarvamTTS().synthesize(ep, model="bulbul:v3", text="Namaste", voice="Ritu", language="hi-IN"))
    first, second = (json.loads(r.content) for r in seen)
    assert first["model"] == "bulbul:v3" and first["speaker"] == "shubh" and first["language_code"] == "hi-IN"
    assert first["speech_sample_rate"] == 16000 and first["output_audio_codec"] == "wav"
    assert second["speaker"] == "ritu"  # speaker ids are lowercase and case-sensitive
    with pytest.raises(ProviderError) as e:
        asyncio.run(SarvamTTS().synthesize(ep, model="bulbul:v3", text="Hi", voice="shubh_enhi_ads", language=None))
    assert "v4-flash voice" in str(e.value) and not e.value.retryable and len(seen) == 2


def test_sarvam_400_names_error_code_and_flags_an_undocumented_model_without_echoing_text(transport):
    _, h = transport
    h["fn"] = lambda r: httpx.Response(
        400,
        json={
            "error": {"message": "secret caller words", "code": "invalid_request_error", "request_id": "20261129_ab"}
        },
    )
    with pytest.raises(ProviderError) as e:
        asyncio.run(
            SarvamTTS().synthesize(
                Endpoint("https://sv.example", "s"),
                model="bulbul:v2",
                text="secret caller words",
                voice=None,
                language="hi-IN",
            )
        )
    msg = str(e.value)
    assert msg.startswith("sarvam-tts: request rejected (400)") and "code invalid_request_error" in msg
    assert "request_id 20261129_ab" in msg and "'bulbul:v2' is not a model Sarvam documents" in msg
    assert "bulbul:v3 or bulbul:v4-flash" in msg and "secret" not in msg
    assert e.value.status == 400 and not e.value.retryable and not e.value.availability


@pytest.mark.parametrize(
    ("code", "availability", "retryable"),
    [(401, False, False), (429, False, True), (503, True, True), (400, False, False)],
)
def test_error_classification_never_includes_response_body(transport, code, availability, retryable):
    _, h = transport
    h["fn"] = lambda r: httpx.Response(code, json={"error": "secret user prompt echoed here"})
    with pytest.raises(ProviderError) as e:
        collect(OpenAIChat().stream_chat(Endpoint("https://api.example/v1", "k"), REQ))
    assert (e.value.availability, e.value.retryable) == (availability, retryable)
    assert "secret user prompt" not in str(e.value)


def test_connection_failure_is_an_availability_error(transport):
    _, h = transport

    def boom(r):
        raise httpx.ConnectError("refused")

    h["fn"] = boom
    with pytest.raises(ProviderError) as e:
        asyncio.run(
            DeepgramSTT().transcribe(
                Endpoint("https://dg.example", "k"), model="nova", audio=wav(), mime="audio/wav", language=None
            )
        )
    assert e.value.availability is True
