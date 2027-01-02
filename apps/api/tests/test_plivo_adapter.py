# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Plivo Mayna (speech-to-text) and Koyal (text-to-speech) adapter contract: requests match Plivo's documented API
(https://www.plivo.com/docs/models/), usage is reported in provider units, errors never echo response text.
httpx MockTransport only; no network, no real credentials."""

import asyncio
import base64
import importlib.util
import io
import json
import pathlib
import wave

import httpx
import pytest

from xplovoice_api.modules.m03_ai.adapters import adapter_for, base
from xplovoice_api.modules.m03_ai.adapters.base import Endpoint, ProviderError, wav_seconds
from xplovoice_api.modules.m03_ai.adapters.plivo import (
    PlivoSTT,
    PlivoTTS,
    split_credentials,
    stt_params,
    tts_language,
)

AUTH_ID = "MAXXXXXXXXXXXXXXXXXX"
TOKEN = "test-token-not-real"
EP = Endpoint("https://api.plivo.example/v1", f"{AUTH_ID}:{TOKEN}")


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


def _basic(req: httpx.Request) -> str:
    return base64.b64decode(req.headers["authorization"].removeprefix("Basic ")).decode()


def test_registered_for_stt_and_tts():
    assert isinstance(adapter_for("plivo", "stt"), PlivoSTT)
    assert isinstance(adapter_for("plivo", "tts"), PlivoTTS)


@pytest.mark.parametrize(
    ("secret", "ok"),
    [
        (f"{AUTH_ID}:{TOKEN}", True),
        (f"  {AUTH_ID} : {TOKEN}  ", True),
        (TOKEN, False),  # token alone
        (f"{AUTH_ID}:", False),
        (f"ma-lower:{TOKEN}", False),
        (f"{AUTH_ID}:short", False),
        (f"{AUTH_ID}:{TOKEN}:extra", False),
        (None, False),
    ],
)
def test_credentials_are_auth_id_and_token(secret, ok):
    assert (split_credentials(secret) == (AUTH_ID, TOKEN)) is ok


def test_mayna_request_matches_documented_batch_contract(transport):
    seen, h = transport
    h["fn"] = lambda r: httpx.Response(
        200,
        json={
            "api_id": "148d6af0bee98c09",
            "request_id": "148d6af0bee98c09",
            "duration": 2.5,
            "language": "hi",
            "channels": [{"transcript": "नमस्ते, मुझे अपॉइंटमेंट चाहिए", "confidence": 0.93, "words": []}],
            "message": "transcription done",
        },
    )
    audio = wav(2.5)
    s = asyncio.run(PlivoSTT().transcribe(EP, model="mayna-v1", audio=audio, mime="audio/wav", language="hi-IN"))
    assert s.text == "नमस्ते, मुझे अपॉइंटमेंट चाहिए" and s.language == "hi" and s.audio_seconds == 2.5
    req = seen[0]
    assert req.method == "POST" and req.url.path == f"/v1/Account/{AUTH_ID}/STT/"
    assert dict(req.url.params) == {"model": "mayna-v1", "language": "hi"}
    assert req.headers["content-type"] == "audio/wav" and req.content == audio  # raw body, not multipart
    assert _basic(req) == f"{AUTH_ID}:{TOKEN}"


@pytest.mark.parametrize(
    ("language", "params"),
    [
        (None, {"language": "multi", "mayna_languages": "hi,en"}),  # callers mix Hindi and English
        ("hi-Latn-IN", {"language": "multi", "mayna_languages": "hi,en"}),  # Hinglish
        ("en-IN", {"language": "en"}),
        ("ta-IN", {"language": "ta"}),
        ("od-IN", {"language": "or"}),
        ("pa", {"language": "pa"}),
    ],
)
def test_mayna_language_parameters(language, params):
    assert stt_params("mayna-v1", language) == {"model": "mayna-v1", **params}


def test_mayna_refuses_unsupported_audio_and_language_without_calling(transport):
    seen, _ = transport
    with pytest.raises(ProviderError) as e:
        asyncio.run(PlivoSTT().transcribe(EP, model="mayna-v1", audio=b"x" * 100, mime="audio/webm", language="hi"))
    assert not e.value.retryable
    with pytest.raises(ProviderError):
        asyncio.run(PlivoSTT().transcribe(EP, model="mayna-v1", audio=wav(), mime="audio/wav", language="fr-FR"))
    with pytest.raises(ProviderError) as e:
        asyncio.run(
            PlivoSTT().transcribe(
                Endpoint(EP.base_url, TOKEN), model="mayna-v1", audio=wav(), mime="audio/wav", language="hi"
            )
        )
    assert "AUTH_ID:AUTH_TOKEN" in str(e.value)
    assert seen == []


def test_mayna_joins_channels_and_falls_back_to_wav_length(transport):
    _, h = transport
    h["fn"] = lambda r: httpx.Response(200, json={"channels": [{"transcript": "hello"}, {"transcript": " "}]})
    s = asyncio.run(PlivoSTT().transcribe(EP, model="mayna-v1", audio=wav(1.5), mime="audio/x-wav", language="en"))
    assert s.text == "hello" and abs(s.audio_seconds - 1.5) < 0.01


def test_koyal_request_matches_documented_stream_contract(transport):
    seen, h = transport
    pcm = b"\x01\x00" * 3200  # 0.2 s of 16 kHz mono
    h["fn"] = lambda r: httpx.Response(200, content=pcm, headers={"content-type": "application/octet-stream"})
    text = "आपका अपॉइंटमेंट कल सुबह दस बजे है"
    t = asyncio.run(PlivoTTS().synthesize(EP, model="koyal-v1", text=text, voice=None, language="hi-IN"))
    assert t.mime == "audio/wav" and wav_seconds(t.audio) == 0.2 and t.characters == len(text)
    req = seen[0]
    assert req.method == "POST" and req.url.path == f"/v1/Account/{AUTH_ID}/TTS/"
    assert _basic(req) == f"{AUTH_ID}:{TOKEN}"
    body = json.loads(req.content)
    assert body == {
        "voice_id": "6uWzc4xFj31t4jNJUaED",  # Meera, the documented Hindi voice
        "text": text,
        "model_id": "koyal-v1",
        "language": "hi",
        "output_format": {"container": "raw", "encoding": "pcm_s16le", "sample_rate": 16000},
    }
    assert None not in body.values()  # Plivo rejects null fields

    asyncio.run(PlivoTTS().synthesize(EP, model="koyal-v1", text="Hello", voice="3gVUACYdS3ibtu8qPruB", language="en"))
    body = json.loads(seen[1].content)
    assert body["voice_id"] == "3gVUACYdS3ibtu8qPruB" and body["language"] == "en-IN"


@pytest.mark.parametrize(
    ("language", "sent"),
    [
        (None, "auto"),
        ("en", "en-IN"),
        ("en-US", "en-US"),
        ("en-ZA", "en-IN"),
        ("hi-IN", "hi"),
        ("hi-Latn-IN", "hi"),
        ("ta-IN", "ta"),
        ("ml-IN", "auto"),
    ],
)
def test_koyal_language_codes_are_ones_the_api_accepts(language, sent):
    assert tts_language(language) == sent


def test_koyal_needs_a_voice_for_a_language_without_a_default(transport):
    seen, h = transport
    with pytest.raises(ProviderError) as e:
        asyncio.run(PlivoTTS().synthesize(EP, model="koyal-v1", text="নমস্কার", voice=None, language="bn-IN"))
    assert not e.value.retryable and seen == []
    with pytest.raises(ProviderError):
        asyncio.run(PlivoTTS().synthesize(EP, model="koyal-v1", text="Hi", voice="bad voice!", language="en"))
    with pytest.raises(ProviderError):
        asyncio.run(PlivoTTS().synthesize(EP, model="koyal-v1", text="a" * 20001, voice=None, language="en"))
    h["fn"] = lambda r: httpx.Response(200, content=b"\x00\x00")
    asyncio.run(PlivoTTS().synthesize(EP, model="koyal-v1", text="Hello", voice=None, language=None))
    assert json.loads(seen[0].content)["voice_id"] == "H25SvwivznBqsIx1R7hX"  # Nisha, Indian English


@pytest.mark.parametrize(
    ("status", "code", "availability", "retryable"),
    [
        (400, "insufficient_balance", False, False),
        (401, "unauthorized", False, False),
        (404, "voice_not_found", False, False),
        (429, "concurrency_limit", False, True),
        (503, "at_capacity", True, True),
    ],
)
def test_errors_name_plivo_code_without_echoing_text(transport, status, code, availability, retryable):
    _, h = transport
    h["fn"] = lambda r: httpx.Response(
        status, json={"api_id": "148d6af0bee98c09", "error": "secret caller words echoed", "code": code, "number": 1}
    )
    with pytest.raises(ProviderError) as e:
        asyncio.run(PlivoTTS().synthesize(EP, model="koyal-v1", text="Hi", voice=None, language="en"))
    assert (e.value.availability, e.value.retryable) == (availability, retryable)
    assert code in str(e.value) and "148d6af0bee98c09" in str(e.value)
    assert "secret caller words" not in str(e.value)


def test_verify_lists_models_and_reports_rejected_credentials(transport):
    seen, h = transport
    h["fn"] = lambda r: httpx.Response(200, json={"objects": [{"model_id": "mayna-v1"}]})
    assert asyncio.run(PlivoSTT().verify(EP)) is True
    assert seen[0].method == "GET" and seen[0].url.path == f"/v1/Account/{AUTH_ID}/STT/Models/"
    h["fn"] = lambda r: httpx.Response(401, json={"code": "unauthorized"})
    assert asyncio.run(PlivoTTS().verify(EP)) is False
    assert seen[1].url.path == f"/v1/Account/{AUTH_ID}/TTS/Models/"
    assert asyncio.run(PlivoTTS().verify(Endpoint(EP.base_url, TOKEN))) is False
    assert len(seen) == 2  # a malformed secret is refused without a request


def test_migration_seed_lists_documented_models_and_voices():
    spec = importlib.util.spec_from_file_location(
        "seed_0015", pathlib.Path(__file__).parents[1] / "migrations/versions/0015_plivo.py"
    )
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)  # type: ignore[union-attr]
    assert seed.down_revision == "0014_groq_tts" and "'plivo'" in seed.SEED
    assert "'mayna-v1'" in seed.SEED and "'koyal-v1'" in seed.SEED
    voices = json.loads(seed._voices())
    assert {v["id"] for v in voices} >= {"6uWzc4xFj31t4jNJUaED", "H25SvwivznBqsIx1R7hX"}
