# Phase 9 acceptance report: hardening, performance, backups and deployment

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys

Scope: master prompt §28 (security, performance, voice quality, backup and disaster recovery testing) and §30
(deployment to one VPS for staging and production), with M18 (observability and operations) built out. Design:
ADR-0012. Single sign-on (OIDC, SAML) is not in this phase and is logged as CR-026.

Data used is synthetic only. Vendor latency in the browser walkthrough is simulated over the mock AI provider. This
report does not claim production readiness or HIPAA compliance: the
[production readiness checklist](../operations/production-readiness-checklist.md) lists what is still needed.

## Requirements

| Area | Requirement | Evidence |
|---|---|---|
| Security | Ed25519 access tokens, JWKS, rotation, forgery refused | `test_access_tokens_are_signed_with_ed25519_and_published_in_jwks`, `test_forged_tokens_are_refused`, `test_signing_key_rotation` |
| Security | Authorization on every route (schema sweeps), body tenant id and admin flag ignored, injection is data | `test_every_tenant_route_needs_a_valid_token`, `test_every_admin_route_refuses_tenant_users_and_records_it`, `test_every_worker_route_needs_the_worker_key`, `test_tenant_id_and_admin_flag_in_a_body_are_ignored`, `test_injection_payloads_are_plain_data` |
| Security | Size and rate limits, headers, no leaks | `test_oversized_requests_are_refused_before_they_are_read`, `test_per_address_rate_limit`, `test_security_headers_and_cors`, `test_errors_do_not_leak_internals` |
| Security | Safe configuration, secrets from files, docs off | `test_production_refuses_to_start_with_development_secrets`, `test_secrets_can_come_from_files`, `test_production_turns_off_api_docs` |
| Operations | Readiness checks block unsafe deploys | `test_preflight_in_production_names_every_unsafe_setting`, `test_preflight_passes_configuration_checks_when_production_is_set_up`, `test_preflight_command_line` |
| Operations | Audit chain verification | `test_audit_chain_verifies_and_detects_tampering`, `test_audit_chain_check_matches_how_events_are_written` |
| Backup and DR | Encrypted backup, restore drill with six checks, damage detected, retention, decrypt for restore | `test_encrypted_backup_and_restore_drill`, `test_altered_truncated_or_wrongly_keyed_backups_fail_the_drill`, `test_backup_chunks_cannot_be_reordered_or_dropped`, `test_decrypt_backup_command_gives_a_dump_pg_restore_reads`, `test_backup_retention_keeps_the_newest`, `test_backup_needs_its_settings` |
| Operations | Console platform admin only and audited; smoke test | `test_operations_console_is_platform_admin_only_and_audited`, `test_ops_tables_are_invisible_without_the_platform_flag`, `test_smoke_test_against_the_app` |
| Voice quality | Per-call score against 1.5 s, per-agent report, no-provider counted for alerts | `test_score_rewards_fast_replies_and_explains_every_deduction`, `test_quality_of_a_real_call_and_per_agent_report`, `test_a_call_no_provider_could_answer_scores_poor`, `test_latency_target_is_configurable` |
| Voice quality | WER in the launch languages, audio checks, turn detection in noise | `test_word_error_rate_in_each_launch_language`, `test_audio_report_flags_silent_clipped_and_offset_speech`, `test_loud_steady_noise_is_learned_and_speech_at_10_db_snr_is_one_turn`, `test_each_launch_language_runs_through_the_engine` |
| Performance | Load test at 10–200 users, no server errors | [phase-9-load.md](../benchmarks/phase-9-load.md) |
| Deployment | Production stack, deploy with preflight, backup, smoke and rollback; release images; monitoring | `infra/`, CI `deploy-config` job, `release.yml`, [deployment](../operations/deployment.md), [monitoring](../operations/monitoring.md) |

## Findings fixed in this phase

- **Requests hung for 30 s under load** (thread pool larger than the database pool). Fixed with a per-process limit
  on requests in progress and a 503 for a full pool (CR-028).
- **A read straight after a write could miss it** (the commit ran after the response was sent). The session now
  commits before the response (CR-028).
- **Loud steady background noise stopped turn detection** (the noise floor never adapted above the minimum). The
  energy VAD now learns the floor by minimum statistics.
- **The no-provider alert could never fire** (the event was not counted in metrics). Now counted, with a test.

## Definition of done (master prompt §29)

| Criterion | Evidence |
|---|---|
| Migrations | `0009_operations` upgrades, downgrades to base and upgrades again (CI) |
| Automated tests | API tests pass, 49 of them new; ruff, web typecheck, lint and build are clean |
| Authorization | Operations console is platform admin with two-factor only; running checks needs a reason |
| Tenant isolation | New tables are platform tables under FORCE RLS; the backup role is read-only |
| Audit | Readiness runs, chain verifications and denied admin calls audited; the chain is verified by preflight and every drill |
| Reliability | Backups are proven by weekly restore drills with alerts when overdue; deploys roll back on a failed smoke test |
| Documentation | ADR-0012, operations guides and runbooks, readiness checklist, test cases `phase-9-test-cases.md`, module register, CR-014 updated, CR-026 to CR-028 |

## Browser walkthrough

Checked in Chromium with a synthetic dental clinic and a platform admin with two-factor. Screenshots are in the
project files under `demo/phase-9/`.

| Screenshot | What it shows |
|---|---|
| `01-analytics-voice-quality.png` | Analytics voice quality: p95 against the 1.5 s target, per-agent bars with the target marked, slowest stage |
| `02-call-quality-slow-agent.png` | A call over target scored *fair* with the reason, a barge-in and per-turn timings |
| `03-call-quality-front-desk.png` | A call within target |
| `04-admin-operations-before-run.png` | The admin Operations page: environment, signing, last backup and drill |
| `05-admin-operations-readiness-run.png` | Readiness checks run with a reason (development defaults show as warnings), backup and drill with six checks |
| `06-admin-operations-audit-chain-verified.png` | Audit chain verification result |
