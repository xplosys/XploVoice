# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Operations console API (Phase 9): production readiness checks, backups and restore drills, and the audit
chain. Platform admins only, with two-factor and a written reason for every run; every view is audited on the
platform chain. Nothing here reads tenant content."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import text

from ...core import audit
from ...core.config import get_settings
from ...core.context import Ctx
from ...core.security import signing_keys
from ..m17_admin.router import ReasonIn, platform_admin
from . import preflight

router = APIRouter(prefix="/admin/v1/ops", tags=["M18 Operations console"])


def _log(ctx: Ctx, action: str, reason: str | None = None, **meta: Any) -> None:
    audit.record(
        ctx.session,
        action=action,
        result="success",
        tenant_id=None,
        actor_user_id=ctx.user.id,
        actor_kind="platform_admin",
        resource_type="operations",
        reason=reason,
        ip_hash=ctx.meta.ip_hash,
        correlation_id=ctx.meta.correlation_id,
        metadata=meta,
    )


class CheckRunOut(BaseModel):
    id: UUID | None
    created_at: datetime | None
    passed: bool
    blocking_failures: int
    environment: str
    commit_sha: str
    results: list[dict[str, Any]]
    reason: str | None


class BackupRunOut(BaseModel):
    id: UUID
    kind: str
    status: str
    started_at: datetime
    finished_at: datetime
    file_name: str | None
    size_bytes: int | None
    sha256: str | None
    alembic_revision: str | None
    tables_count: int | None
    rows_count: int | None
    details: dict[str, Any]
    error: str | None
    environment: str


class OverviewOut(BaseModel):
    environment: str
    commit_sha: str
    signing: str
    signing_key_ids: list[str]
    max_request_mb: int
    api_rate_limit_per_minute: int
    telephony_enabled: bool
    healthcare_enabled: bool
    voice_latency_target_ms: int
    backup_max_age_hours: int
    restore_drill_max_age_days: int
    latest_check: CheckRunOut | None
    last_backup: BackupRunOut | None
    last_drill: BackupRunOut | None


def _check_out(r: Any) -> CheckRunOut:
    return CheckRunOut(
        id=r.id,
        created_at=r.created_at,
        passed=r.passed,
        blocking_failures=r.blocking_failures,
        environment=r.environment,
        commit_sha=r.commit_sha,
        results=r.results,
        reason=r.reason,
    )


# Plain literal SQL (no interpolation).
_LAST_RUN_SQL = (
    "select id, kind, status, started_at, finished_at, file_name, size_bytes, sha256, alembic_revision, "
    "tables_count, rows_count, details, error, environment from ops_backup_runs where kind = :k order by "
    "finished_at desc limit 1"
)
_RUNS_SQL = (
    "select id, kind, status, started_at, finished_at, file_name, size_bytes, sha256, alembic_revision, "
    "tables_count, rows_count, details, error, environment from ops_backup_runs order by finished_at desc"
    " limit :n"
)


def _last(ctx: Ctx, kind: str) -> BackupRunOut | None:
    r = ctx.session.execute(
        text(_LAST_RUN_SQL),
        {"k": kind},
    ).first()
    return BackupRunOut.model_validate(r, from_attributes=True) if r else None


@router.get("/overview", response_model=OverviewOut)
def overview(ctx: Ctx = Depends(platform_admin)) -> OverviewOut:
    s = get_settings()
    keys = signing_keys()
    latest = ctx.session.execute(
        text(
            "select id, created_at, passed, blocking_failures, environment, commit_sha, results, reason "
            "from ops_check_runs order by created_at desc limit 1"
        )
    ).first()
    _log(ctx, "admin.ops_viewed")
    return OverviewOut(
        environment=s.environment,
        commit_sha=s.commit_sha,
        signing="EdDSA (Ed25519)" if keys else "HS256 (development only)",
        signing_key_ids=[k.kid for k in keys],
        max_request_mb=s.max_request_bytes // (1024 * 1024),
        api_rate_limit_per_minute=s.api_rate_limit_per_minute,
        telephony_enabled=s.telephony_enabled,
        healthcare_enabled=s.healthcare_enabled,
        voice_latency_target_ms=s.voice_latency_target_ms,
        backup_max_age_hours=s.backup_max_age_hours,
        restore_drill_max_age_days=s.restore_drill_max_age_days,
        latest_check=_check_out(latest) if latest else None,
        last_backup=_last(ctx, "backup"),
        last_drill=_last(ctx, "restore_drill"),
    )


@router.post("/readiness/run", response_model=CheckRunOut)
def run_readiness(data: ReasonIn, ctx: Ctx = Depends(platform_admin)) -> CheckRunOut:
    """Runs every readiness check against the live system and keeps the result (append-only)."""
    result = preflight.run(ctx.session)
    row = ctx.session.execute(
        text(
            "insert into ops_check_runs (passed, blocking_failures, results, environment, commit_sha, "
            "run_by_user_id, reason) values (:p, :b, cast(:r as jsonb), :e, :c, :u, :reason) "
            "returning id, created_at, passed, blocking_failures, environment, commit_sha, results, reason"
        ),
        {
            "p": result["passed"],
            "b": result["blocking_failures"],
            "r": json.dumps(result["results"]),
            "e": result["environment"],
            "c": result["commit_sha"],
            "u": ctx.user.id,
            "reason": data.reason,
        },
    ).one()
    _log(ctx, "admin.readiness_run", data.reason, passed=result["passed"], failures=result["blocking_failures"])
    return _check_out(row)


@router.get("/readiness", response_model=list[CheckRunOut])
def list_readiness(ctx: Ctx = Depends(platform_admin), limit: int = Query(20, ge=1, le=100)) -> list[CheckRunOut]:
    rows = ctx.session.execute(
        text(
            "select id, created_at, passed, blocking_failures, environment, commit_sha, results, reason "
            "from ops_check_runs order by created_at desc limit :n"
        ),
        {"n": limit},
    ).all()
    return [_check_out(r) for r in rows]


@router.get("/backups", response_model=list[BackupRunOut])
def list_backups(ctx: Ctx = Depends(platform_admin), limit: int = Query(30, ge=1, le=200)) -> list[BackupRunOut]:
    rows = ctx.session.execute(
        text(_RUNS_SQL),
        {"n": limit},
    ).all()
    _log(ctx, "admin.backups_listed")
    return [BackupRunOut.model_validate(r, from_attributes=True) for r in rows]


class ChainOut(BaseModel):
    ok: bool
    events: int
    chains: int
    breaks: list[dict[str, Any]]
    accepted: list[dict[str, Any]] = []  # reviewed breaks (core.audit.ACCEPTED_BREAKS)


@router.post("/audit-chain/verify", response_model=ChainOut)
def verify_audit_chain(data: ReasonIn, ctx: Ctx = Depends(platform_admin)) -> ChainOut:
    """Recomputes every audit event's hash and link, across every organisation and the platform chain."""
    result = audit.verify_chain(ctx.session)
    _log(ctx, "admin.audit_chain_verified", data.reason, ok=result["ok"], events=result["events"])
    return ChainOut(**result)
