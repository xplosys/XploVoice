# Security operations

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys

What the platform enforces, what the operator must do, and how it is tested. Design: ADR-0002 (RLS), ADR-0003
(sessions), ADR-0004 (audit chain), ADR-0012 (hardening). This is not a penetration test report; an independent
test is on the [readiness checklist](production-readiness-checklist.md).

## Enforced by the platform

| Area | Control | Test (`apps/api/tests/test_hardening.py` unless noted) |
|---|---|---|
| Tokens | Ed25519 signed access tokens (15 min) with `kid`, JWKS published, rotation by key list; refresh tokens rotate and are revoked on reuse | `test_access_tokens_are_signed_with_ed25519_and_published_in_jwks`, `test_signing_key_rotation` |
| Forgery | `alg: none`, HS256 signed with the public key, unknown `kid`, expired, wrong issuer: all refused | `test_forged_tokens_are_refused` |
| Authentication | every tenant route needs a valid token; every admin route refuses tenant users and records the attempt; every worker route needs the worker key | `test_every_tenant_route_needs_a_valid_token`, `test_every_admin_route_refuses_tenant_users_and_records_it`, `test_every_worker_route_needs_the_worker_key` |
| Tenant isolation | FORCE RLS on every tenant table, runtime role without BYPASSRLS; a `tenant_id` or admin flag in a body is ignored | `test_tenant_id_and_admin_flag_in_a_body_are_ignored`, `test_isolation.py`, preflight `rls_forced` |
| Injection | SQL, script and template payloads are stored and returned as plain data | `test_injection_payloads_are_plain_data` |
| Limits | 10 MiB request bodies (also when chunked), per-address rate limit, sign-in rate limit, in-progress limit | `test_oversized_requests_are_refused_before_they_are_read`, `test_per_address_rate_limit` |
| Headers | HSTS (production), CSP, `X-Frame-Options`, `nosniff`, Referrer-Policy, Permissions-Policy, COOP, no-store on API replies; CORS only for configured origins | `test_security_headers_and_cors` |
| Errors | no stack traces, SQL or paths in error replies | `test_errors_do_not_leak_internals` |
| Configuration | refuses to start outside development with development secrets or without signing keys; API docs off in production | `test_production_refuses_to_start_with_development_secrets`, `test_production_turns_off_api_docs` |
| Secrets | read from files (`XV_SECRETS_DIR`), customer keys encrypted with rotating Fernet keys | `test_secrets_can_come_from_files` |
| Audit | append-only hash-chained audit log, verified by preflight, the drill and the console | `test_audit_chain_verifies_and_detects_tampering` |
| Uploads | malware scan before storage (ClamAV) | `test_documents_are_scanned_typed_by_content_chunked_and_searchable`, `test_scanner_is_required_outside_development` |
| Webhooks | signed and verified, replay window, deduplicated | Phase 6 and 7 tests |

## Operator duties

- Keep the VPS patched (unattended upgrades) and reboot for kernel updates in a quiet hour.
- SSH: keys only, no root login, allow-list your addresses. Grafana and Prometheus only over an SSH tunnel.
- Secrets are files under `infra/env/secrets/` (mode 600). Never in shell history, tickets or chat.
- Rotate on staff changes and at least yearly: signing keys (add new at the top of `XV_JWT_KEYS`, remove the old
  after 15 minutes), `XV_WORKER_KEY` (restart api and workers together), database passwords, the LiveKit secret.
- Give platform admin to named people only, each with two-factor. Review the admin audit log monthly.
- Watch dependency and image scan results from CI and update pinned images monthly.
- Run the readiness checks after any manual change on the server (`python -m xplovoice_api.ops preflight`).

## Reporting a vulnerability

Report to the Xplosys security contact in the client agreement. Do not open a public issue. Treat a confirmed
vulnerability affecting customer data as an incident ([runbooks](runbooks.md#incident-record)).
