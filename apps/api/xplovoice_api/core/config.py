# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Runtime configuration. Secrets come from the environment (or a secrets manager that injects env vars)."""

import os
from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_LIVEKIT_SECRET = "dev-only-livekit-secret-change-me-0123456789"  # noqa: S105 - refused in production


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="XV_", env_file=".env", extra="ignore")

    environment: Literal["development", "test", "staging", "production"] = "development"

    # Runtime role: must NOT be superuser or BYPASSRLS (LLD v1.3 section 4).
    database_url: str = "postgresql+psycopg://xplovoice_app:xplovoice_app@localhost:5432/xplovoice"
    # Migration/owner role, used only by Alembic.
    migration_database_url: str = "postgresql+psycopg://xplovoice_owner:xplovoice_owner@localhost:5432/xplovoice"
    redis_url: str = "redis://localhost:6379/0"
    # Phase 9 (load test finding, docs/benchmarks/phase-9-load.md): a request holds its pooled database
    # connection while it waits for a worker thread, and a thread can block waiting for a connection. Under load
    # every thread ended up waiting for a connection held by a request waiting for a thread, and requests hung
    # until the pool timed out. So each process admits at most `api_max_in_flight` requests at a time (the rest
    # wait without a thread or a connection), fewer than its pooled connections, and a request that waits longer
    # than `api_queue_timeout_seconds` gets 503 instead of hanging. Connections per process:
    # db_pool_size + db_max_overflow; keep (API processes x that) + 20 under PostgreSQL max_connections.
    db_pool_size: int = 10
    db_max_overflow: int = 10
    db_pool_timeout_seconds: float = 10.0
    api_max_in_flight: int = 16
    api_queue_timeout_seconds: float = 15.0

    jwt_secret: str = Field(default="dev-only-change-me-dev-only-change-me", min_length=32)
    # Phase 9: access tokens are signed with Ed25519 (EdDSA) when keys are set: one or more PEM private keys,
    # newest first. The first signs; all verify, so a key is rotated by putting a new one in front and removing
    # the old one after the access-token lifetime. Required in staging and production; development falls back to
    # HS256 with `jwt_secret`. Public keys are published at /.well-known/jwks.json.
    jwt_keys: str = ""
    jwt_issuer: str = "https://api.xplovoice.com"
    access_token_minutes: int = 15
    refresh_token_days: int = 30
    mfa_issuer: str = "XploVoice"

    cors_origins: list[str] = ["http://localhost:3000"]
    login_rate_limit_per_minute: int = 10

    # Data encryption keys (Fernet, url-safe base64, 32 bytes). The first encrypts; all decrypt, so keys can be
    # rotated by prepending a new one. Required outside development/test.
    encryption_keys: list[str] = []

    # M03: XploVoice-managed provider accounts, keyed by provider key, e.g. {"openai": "sk-..."}. Injected from
    # the secrets manager. A provider without a key here is "awaiting configuration" for managed use.
    provider_keys: dict[str, str] = {}
    # Endpoints of self-hosted model servers, keyed by provider key, e.g. {"ollama": "http://ollama:11434/v1"}.
    self_hosted_urls: dict[str, str] = {}
    ai_request_timeout_seconds: float = 30.0
    ai_tenant_test_rate_per_minute: int = 20
    breaker_failure_threshold: int = 5
    breaker_open_seconds: int = 30

    # Phase 3 voice. LiveKit (self-hosted in development; ADR-0006). `livekit_url` is what browsers connect to,
    # `livekit_internal_url` what voice workers use. The dev key pair matches infra/compose/livekit.yaml.
    livekit_url: str = "ws://localhost:7880"
    livekit_internal_url: str = "ws://localhost:7880"
    livekit_api_key: str = "devkey"
    livekit_api_secret: str = Field(default=DEV_LIVEKIT_SECRET, min_length=32)
    # Shared secret that voice workers present on /internal/v1, in addition to a per-call token.
    worker_key: str = Field(default="dev-only-worker-key", min_length=16)
    voice_token_minutes: int = 10  # browser LiveKit tokens: enough to join, never the whole call
    max_concurrent_calls_per_tenant: int = 2
    max_call_seconds: int = 900  # hard platform ceiling; agents can set less

    # Phase 5. ClamAV daemon for knowledge-base uploads, e.g. "tcp://clamav:3310". Without it, staging and
    # production refuse uploads; development and test use a built-in check that is not a malware scanner.
    clamav_url: str | None = None
    tool_timeout_seconds: float = 8.0
    # Outbound webhooks (M13): the in-process dispatcher. Off in tests, which drive it directly.
    webhook_dispatcher: bool = True
    webhook_timeout_seconds: float = 10.0

    # Phase 6 telephony. `telephony_enabled` is the platform-wide emergency stop for phone calls (each
    # organisation also has its own). The campaign dialer and inbound queue run inside each API process; tests
    # drive them directly. The simulated carrier exists in development and test only.
    telephony_enabled: bool = True
    campaign_dialer: bool = True
    simulated_carrier_secret: str = Field(default="dev-only-simulated-carrier-secret", min_length=16)
    carrier_webhook_tolerance_seconds: int = 300
    ring_timeout_seconds: int = 30

    # Phase 7 billing. Without a plan an organisation is unbilled; set `billing_require_plan` to refuse calls until
    # one is chosen. The billing job (rating, period close, invoices) runs inside each API process; tests drive it.
    # The test payment provider exists in development and test only and never moves money.
    billing_job: bool = True
    billing_require_plan: bool = False
    billing_block_past_due: bool = True
    billing_invoice_due_days: int = 15
    test_payment_secret: str = Field(default="dev-only-test-payment-secret", min_length=16)

    # Phase 8 Healthcare Mode. Off by default: no organisation can be activated until the platform turns it on,
    # and the activation gate passes. Control-test evidence records `commit_sha`.
    healthcare_enabled: bool = False
    healthcare_control_test_max_age_days: int = 30
    commit_sha: str = "unknown"

    # Phase 9 hardening. Requests larger than this are refused with 413 before the body is read (knowledge
    # uploads are at most 5 MB, about 6.7 MB as base64). The per-address limit covers every /v1 and /admin route.
    max_request_bytes: int = 10 * 1024 * 1024
    api_rate_limit_per_minute: int = 1200
    # Backups (M18, ADR-0012): pg_dump through a read-only role that may bypass row-level security, encrypted
    # with AES-256-GCM under `backup_key` (32 bytes, base64) before it touches the disk. The restore drill restores
    # into a scratch database through `restore_admin_url` (a role that may create databases) and checks it.
    backup_database_url: str | None = None
    backup_dir: str = "./backups"
    backup_key: str | None = None
    backup_keep_days: int = 14
    backup_keep_min: int = 7
    restore_admin_url: str | None = None
    backup_max_age_hours: int = 26
    restore_drill_max_age_days: int = 8
    # Voice quality (M08/M16): the engineering target for the first audible reply, p95 (master prompt section 7).
    voice_latency_target_ms: int = 1500

    @property
    def is_production_like(self) -> bool:
        return self.environment in ("staging", "production")


DEV_SECRET_FIELDS = ("jwt_secret", "worker_key", "simulated_carrier_secret", "test_payment_secret")


def load_settings() -> Settings:
    """Settings from the environment, then from one file per setting in XV_SECRETS_DIR (Docker or Kubernetes
    secrets, or a secrets-manager agent that writes files), so secrets need not be environment variables."""
    secrets_dir = os.environ.get("XV_SECRETS_DIR")
    if secrets_dir and os.path.isdir(secrets_dir):
        return Settings(_secrets_dir=secrets_dir)  # type: ignore[call-arg]
    return Settings()


def validate(settings: Settings) -> Settings:
    """Refuses to start staging or production with a development secret or without real keys."""
    if settings.is_production_like and settings.jwt_secret.startswith("dev-only"):
        raise RuntimeError("XV_JWT_SECRET must be set outside development")
    if settings.is_production_like and (
        settings.worker_key.startswith("dev-only") or settings.livekit_api_secret == DEV_LIVEKIT_SECRET
    ):
        raise RuntimeError("XV_WORKER_KEY and XV_LIVEKIT_API_SECRET must be set outside development")
    if settings.is_production_like and not settings.encryption_keys:
        raise RuntimeError("XV_ENCRYPTION_KEYS must be set outside development")
    if settings.is_production_like and not settings.jwt_keys.strip():
        raise RuntimeError("XV_JWT_KEYS (Ed25519 signing keys) must be set outside development")
    return settings


@lru_cache
def get_settings() -> Settings:
    return validate(load_settings())
