# Runbooks

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys

One section per alert in `infra/monitoring/alerts.yml`. In every command, `dc` means
`docker compose -f infra/compose/docker-compose.prod.yml`. Note what you did and when in the incident record.

## api-down

The API is not answering Prometheus.

1. `dc ps api` and `dc logs --tail 200 api`. A crash loop on start usually names a setting: outside development
   the API refuses development secrets and missing signing keys.
2. `dc exec api python -m xplovoice_api.ops preflight` shows database, Redis, migrations and key problems.
3. Database down: `dc ps postgres`, `dc logs postgres`, disk space (`df -h`, `docker system df`).
4. After a deploy: roll back with `infra/deploy/deploy.sh production <previous-tag>`.
5. Confirm with `dc run --rm --no-deps api python -m xplovoice_api.ops smoke --api https://$XV_API_HOST`.

## api-errors

Covers ApiErrorRate (5xx) and ApiSlow (read p95).

1. Grafana *XploVoice overview*: which routes, since when, and whether a deploy matches the start.
2. Logs: `dc logs --since 15m api | grep -E '" 5[0-9]{2} |Traceback'`, or Loki `{service="api"} |= "error"`.
3. **503 with `Retry-After`** means the API is saturated (requests in progress or database pool full), not broken.
   Check CPU (`docker stats`), slow queries (`select pid, now()-query_start, query from pg_stat_activity where
   state <> 'idle' order by 2 desc`), and raise `XV_API_WORKERS` if there is CPU to spare (the
   [load test](../benchmarks/phase-9-load.md) shows where one box tops out).
4. **429** for one address is the rate limit working; for many, check for a misbehaving client or an attack, and
   block it at the firewall.
5. Errors after a deploy: roll back.

## voice-worker-down

No voice worker is answering. New calls are refused or wait in the dispatch queue.

1. `dc ps voice-worker`, `dc logs --tail 200 voice-worker`. A worker that cannot reach the API's internal routes
   logs a 401: `XV_WORKER_KEY` differs between api and worker; restart both together.
2. LiveKit reachable: `dc ps livekit`; the key pair in `livekit.<env>.yaml` matches `XV_LIVEKIT_API_KEY` and secret.
3. `dc up -d voice-worker`. Calls that were in progress on a crashed worker are recovered or ended by the API's
   recovery job (Phase 3); check *Calls* for calls stuck in progress.

## slow-replies

The p95 first audible reply is over the 1.5 s target.

1. Grafana: which stage grew (`xv_voice_stage_seconds` by stage). STT, LLM first token and TTS first audio
   point at the vendor; all stages slow points at the server (CPU).
2. Vendor: check its status page; the AI routes in the admin console allow a faster model or a fallback.
3. Server: `docker stats`; voice workers and the API on the same small VPS compete for CPU.
4. Per call: *Calls → call → Voice quality* shows the slow turns and deductions; *Analytics → Voice quality*
   shows which agents are affected.

## no-provider

Covers NoProviderOnCalls and ProviderFailures. Calls ended with "no provider" because every route for LLM, STT or
TTS failed or none is eligible.

1. Admin console *AI*: route health and recent failures by provider.
2. Expired or revoked vendor key (`401` in logs): replace the key. Quota exhausted (`429`): raise it or move the
   route.
3. Healthcare tenants only use providers with a BAA in force; an expired vendor BAA removes the provider from
   routing (ADR-0011). Renew the BAA record or add an eligible fallback.
4. A tenant with its own keys: tell the customer; their key is theirs to fix.

## webhooks

Outgoing webhook deliveries keep failing.

1. The tenant's *Integrations* page lists deliveries: which endpoint, which status.
2. One customer endpoint down: deliveries retry with backoff and then stop; tell the customer. Nothing to do on
   the platform.
3. Every endpoint failing: outbound network or DNS on the server (`dc exec api python -c
   "import urllib.request;urllib.request.urlopen('https://example.com')"`).

## Backups and drills

BackupMissing and RestoreDrillMissing link to [backup and recovery](backup-and-recovery.md). First steps:
`dc logs --tail 100 backup`, then run `dc run --rm --no-deps backup python -m xplovoice_api.ops backup` (or
`verify-backup`) by hand and read the failing check.

## Incident record

For anything that affected customers, or any security event:

- Time line (local time and UTC), what was seen, what was done, by whom.
- Customers and data affected; for data loss, the window (backup time to incident time).
- For a possible breach of personal data or PHI: the incident in the admin console (M23) with its assessment, so
  the notice deadlines are tracked. Do not put PHI in the record.
- Cause, fix, and the follow-up actions with owners. Review within five working days.
