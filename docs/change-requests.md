# Change request log

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys

Raised in the Phase 0 architecture validation report under Governance Handbook §13.1. "Accepted" means Xplosys
approved the build to proceed on the proposal; the formal baseline document still needs updating.

## Conflicts between documents

| ID | Conflict | Resolution in use |
|---|---|---|
| X-1 | LLD v1.3 refers to M01–M18 but no document defines them | Provisional IDs (CR-001) |
| X-2 | M22 depends on M07, but outbound needs consent first | Split M22-core (before M07) and M22-outbound (CR-023) |
| X-3 | HLD v1.0: Hindi + Indian English; master prompt adds Hinglish | Hinglish as its own language profile (CR-016) |
| X-4 | HLD v1.0 puts inbound PSTN in Phase 2; master prompt in Phase 6 | Master prompt order; carrier onboarding starts early |
| X-5 | HLD v1.0 has 7 agent states; master prompt has 5 | 5 states; "configured" and "active" become flags (CR-006) |

## Change requests

| CR | Missing specification | Modules | Priority | Status |
|---|---|---|---|---|
| CR-001 | Core LLD for M01–M18 | M01–M18 | Blocker | Accepted (provisional IDs); M01, M02, M17, M18 slices implemented |
| CR-002 | Common engine + channel adapter contract, incl. browser WebRTC | M09, M10 | High | Implemented: one LiveKit channel for browser and SIP callers (ADR-0006, ADR-0009) |
| CR-003 | 15-state call lifecycle, idempotent order-tolerant events | M04, M08 | High | Implemented (ADR-0009): 15 states, transitions history, carrier events stored once and verified |
| CR-004 | Latency instrumentation and benchmark workload | M10, M18 | High | Partial: per-stage timing on every call, first benchmark with mock providers; Silero VAD and noise suppression done; real-vendor run and streaming STT pending |
| CR-005 | Carrier adapters, capability registry, trunks, DIDs, destination policies | M04 | High | Implemented for customer SIP trunks (LiveKit SIP) and the development carrier; managed numbers awaiting a carrier contract |
| CR-006 | Agent version schema; 5-state lifecycle | M05 | High | Implemented (ADR-0007): MP §9 states; HLD v1.0 "configured" = readiness checks pass, "active" = published and not paused; rollback activates a previously published version; calls record agent version and provider/model versions |
| CR-007 | Tool gateway and RAG authorization | M09, M12 | High | Open |
| CR-008 | Native workflows: follow-ups, holiday calendars, support tickets | M11, M13, M14 | Medium | Open |
| CR-009 | Inbound routing + queues; outbound policy engine, suppression, dial attempts | M06, M07 | High | Implemented (ADR-0009); hold audio not played |
| CR-010 | Worker and queue spec: heartbeats, DLQ, backpressure, regional routing | M10 | High | Partial: Redis-stream dispatch, heartbeats, lease takeover, per-worker call limit; DLQ and regional routing open |
| CR-011 | Consent, retention, recording audit for standard tenants | M22, M24 | Medium | Partial: consent records, do-not-call, opt-out, recording notice and consent; retention, legal holds and recording access checks built for Healthcare Mode in Phase 8 (ADR-0011); recording storage awaiting configuration |
| CR-012 | Platform-wide fallback chains and circuit breakers | M03, M04, M09 | High | Partial: AI gateway fallback and breaker (ADR-0005); engine plays a fixed message and ends cleanly (Phase 3); telephony in Phase 6 |
| CR-013 | Concurrency, capacity and admission control | M10, M15 | High | Partial: per-tenant live-call limit and per-worker call limit; plan limits and billing admission in Phase 7 |
| CR-014 | Per-call trace span model and monitoring catalogue | M18, M16 | Medium | Partial (Phase 9): metrics catalogue, alerts and dashboards (`docs/operations/monitoring.md`), per-call voice quality from turn events; a per-call distributed trace span model is still open |
| CR-015 | Core acceptance test catalogue (VX-xxx) | All | High | Open |
| CR-016 | Hinglish and country/language registry | M02, M03 | Medium | Partial: registry in `m02_tenant/regional.py` lists `hi-Latn-IN` |
| CR-017 | Vertical-slice definition of done, dependency graph, status register | All | High | Partial: [module register](module-register.md) |
| CR-018 | Customer-owned provider credentials | M03 | Medium | Implemented for AI providers: Fernet-encrypted, hint-only display, verify and revoke |
| CR-019 | Ten agent templates | M05 | Low | Implemented: starting configurations written by XploVoice (no document details them), seeded by migration 0004, every field editable; healthcare template carries a non-editable administrative-only guardrail |
| CR-020 | KB malware scanning, document versioning, retrieval audit | M12 | Medium | Partial: scanning before storage (ClamAV or development-only built-in check) and retrieval events per turn (`kb.retrieved`, ids only); document versioning open |
| CR-021 | Integration framework (OAuth, sync logs, retries) | M13 | Medium | Partial: event outbox, signed webhooks, retries, delivery log; OAuth connectors awaiting configuration |
| CR-022 | Subscriptions, PAYG, invoices, FX, cost and charge ledgers | M15 | Medium | Implemented (Phase 7): plans, subscriptions, pay-as-you-go, charge ledger, invoices, FX for cost comparison, tax; payment gateway awaiting configuration |
| CR-023 | Resolve M07/M22 cycle | M07, M22 | High | Implemented: M22-core (consent, do-not-call) built before M07 |
| CR-024 | Public marketing site pages | Web | Low | Implemented (content makes no compliance claims) |
| CR-025 | Password change must end sessions in every tenant, not only the current one | M01 | High | Implemented: `revoke_my_sessions` definer function, test `test_password_change_revokes_sessions_in_every_org` |
| CR-026 | Enterprise single sign-on (OIDC, SAML) and SCIM | M01 | Medium | Open: not in Phase 9; password plus two-factor only. Decide before enterprise customers (readiness checklist) |
| CR-027 | Point-in-time recovery (WAL archiving) for an RPO under 24 h | M18 | Medium | Open: daily encrypted backups and weekly restore drills built in Phase 9 (ADR-0012) |
| CR-028 | Requests waited 30 s under load; reads straight after a write could miss it | Platform | High | Implemented (Phase 9): per-process in-progress limit with 503, pool timeout answered with 503, database commit before the response (`docs/benchmarks/phase-9-load.md`) |
