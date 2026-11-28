# Monitoring and alerts

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys

Start the monitoring profile with the stack:

```
docker compose -f infra/compose/docker-compose.prod.yml --profile monitoring up -d
ssh -L 3001:127.0.0.1:3001 deploy@<server>    # then open http://localhost:3001
```

| Part | File | What |
|---|---|---|
| Prometheus | `infra/monitoring/prometheus.yml` | scrapes the API, voice workers and LiveKit on the internal network every 15 s |
| Alert rules | `infra/monitoring/alerts.yml` | below |
| Alertmanager | `infra/monitoring/alertmanager.yml` | groups and sends alerts; add the email or chat receiver for your team |
| Grafana | `infra/monitoring/grafana/` | the *XploVoice overview* dashboard, provisioned |
| Loki, Promtail | `infra/monitoring/loki.yml`, `promtail.yml` | container logs, 14 days |

`/metrics` is never public: Caddy and the API both refuse it from outside.

## Metrics

| Metric | Labels | Meaning |
|---|---|---|
| `xv_http_requests_total`, `xv_http_request_seconds` | route, method, status | API traffic and latency |
| `xv_voice_stage_seconds` | stage (stt, llm_first_token, tts_first_audio, first_audible) | per-turn voice latency |
| `xv_voice_events_total` | event (barge_in, no_provider, escalation, transfer, opt_out, ended:<reason>) | voice events |
| `xv_ai_attempts_total` | kind, provider, outcome | AI gateway attempts and fallbacks |
| `xv_webhook_deliveries_total` | outcome | outgoing webhooks |
| `xv_backup_last_success_timestamp_seconds` | kind (backup, restore_drill) | last good backup and drill |

Per-call voice quality (score, p95 against the 1.5 s target, deductions) is in the app: call detail, the analytics
voice quality card, and `GET /v1/analytics/voice-quality`.

## Alerts

| Alert | Fires when | Runbook |
|---|---|---|
| ApiDown | the API is not scraped for 2 min | [api-down](runbooks.md#api-down) |
| ApiErrorRate | over 2% of requests are 5xx for 10 min | [api-errors](runbooks.md#api-errors) |
| ApiSlow | read p95 over 500 ms for 15 min (chat turns excluded) | [api-errors](runbooks.md#api-errors) |
| VoiceWorkerDown | a voice worker is not scraped for 2 min | [voice-worker-down](runbooks.md#voice-worker-down) |
| FirstAudibleReplySlow | p95 first audible reply over 1.5 s for 15 min | [slow-replies](runbooks.md#slow-replies) |
| NoProviderOnCalls | any call found no AI provider in 10 min | [no-provider](runbooks.md#no-provider) |
| ProviderFailures | a provider fails over 10% of attempts | [no-provider](runbooks.md#no-provider) |
| WebhookDeliveriesFailing | failed deliveries over 0.1/s for 30 min | [webhooks](runbooks.md#webhooks) |
| BackupMissing | no successful backup in 26 h | [backup and recovery](backup-and-recovery.md) |
| RestoreDrillMissing | no passing drill in 8 days | [restore drill](backup-and-recovery.md#restore-drill) |

Thresholds are starting points. Tune them on staging with the load test and real vendor latency.

## Readiness from the console

The admin *Operations* page shows the last readiness run, backups and drills, and runs the readiness checks or an
audit chain verification on demand (platform admin, two-factor, with a reason; audited).
