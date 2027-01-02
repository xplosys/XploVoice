# ADR-0012: Production hardening, backups and deployment

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys · Status: accepted for development

**Context.** Phase 9 (master prompt §28 and §30) prepares XploVoice to run outside a developer's machine: a
security pass, performance and voice-quality measurement, backup and disaster recovery, monitoring and a repeatable
deployment to one Ubuntu VPS for staging and production. Nothing here is a claim of production readiness or of
HIPAA compliance. The [production readiness checklist](../operations/production-readiness-checklist.md) lists what
still has to be done and evidenced before a launch.

**Decision.**

**Tokens and secrets**
- Access tokens are signed with Ed25519 (EdDSA). `XV_JWT_KEYS` holds PEM private keys, newest first; the newest
  signs, every listed key verifies, and each token carries a `kid` (a hash of the public key). Public keys are
  published at `/.well-known/jwks.json`. HS256 with `XV_JWT_SECRET` is allowed in development only.
- Once keys are configured only EdDSA with a known `kid` is accepted, so an HS256 token signed with a public key,
  `alg: none` or an unknown key is refused (algorithm-confusion protection).
- Every setting can come from a file: `XV_SECRETS_DIR` points at a directory of files named after the settings
  (Docker secrets in `/run/secrets`). Secrets are never in the Compose file or in environment variables there.
- Outside development the API refuses to start with a development secret or without a signing key
  (`config.validate`).

**Request limits**
- One ASGI middleware (`core/limits.py`) applies, in order: a body size limit (`XV_MAX_REQUEST_BYTES`, 10 MiB;
  413 from `Content-Length` or while a chunked body is streamed, before the handler reads it), a per-address rate
  limit on `/v1` and `/admin` (`XV_API_RATE_LIMIT_PER_MINUTE`, Redis, webhooks exempt because providers retry), and
  a per-process limit on requests in progress (`XV_API_MAX_IN_FLIGHT`, 503 after `XV_API_QUEUE_TIMEOUT_SECONDS`).
- The in-progress limit keeps the synchronous handlers' thread pool from taking more database connections than the
  pool holds. Without it the load test found requests waiting 30 s (see the [load test](../benchmarks/phase-9-load.md)).
  A pool timeout is answered with 503 and `Retry-After`, never a 500.
- The database session commits before the response is sent (`Depends(get_ctx, scope="function")`), so a client
  that reads straight after a write sees it.

**Operations module (M18)**
- `ops_backup_runs` and `ops_check_runs` record every backup, restore drill and readiness run. Both are platform
  tables (FORCE RLS, visible only with the platform flag).
- **Readiness checks (preflight).** Configuration checks (signing keys, secrets, CORS, public URLs, malware scanner,
  backups, release) and database checks (runtime role without superuser or BYPASSRLS, FORCE RLS on every tenant
  table, append-only tables, migrations at head, the audit hash chain, a recent backup and restore drill, Redis). In
  staging and production a failed blocking check fails the run and the deploy; in development it warns.
- **Audit chain verification.** `verify_chain` recomputes every event hash and link per tenant and reports the first
  20 breaks. It runs in preflight, in every restore drill and on demand from the admin console.
- **Smoke test.** Health, readiness, security headers, private metrics, API docs off, JWKS, sign-in required, CORS,
  the size limit and the web CSP, against the public addresses.
- **Admin console** (`/admin/v1/ops`, web *Operations* page): readiness, backups and drills, audit chain check.
  Platform admin with two-factor only; running a check needs a reason and is audited.

**Backups and recovery**
- `pg_dump -Fc` runs in a snapshot exported by the backup role (`xplovoice_backup`, read-only, `pg_read_all_data`),
  and the row counts are taken in that same snapshot, so the drill can compare them exactly.
- The dump is streamed through AES-256-GCM in 1 MiB chunks (`XV_BACKUP_KEY`). Each chunk's associated data holds
  its index and a final flag, so chunks cannot be reordered, dropped or truncated without the restore failing. A
  manifest next to the file records size, SHA-256, migration revision and row counts. The key is kept off the server.
- **Restore drill** (weekly, and on demand): decrypt, restore into a scratch database, then check integrity,
  migration revision, row counts per table, the audit chain and RLS, then drop the scratch database.
- Backups older than `XV_BACKUP_KEEP_DAYS` are pruned, always keeping the newest `XV_BACKUP_KEEP_MIN`. The last
  successful backup and drill are Prometheus gauges with alerts when overdue.

**Voice quality**
- Each voice call gets a 0–100 score from its own events: share of turns whose first audible reply met the target
  (`XV_VOICE_LATENCY_TARGET_MS`, 1500 ms), p95 against the target, barge-ins, recoveries and calls no provider
  could answer. Every deduction is explained. Per-agent p50/p95 is reported over a period.
- The engine adds word error rate with per-language normalization (English, Hindi, Bengali), an audio report
  (silence, clipping, offset) and noise mixing for tests. The energy VAD now learns its noise floor by minimum
  statistics over 3 s, so loud steady noise no longer blocks turn detection.

**Deployment**
- `infra/compose/docker-compose.prod.yml`: Caddy (TLS), web, API, voice worker, LiveKit, PostgreSQL, Redis, the
  backup service (an image built with `--target backup` that adds the PostgreSQL 16 client) and an optional
  monitoring profile (Prometheus, Alertmanager, Grafana over SSH only, Loki and Promtail).
- `infra/deploy/deploy.sh`: preflight with the new image, backup, migrations, restart, wait for readiness, smoke
  test, and switch back to the previous tag if the smoke test fails. Migrations are expand-then-contract so the
  previous release runs against them.

**Consequences.**
- Rotating a signing key is adding a PEM at the top of `XV_JWT_KEYS` and removing the old one after the access
  token lifetime (15 minutes). Rotating the backup key needs the old key kept for the backups made with it.
- One VPS is one failure domain. Recovery is from the off-server copy of the encrypted backups; the RPO is the
  backup interval (24 h) until WAL archiving is added (CR-027).
- SSO (OIDC, SAML) is not in this phase (CR-026). The per-call trace span model is partial (CR-014).
