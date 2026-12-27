# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Append-only, hash-chained audit trail (HLD v1.3 section 10, LLD v1.3 section 4).

Each event's hash covers its content plus the previous event's hash for the same tenant (or the platform
chain when tenant_id is null). A per-chain advisory lock keeps the chain linear under concurrency.
Never put secrets, passwords, tokens, transcripts or PHI in `metadata`.
"""

import hashlib
import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

FORBIDDEN_KEYS = {"password", "token", "refresh_token", "access_token", "secret", "mfa_secret", "code"}


def _clean(meta: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in meta.items() if k.lower() not in FORBIDDEN_KEYS}


def event_hash(
    *,
    tenant_id: object,
    actor_user_id: object,
    actor_kind: str,
    action: str,
    resource_type: str | None,
    resource_id: str | None,
    result: str,
    reason: str | None,
    meta: dict[str, Any],
    prev: str | None,
) -> str:
    body = json.dumps(
        {
            "tenant": str(tenant_id) if tenant_id else None,
            "actor": str(actor_user_id) if actor_user_id else None,
            "kind": actor_kind,
            "action": action,
            "rtype": resource_type,
            "rid": resource_id,
            "result": result,
            "reason": reason,
            "meta": meta,
            "prev": prev,
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(body.encode()).hexdigest()


# Breaks the owner reviewed and accepted. Each is pinned by event id, chain, kind of problem and the event's stored
# hash, so it matches that one stored event and nothing else; every other break still fails verification.
# See docs/operations/audit-chain.md.
ACCEPTED_BREAKS: tuple[dict[str, Any], ...] = (
    {
        # A failed sign-in on 2026-12-26 09:03 UTC, written before migration 0016: RLS hid the platform chain from
        # the anonymous request, so it was stored without a link to the previous platform event (4). Its content is
        # intact; only the link is missing. Accepted by the owner (Tausif, Xplosys) on 2026-12-26.
        "id": 13,
        "chain": "platform",
        "problem": "link",
        "event_hash": "f2e6ec473c88dadad8185ec4b9d31bbd2fde9c23012ddba7acf5aedaf6921b8f",
    },
)


def _accepted(brk: dict[str, Any], stored_hash: str) -> bool:
    return any(
        (brk["id"], brk["chain"], brk["problem"], stored_hash) == (a["id"], a["chain"], a["problem"], a["event_hash"])
        for a in ACCEPTED_BREAKS
    )


def verify_chain(session: Session) -> dict[str, Any]:
    """Recomputes every visible event's hash and its link to the one before it in the same chain (Phase 9: run
    by the readiness check, the admin console and the restore drill). Returns counts and the first breaks found;
    `ok` is false if any event was altered, removed from the middle of a chain or re-linked."""
    heads: dict[str | None, str | None] = {}
    events = 0
    breaks: list[dict[str, Any]] = []
    accepted: list[dict[str, Any]] = []
    rows = session.execute(
        text(
            "select id, tenant_id, actor_user_id, actor_kind, action, resource_type, resource_id, result, reason, "
            "metadata, prev_hash, event_hash from audit_log order by id"
        )
    ).yield_per(2000)
    for r in rows:
        events += 1
        chain = str(r.tenant_id) if r.tenant_id else None
        expected_prev = heads.get(chain)
        recomputed = event_hash(
            tenant_id=r.tenant_id,
            actor_user_id=r.actor_user_id,
            actor_kind=r.actor_kind,
            action=r.action,
            resource_type=r.resource_type,
            resource_id=r.resource_id,
            result=r.result,
            reason=r.reason,
            meta=r.metadata or {},
            prev=r.prev_hash,
        )
        brk = None
        if r.prev_hash != expected_prev:
            brk = {"id": r.id, "chain": chain or "platform", "problem": "link"}
        elif recomputed != r.event_hash:
            brk = {"id": r.id, "chain": chain or "platform", "problem": "content"}
        if brk is not None:
            # A link break is accepted only if the event's own content still matches its stored hash.
            (accepted if _accepted(brk, r.event_hash) and recomputed == r.event_hash else breaks).append(brk)
        heads[chain] = r.event_hash
    return {
        "ok": not breaks,
        "events": events,
        "chains": len(heads),
        "breaks": breaks[:20],
        "accepted": accepted,
    }


def record(
    session: Session,
    *,
    action: str,
    result: str,
    tenant_id: UUID | None,
    actor_user_id: UUID | None = None,
    actor_kind: str = "user",
    resource_type: str | None = None,
    resource_id: str | None = None,
    reason: str | None = None,
    ip_hash: str | None = None,
    correlation_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    meta = _clean(metadata or {})
    chain = str(tenant_id) if tenant_id else "platform"
    session.execute(text("select pg_advisory_xact_lock(hashtext(:c))"), {"c": "audit:" + chain})
    # Through audit_chain_head (migration 0016), not a plain select: RLS hides the platform chain from anyone but a
    # platform admin, and an event linked to a chain head it could not see would break the chain.
    prev = session.execute(text("select audit_chain_head(cast(:t as uuid))"), {"t": tenant_id}).scalar()
    h = event_hash(
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        actor_kind=actor_kind,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        result=result,
        reason=reason,
        meta=meta,
        prev=prev,
    )
    session.execute(
        text(
            "insert into audit_log (tenant_id, actor_user_id, actor_kind, action, resource_type, resource_id, "
            "result, reason, ip_hash, correlation_id, metadata, prev_hash, event_hash) values "
            "(:t, :a, :k, :act, :rt, :rid, :res, :reason, :ip, :cid, cast(:meta as jsonb), :prev, :h)"
        ),
        {
            "t": tenant_id,
            "a": actor_user_id,
            "k": actor_kind,
            "act": action,
            "rt": resource_type,
            "rid": resource_id,
            "res": result,
            "reason": reason,
            "ip": ip_hash,
            "cid": correlation_id,
            "meta": json.dumps(meta, default=str),
            "prev": prev,
            "h": h,
        },
    )
