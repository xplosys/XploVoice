# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""OpenAI-compatible API: OpenAI itself, and self-hosted servers that speak the same protocol (Ollama's /v1,
Faster-Whisper servers exposing /v1/audio/transcriptions). Chat uses streaming with include_usage so token counts
come from the provider, not estimates."""

import json
from collections.abc import AsyncIterator

import httpx

from .base import (
    ChatMessage,
    Endpoint,
    LLMAdapter,
    LLMEvent,
    LLMRequest,
    LLMUsage,
    ProviderError,
    STTAdapter,
    STTResult,
    TextDelta,
    ToolCall,
    TTSAdapter,
    TTSResult,
    http,
    parse_arguments,
    raise_for,
    wav_seconds,
)


def _headers(ep: Endpoint) -> dict[str, str]:
    return {"Authorization": f"Bearer {ep.secret}"} if ep.secret else {}


def _message(m: ChatMessage) -> dict:
    if m.role == "tool":
        return {"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content}
    out: dict = {"role": m.role, "content": m.content}
    if m.tool_calls:
        out["content"] = m.content or None
        out["tool_calls"] = [
            {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
            for c in m.tool_calls
        ]
    return out


class OpenAIChat(LLMAdapter):
    async def stream_chat(self, ep: Endpoint, req: LLMRequest) -> AsyncIterator[LLMEvent]:
        body: dict = {
            "model": req.model,
            "messages": [_message(m) for m in req.messages],
            "max_tokens": req.max_tokens,
            "temperature": req.temperature,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if req.tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {"name": t.name, "description": t.description, "parameters": t.parameters},
                }
                for t in req.tools
            ]
        calls: dict[int, dict] = {}
        try:
            async with http().stream("POST", f"{ep.base_url}/chat/completions", json=body, headers=_headers(ep)) as r:
                if not r.is_success:
                    await r.aread()
                    raise_for(r, "openai")
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    chunk = json.loads(data)
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        text = delta.get("content")
                        if text:
                            yield TextDelta(text)
                        for tc in delta.get("tool_calls") or []:
                            acc = calls.setdefault(int(tc.get("index", 0)), {"id": "", "name": "", "args": ""})
                            fn = tc.get("function") or {}
                            acc["id"] = tc.get("id") or acc["id"]
                            acc["name"] += fn.get("name") or ""
                            acc["args"] += fn.get("arguments") or ""
                    usage = chunk.get("usage")
                    if usage:
                        yield LLMUsage(int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0)))
            for i in sorted(calls):
                c = calls[i]
                yield ToolCall(c["id"] or f"call_{i}", c["name"], parse_arguments(c["args"]))
        except httpx.TransportError as e:
            raise ProviderError(f"openai: connection failed ({type(e).__name__})") from None

    async def verify(self, ep: Endpoint) -> bool | None:
        try:
            r = await http().get(f"{ep.base_url}/models", headers=_headers(ep))
        except httpx.TransportError:
            return False
        return r.is_success


AUDIO_EXTENSIONS = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mpeg": "mp3",
    "audio/mp4": "m4a",
    "audio/flac": "flac",
}


class OpenAITranscribe(STTAdapter):
    async def transcribe(self, ep: Endpoint, *, model: str, audio: bytes, mime: str, language: str | None) -> STTResult:
        data = {"model": model, "response_format": "verbose_json"}
        if language:
            data["language"] = language.split("-")[0]  # ISO-639-1 code
        try:
            r = await http().post(
                f"{ep.base_url}/audio/transcriptions",
                headers=_headers(ep),
                data=data,
                # Groq (and other OpenAI-compatible hosts) pick the decoder from the file extension.
                files={"file": (f"audio.{AUDIO_EXTENSIONS.get(mime.split(';')[0].strip(), 'wav')}", audio, mime)},
            )
        except httpx.TransportError as e:
            raise ProviderError(f"openai-stt: connection failed ({type(e).__name__})") from None
        raise_for(r, "openai-stt")
        body = r.json()
        seconds = body.get("duration") or wav_seconds(audio) or 0.0
        return STTResult(text=body.get("text", ""), language=body.get("language"), audio_seconds=float(seconds))

    async def verify(self, ep: Endpoint) -> bool | None:
        return await OpenAIChat().verify(ep)


# Groq's speech endpoint (Orpheus models) takes at most 200 characters per request and has no default voice
# (https://console.groq.com/docs/text-to-speech/orpheus), so longer text is sent in pieces and the WAVs joined.
GROQ_TTS_MAX_CHARS = 200
GROQ_DEFAULT_VOICES = {"canopylabs/orpheus-v1-english": "troy", "canopylabs/orpheus-arabic-saudi": "abdullah"}


def split_text(text: str, limit: int) -> list[str]:
    """Splits text into pieces of at most `limit` characters, preferring sentence, then word, boundaries."""
    import re

    pieces: list[str] = []
    current = ""
    for sentence in re.split(r"(?<=[.!?؟।])\s+", text.strip()):
        words = sentence.split()
        for word in words:
            while len(word) > limit:  # a single overlong token
                if current:
                    pieces.append(current)
                    current = ""
                pieces.append(word[:limit])
                word = word[limit:]
            candidate = f"{current} {word}" if current else word
            if len(candidate) <= limit:
                current = candidate
            else:
                pieces.append(current)
                current = word
    if current:
        pieces.append(current)
    return [p for p in pieces if p]


def join_wavs(parts: list[bytes]) -> bytes:
    """Concatenates PCM WAV files that share one format into a single WAV."""
    import io
    import wave

    if len(parts) == 1:
        return parts[0]
    frames: list[bytes] = []
    params = None
    for part in parts:
        try:
            with wave.open(io.BytesIO(part)) as w:
                params = params or w.getparams()
                frames.append(w.readframes(w.getnframes()))
        except (wave.Error, EOFError):
            raise ProviderError("openai-tts: provider returned audio that is not PCM WAV", retryable=False) from None
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(params.nchannels)
        out.setsampwidth(params.sampwidth)
        out.setframerate(params.framerate)
        out.writeframes(b"".join(frames))
    return buf.getvalue()


class OpenAISpeech(TTSAdapter):
    async def synthesize(
        self, ep: Endpoint, *, model: str, text: str, voice: str | None, language: str | None
    ) -> TTSResult:
        groq = "api.groq.com" in ep.base_url
        voice = voice or (GROQ_DEFAULT_VOICES.get(model, "troy") if groq else "alloy")
        pieces = split_text(text, GROQ_TTS_MAX_CHARS) if groq and len(text) > GROQ_TTS_MAX_CHARS else [text]
        audio: list[bytes] = []
        for piece in pieces:
            body = {"model": model, "input": piece, "voice": voice, "response_format": "wav"}
            try:
                r = await http().post(f"{ep.base_url}/audio/speech", headers=_headers(ep), json=body)
            except httpx.TransportError as e:
                raise ProviderError(f"openai-tts: connection failed ({type(e).__name__})") from None
            raise_for(r, "openai-tts")
            audio.append(r.content)
        return TTSResult(audio=join_wavs(audio), mime="audio/wav", characters=len(text))

    async def verify(self, ep: Endpoint) -> bool | None:
        return await OpenAIChat().verify(ep)
