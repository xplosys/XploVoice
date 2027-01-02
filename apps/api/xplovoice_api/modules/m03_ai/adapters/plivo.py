# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Plivo speech models: Mayna speech-to-text and Koyal text-to-speech, for Indian languages and English.

API reference: https://www.plivo.com/docs/models/speech-to-text/api/batch and
https://www.plivo.com/docs/models/text-to-speech/api/stream. Both live under /v1/Account/{auth_id}/ and use HTTP
Basic auth with the Plivo Auth ID and Auth Token, so the credential is stored as one secret "AUTH_ID:AUTH_TOKEN"
(see `split_credentials`). Endpoint.base_url is "https://api.plivo.com/v1"."""

import base64
import re

import httpx

from .base import (
    Endpoint,
    ProviderError,
    STTAdapter,
    STTResult,
    TTSAdapter,
    TTSResult,
    http,
    pcm16_to_wav,
    raise_for,
    wav_seconds,
)

# Auth IDs are account (MA...) or subaccount (SA...) ids: upper-case letters and digits.
_AUTH_ID = re.compile(r"^[A-Z0-9]{10,40}$")
_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
CREDENTIAL_HINT = "Enter your Plivo Auth ID and Auth Token as AUTH_ID:AUTH_TOKEN"


def split_credentials(secret: str | None) -> tuple[str, str] | None:
    """(auth_id, auth_token) from "AUTH_ID:AUTH_TOKEN", or None when the secret is not in that form."""
    auth_id, sep, token = (secret or "").strip().partition(":")
    auth_id, token = auth_id.strip(), token.strip()
    if not sep or not _AUTH_ID.match(auth_id) or len(token) < 8 or ":" in token:
        return None
    return auth_id, token


def _account(ep: Endpoint, what: str) -> tuple[str, dict[str, str]]:
    creds = split_credentials(ep.secret)
    if creds is None:
        raise ProviderError(f"{what}: {CREDENTIAL_HINT}", availability=False, retryable=False)
    auth_id, token = creds
    basic = base64.b64encode(f"{auth_id}:{token}".encode()).decode()
    return f"{ep.base_url}/Account/{auth_id}", {"Authorization": f"Basic {basic}"}


def _rejected(r: httpx.Response, what: str) -> None:
    """raise_for, plus Plivo's error code and api_id. Plivo's error message is never included: it can echo input."""
    try:
        raise_for(r, what)
    except ProviderError as e:
        detail: list[str] = []
        try:
            body = r.json()
        except ValueError:
            body = {}
        if isinstance(body, dict):
            for key in ("code", "api_id"):
                v = body.get(key)
                if isinstance(v, str) and _SAFE_TOKEN.match(v):
                    detail.append(f"{key} {v}")
        msg = str(e) + (f" [{', '.join(detail)}]" if detail else "")
        raise ProviderError(msg, status=e.status, availability=e.availability, retryable=e.retryable) from None


async def _verify(ep: Endpoint, service: str) -> bool | None:
    """Lists the account's models: free, and fails with 401/403 on a wrong Auth ID or Auth Token."""
    if split_credentials(ep.secret) is None:
        return False
    url, headers = _account(ep, f"plivo-{service.lower()}")
    try:
        r = await http().get(f"{url}/{service}/Models/", headers=headers)
    except httpx.TransportError:
        return False
    return r.is_success


# ------------------------------------------------------------------ Mayna speech-to-text
STT_MODEL = "mayna-v1"
# Languages mayna-v1 lists (GET /STT/Models/). "multi" transcribes code-switched speech in up to four of them.
STT_LANGUAGES = ("as", "bn", "en", "es", "gu", "hi", "kn", "ml", "mr", "ne", "or", "pa", "ta", "te")
HINGLISH = ("hi", "en")
# Plivo takes WAV, MP3 or raw PCM; not Ogg, WebM, FLAC or MP4.
STT_MIMES = {
    "audio/wav": "audio/wav",
    "audio/x-wav": "audio/wav",
    "audio/wave": "audio/wav",
    "audio/mpeg": "audio/mpeg",
}
STT_MAX_BYTES = 10_000_000  # larger bodies need the URL mode with a callback


def stt_params(model: str, language: str | None) -> dict[str, str]:
    """Query parameters for a language tag such as "hi-IN", "en-IN" or "hi-Latn-IN" (Hinglish)."""
    params = {"model": model or STT_MODEL}
    tag = (language or "").strip()
    parts = tag.lower().split("-")
    base_lang = parts[0]
    if base_lang == "od":  # Sarvam-style code for Odia
        base_lang = "or"
    if not tag or "latn" in parts[1:] or base_lang in ("multi", "hinglish"):
        params["language"] = "multi"  # unknown or romanised Hindi: Hindi and English mixed, as callers speak
        params["mayna_languages"] = ",".join(HINGLISH)
    elif base_lang in STT_LANGUAGES:
        params["language"] = base_lang
    else:
        raise ProviderError(f"plivo-stt: Mayna does not transcribe '{tag}'", availability=False, retryable=False)
    return params


class PlivoSTT(STTAdapter):
    async def transcribe(self, ep: Endpoint, *, model: str, audio: bytes, mime: str, language: str | None) -> STTResult:
        content_type = STT_MIMES.get(mime.split(";")[0].strip().lower())
        if content_type is None:
            raise ProviderError("plivo-stt: send WAV or MP3 audio", availability=False, retryable=False)
        if len(audio) > STT_MAX_BYTES:
            raise ProviderError("plivo-stt: audio is over 10 MB", availability=False, retryable=False)
        url, headers = _account(ep, "plivo-stt")
        try:
            r = await http().post(
                f"{url}/STT/",
                params=stt_params(model, language),
                headers={**headers, "Content-Type": content_type},
                content=audio,
            )
        except httpx.TransportError as e:
            raise ProviderError(f"plivo-stt: connection failed ({type(e).__name__})") from None
        _rejected(r, "plivo-stt")
        body = r.json()
        channels = body.get("channels") or []
        text = " ".join(t for c in channels if isinstance(c, dict) and (t := (c.get("transcript") or "").strip()))
        seconds = body.get("duration") or wav_seconds(audio) or 0.0
        return STTResult(text=text, language=body.get("language"), audio_seconds=float(seconds))

    async def verify(self, ep: Endpoint) -> bool | None:
        return await _verify(ep, "STT")


# ------------------------------------------------------------------ Koyal text-to-speech
TTS_MODEL = "koyal-v1"
TTS_LANGUAGES = ("en-US", "en-GB", "en-IN", "en-AU", "hi", "bn", "ta", "te", "mr", "gu", "kn")
TTS_MAX_CHARS = 20000
# Voice calls play 16 kHz mono. Raw PCM is asked for and wrapped here: Plivo's streamed WAV header carries no sizes.
TTS_SAMPLE_RATE = 16000
# Documented voices (https://www.plivo.com/docs/models/text-to-speech/concepts/voices). Each speaks one language;
# English voices accept every English code but keep their accent.
DEFAULT_VOICES = {"hi": "6uWzc4xFj31t4jNJUaED", "en": "H25SvwivznBqsIx1R7hX"}  # Meera (Hindi), Nisha (en-IN)
_VOICE_ID = re.compile(r"^[A-Za-z0-9]{8,64}$")


def tts_language(language: str | None) -> str:
    """Koyal's language code for a tag: en-* stays (en-IN, en-US...), Indian languages drop the region, else auto."""
    tag = (language or "").strip()
    if not tag:
        return "auto"
    parts = tag.split("-")
    base_lang = parts[0].lower()
    if base_lang == "en":
        region = next((p.upper() for p in parts[1:] if len(p) == 2), "IN")
        code = f"en-{region}"
        return code if code in TTS_LANGUAGES else "en-IN"
    if "latn" in (p.lower() for p in parts[1:]):
        return "hi" if base_lang == "hi" else "auto"  # romanised Hindi is read by a Hindi voice
    return base_lang if base_lang in TTS_LANGUAGES else "auto"


class PlivoTTS(TTSAdapter):
    async def synthesize(
        self, ep: Endpoint, *, model: str, text: str, voice: str | None, language: str | None
    ) -> TTSResult:
        if len(text) > TTS_MAX_CHARS:
            raise ProviderError(
                f"plivo-tts: text is over {TTS_MAX_CHARS} characters", availability=False, retryable=False
            )
        lang = tts_language(language)
        voice_id = (voice or "").strip()
        if not voice_id:
            # No language given: an Indian English voice. A language Koyal lacks gets no silent stand-in.
            voice_id = DEFAULT_VOICES.get("en" if not language else lang.split("-")[0], "")
        if not voice_id:
            raise ProviderError(
                f"plivo-tts: choose a Koyal voice for '{language or 'this language'}'",
                availability=False,
                retryable=False,
            )
        if not _VOICE_ID.match(voice_id):
            raise ProviderError("plivo-tts: not a Plivo voice id", availability=False, retryable=False)
        url, headers = _account(ep, "plivo-tts")
        body = {
            "voice_id": voice_id,
            "text": text,
            "model_id": model or TTS_MODEL,
            "language": lang,
            "output_format": {"container": "raw", "encoding": "pcm_s16le", "sample_rate": TTS_SAMPLE_RATE},
        }
        try:
            r = await http().post(f"{url}/TTS/", headers=headers, json=body)
        except httpx.TransportError as e:
            raise ProviderError(f"plivo-tts: connection failed ({type(e).__name__})") from None
        _rejected(r, "plivo-tts")
        if not r.content:
            raise ProviderError("plivo-tts: empty response")
        return TTSResult(audio=pcm16_to_wav(r.content, TTS_SAMPLE_RATE), mime="audio/wav", characters=len(text))

    async def verify(self, ep: Endpoint) -> bool | None:
        return await _verify(ep, "TTS")
