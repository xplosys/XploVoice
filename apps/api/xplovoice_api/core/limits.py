# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Request size and request rate limits (Phase 9 hardening, master prompt section 20 "API rate limits").

Pure ASGI middleware, so a body over the limit is refused with 413 before it is read into memory, whether it
declares a Content-Length or streams in chunks. The per-address rate limit counts every /v1 and /admin request
in Redis; health, metrics, the worker API and signed provider webhooks are left out (they have their own
credentials and limits).

It also admits at most `api_max_in_flight` API requests per process at a time; the rest wait here, holding
neither a thread nor a database connection, and get 503 after `api_queue_timeout_seconds` (see Settings)."""

import asyncio
import json

from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import ratelimit
from .config import get_settings
from .errors import ApiError
from .security import ip_hash

RATE_LIMITED_PREFIXES = ("/v1/", "/admin/")
RATE_EXEMPT_PREFIXES = ("/v1/webhooks/",)


async def _reply(send: Send, status: int, code: str, message: str) -> None:
    body = json.dumps({"detail": {"code": code, "message": message}}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"cache-control", b"no-store"),
                (b"x-content-type-options", b"nosniff"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class LimitsMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._gate: asyncio.Semaphore | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        s = get_settings()
        limit = s.max_request_bytes
        headers = dict(scope.get("headers") or [])
        declared = headers.get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > limit:
            await _reply(send, 413, "payload_too_large", f"Requests are limited to {limit // (1024 * 1024)} MB")
            return

        path: str = scope.get("path", "")
        if path.startswith(RATE_LIMITED_PREFIXES) and not path.startswith(RATE_EXEMPT_PREFIXES):
            client = scope.get("client")
            bucket = f"api:{ip_hash(client[0] if client else None)}"
            try:
                await run_in_threadpool(ratelimit.hit, bucket, s.api_rate_limit_per_minute)
            except ApiError as e:
                detail = e.detail if isinstance(e.detail, dict) else {}
                await _reply(send, e.status_code, detail.get("code", "rate_limited"), detail.get("message", ""))
                return

        received = 0
        started = False
        refused = False

        async def counted() -> Message:
            nonlocal received, refused
            if refused:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # Answer now and tell the app the client went away, so nothing more is read or sent.
                    refused = True
                    if not started:
                        await _reply(send, 413, "payload_too_large", f"Requests are limited to {limit // 1048576} MB")
                    return {"type": "http.disconnect"}
            return message

        async def tracked_send(message: Message) -> None:
            nonlocal started
            if refused:
                return
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        if not path.startswith(RATE_LIMITED_PREFIXES + ("/internal/",)):
            await self.app(scope, counted, tracked_send)
            return
        if self._gate is None:
            self._gate = asyncio.Semaphore(max(1, s.api_max_in_flight))
        try:
            await asyncio.wait_for(self._gate.acquire(), timeout=s.api_queue_timeout_seconds)
        except TimeoutError:
            await _reply(send, 503, "busy", "The service is busy. Please try again shortly.")
            return
        try:
            await self.app(scope, counted, tracked_send)
        finally:
            self._gate.release()
