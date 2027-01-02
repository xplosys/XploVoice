# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Sarvam AI: speech-to-text and text-to-speech for Indian languages (Hindi, Indian English, and others)."""

import base64
import re

import httpx

from .base import Endpoint, ProviderError, STTAdapter, STTResult, TTSAdapter, TTSResult, http, raise_for, wav_seconds


def _headers(ep: Endpoint) -> dict[str, str]:
    return {"api-subscription-key": ep.secret or ""}


class SarvamSTT(STTAdapter):
    async def transcribe(self, ep: Endpoint, *, model: str, audio: bytes, mime: str, language: str | None) -> STTResult:
        data = {"model": model, "language_code": language or "unknown"}
        try:
            r = await http().post(
                f"{ep.base_url}/speech-to-text",
                headers=_headers(ep),
                data=data,
                files={"file": ("audio.wav", audio, mime)},
            )
        except httpx.TransportError as e:
            raise ProviderError(f"sarvam-stt: connection failed ({type(e).__name__})") from None
        raise_for(r, "sarvam-stt")
        body = r.json()
        seconds = wav_seconds(audio)
        if seconds is None:
            raise ProviderError(
                "sarvam-stt: send WAV audio so duration can be metered", availability=False, retryable=False
            )
        return STTResult(text=body.get("transcript", ""), language=body.get("language_code"), audio_seconds=seconds)


# Bulbul text-to-speech (https://docs.sarvam.ai/api-reference/text-to-speech/convert). Languages the REST API
# accepts; anything else (en-US, hi-Latn-IN, a bare "hi") is mapped onto one of these by its base language.
TTS_LANGUAGES = ("bn-IN", "en-IN", "gu-IN", "hi-IN", "kn-IN", "ml-IN", "mr-IN", "od-IN", "pa-IN", "ta-IN", "te-IN")
TTS_MAX_CHARS = 2500  # REST limit per request
# Voice calls play 16 kHz mono; asking for it avoids a resample. WAV is also the API's default codec.
TTS_SAMPLE_RATE = 16000
V3 = "bulbul:v3"
V4_FLASH = "bulbul:v4-flash"
# The only `model` values Sarvam's API reference documents. Older ids (bulbul:v1, bulbul:v2) are no longer listed.
DOCUMENTED_MODELS = (V3, V4_FLASH)
# Documented default speakers. The docs say to always send a speaker, and speakers are not shared between models:
# bulbul:v3 uses plain names (e.g. "shubh"); v4 Flash uses personas of the form <name>_<language>_<style>.
V3_DEFAULT_SPEAKER = "shubh"
V4_FLASH_DEFAULT_SPEAKER = "shubh_enhi_ads"
_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")


def tts_language(language: str | None) -> str:
    if not language:
        return "hi-IN"
    if language in TTS_LANGUAGES:
        return language
    base_lang = language.split("-")[0].lower()
    if base_lang == "or":  # ISO 639-1 for Odia; Sarvam uses "od-IN"
        base_lang = "od"
    return next((c for c in TTS_LANGUAGES if c.split("-")[0] == base_lang), "hi-IN")


def _rejected(r: httpx.Response, model: str) -> None:
    """raise_for, plus Sarvam's error code and request id, and a hint when the model id is not a documented one.
    Sarvam's error message is never included: it can echo the request text."""
    try:
        raise_for(r, "sarvam-tts")
    except ProviderError as e:
        detail: list[str] = []
        try:
            err = r.json().get("error") or {}
        except ValueError:
            err = {}
        if isinstance(err, dict):
            for key in ("code", "request_id"):
                v = err.get(key)
                if isinstance(v, str) and _SAFE_TOKEN.match(v):
                    detail.append(f"{key} {v}")
        msg = str(e) + (f" [{', '.join(detail)}]" if detail else "")
        if e.status == 400 and model not in DOCUMENTED_MODELS:
            msg += f"; '{model}' is not a model Sarvam documents, use {' or '.join(DOCUMENTED_MODELS)}"
        raise ProviderError(msg, status=e.status, availability=e.availability, retryable=e.retryable) from None


class SarvamTTS(TTSAdapter):
    async def synthesize(
        self, ep: Endpoint, *, model: str, text: str, voice: str | None, language: str | None
    ) -> TTSResult:
        if len(text) > TTS_MAX_CHARS:
            raise ProviderError(
                f"sarvam-tts: text is over {TTS_MAX_CHARS} characters", availability=False, retryable=False
            )
        v4 = model.startswith("bulbul:v4")
        speaker = (voice or "").strip().lower() or None  # Sarvam speaker ids are lowercase and case-sensitive
        if speaker is None:
            speaker = V4_FLASH_DEFAULT_SPEAKER if v4 else V3_DEFAULT_SPEAKER if model == V3 else None
        if v4 and speaker and "_" not in speaker:
            raise ProviderError(
                f"sarvam-tts: '{speaker}' is a bulbul:v3 voice; choose a {model} voice",
                availability=False,
                retryable=False,
            )
        if model == V3 and speaker and "_" in speaker:
            raise ProviderError(
                f"sarvam-tts: '{speaker}' is a bulbul:v4-flash voice; choose a {model} voice",
                availability=False,
                retryable=False,
            )
        lang = tts_language(language)
        body: dict = {
            "text": text,
            "language_code": lang,
            # Older API versions named this field target_language_code; unknown fields are ignored by the API.
            "target_language_code": lang,
            "model": model,
            "speech_sample_rate": TTS_SAMPLE_RATE,
            "output_audio_codec": "wav",
        }
        if speaker:
            body["speaker"] = speaker
        try:
            r = await http().post(f"{ep.base_url}/text-to-speech", headers=_headers(ep), json=body)
        except httpx.TransportError as e:
            raise ProviderError(f"sarvam-tts: connection failed ({type(e).__name__})") from None
        _rejected(r, model)
        audios = r.json().get("audios") or []
        if not audios:
            raise ProviderError("sarvam-tts: empty response")
        return TTSResult(audio=base64.b64decode(audios[0]), mime="audio/wav", characters=len(text))
