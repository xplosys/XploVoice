# Audit hash chain: reviewed breaks

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys

Every audit event stores the hash of the previous event in its chain (one chain per organisation, plus the platform
chain) and its own hash. `core.audit.verify_chain` recomputes both; the readiness check (`ops preflight`), the
restore drill and the admin console's "Verify audit chain" use it, and any break blocks a deploy.

The audit log is append-only, so a break is never repaired by editing events. When the owner reviews a break and
accepts it, it is listed in `core.audit.ACCEPTED_BREAKS`, pinned by event id, chain, kind of problem and the event's
stored hash, so the entry matches that one stored event and nothing else. A link break is accepted only while the
event's own content still matches its stored hash. Every other break still fails. Results report accepted breaks
separately (`accepted`).

## Accepted breaks

| Event | Chain | Problem | When | Cause | Accepted |
|---|---|---|---|---|---|
| 13 | platform | link (no previous hash) | 2026-12-26 09:03 UTC, a failed sign-in | Written before migration 0016. RLS hides the platform chain from a request with no user, so the event found no previous event and stored no link to event 4. Content intact. | Owner (Tausif, Xplosys), 2026-12-26 |

## The fix

Migration `0016_audit_chain_head` adds `audit_chain_head(tenant)`, a SECURITY DEFINER lookup owned by the
`xplovoice_definer` role that returns only the newest event hash of the platform chain or of the caller's own
organisation (any chain for a platform admin). `audit.record` links through it, so events written without platform
access (failed sign-ins) link to the true chain head. Test:
`test_failed_sign_ins_link_to_the_platform_chain_they_cannot_read`.

## Adding an entry

Only after the owner has reviewed the break: record the event id, chain, problem and stored `event_hash` (from the
verification output and `select event_hash from audit_log where id = …`), the cause and who accepted it, in the
code and in the table above, in the same change.
