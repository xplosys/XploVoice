# Module register

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys

M19–M25 are official module IDs from LLD v1.3 §2. M01–M18 are referenced by LLD v1.3 but defined in no supplied
document. They are **provisional** IDs proposed in the Phase 0 report and accepted under CR-001; they will be replaced
if Xplosys supplies the earlier LLD.

Status values: *done* (meets the definition of done for the slice delivered), *partial* (slice delivered, more scope in a
later phase), *planned*, *awaiting configuration* (code path exists but needs a vendor account, key or contract).

| ID | Module | Phase | Status | Delivered in this repository |
|---|---|---|---|---|
| M01 | Identity, authentication, MFA, sessions | 1 | done | `apps/api/xplovoice_api/modules/m01_identity`; email verification sending is awaiting configuration |
| M02 | Tenants, members, invitations, regional settings | 1 | done | `modules/m02_tenant`; invitation email is awaiting configuration (dev returns the link) |
| M03 | AI provider registry and gateway | 2 | done | `modules/m03_ai`: catalog, adapters (OpenAI, Anthropic, Deepgram, ElevenLabs, Sarvam incl. Bulbul V4 Flash TTS, OpenAI-compatible self-hosted, Piper, dev-only mock), tenant routing, failover, circuit breaker, encrypted customer keys, admin catalog console. Managed vendor accounts and price lists are awaiting configuration |
| M04 | Telephony carriers, trunks, numbers | 6 | done (Phase 6 scope) | `modules/m04_telephony`: adapter contract, customer SIP trunks through LiveKit SIP, development-only simulated carrier, encrypted trunk secrets, numbers unique across tenants, destination policy and kill switch, verified and deduplicated carrier webhooks, usage in billing pulses (ADR-0009). Numbers from XploVoice await a carrier contract |
| M05 | Agent builder and versioning | 3, 4 | done (Phase 4 scope) | `modules/m05_agents`: all MP §9 fields, ten templates, immutable versions with content hashes and notes, readiness checks, lifecycle draft/testing/published/paused/archived, publish with a test-call gate, rollback, append-only publication history (ADR-0007). Knowledge base and tool grants are stored and run from Phase 5; transfer and recording run with telephony in Phase 6 |
| M06 | Inbound routing and queues | 6 | done (Phase 6 scope) | `modules/m06_inbound`: number-to-tenant routing, routes with queue and fallback, queue tick; hold audio not played |
| M07 | Outbound campaigns | 6 | done (Phase 6 scope) | `modules/m07_campaigns`: campaigns with four-eyes approval, contact import, policy engine with stored decisions, calling windows in local time, dialer, retries |
| M08 | Call sessions and lifecycle | 3 | done (Phase 3 scope) | `modules/m08_calls`: calls, order-tolerant lifecycle, append-only events and transcripts; 15-state lifecycle with transitions and carrier events from Phase 6 |
| M09 | Conversation engine (STT → LLM → TTS) | 3, 5 | done (Phase 5 scope) | `xplovoice_engine`: turn-taking, barge-in, clause-streamed TTS, guards, per-stage timing; `modules/m09_tools`: tool gateway, approvals, server-side tool loop with retrieval |
| M10 | Voice workers and real-time media | 3 | done (Phase 3 scope) | `xplovoice_worker`: LiveKit channel, Redis-stream dispatch with lease takeover; LiveKit hosting choice open (ADR-0006) |
| M11 | Workflows and follow-ups | 5 | done (Phase 5 scope) | `modules/m11_workflows`: booking calendars, holidays, appointments, leads with scoring, follow-ups |
| M12 | Knowledge base and retrieval | 5 | done (Phase 5 scope) | `modules/m12_knowledge`: scanned uploads, text extraction, chunking, full-text retrieval; embeddings awaiting configuration |
| M13 | Integrations | 5 | partial | `modules/m13_integrations`: event outbox, signed webhooks with retries; CRM and calendar connectors awaiting configuration |
| M14 | Support tickets and notifications | 5 | partial | `modules/m14_support`: tickets, comments, escalation tickets, approved templates; SMS and email delivery awaiting configuration |
| M15 | Usage metering, billing, plans | 2, 7 | done (Phase 7 scope) | `modules/m15_usage`: usage events and provider cost (Phase 2); plans with dated prices, subscriptions, trials, rating into an append-only charge ledger, included use, quotas, spending limits and alerts, invoices with tax, test payment provider (ADR-0010). Payment gateway awaiting configuration |
| M16 | Analytics and reporting | 7 | done (Phase 7 scope) | `modules/m16_analytics`: calls, talk time, handled by the agent, transfers, agents, channels, end reasons and outcomes by day in the organisation's time zone; charges for billing roles |
| M17 | Platform administration and audit | 1, 7 | partial | Hash-chained audit log, tenant suspend/reactivate (`modules/m17_admin`) |
| M18 | Observability and operations | 1, 9 | done (Phase 9 scope) | `modules/m18_ops`: health, readiness, metrics; readiness checks (preflight), audit chain verification, encrypted backups and restore drills, smoke test, operations console, JWKS (ADR-0012) |
| M22-core | Consent and do-not-call (CR-023) | 6 | done | `modules/m22_consent`: consent records, do-not-call list, opt-out on calls; recording storage awaiting configuration |
| M19 | Healthcare activation and policy | 8 | done (Phase 8 scope) | `modules/m19_healthcare`: request, 11-check activation gate, four-eyes activation, versioned policies with second-person approval, suspension; admin console (ADR-0011) |
| M20 | PHI inventory and redaction | 8 | done (Phase 8 scope) | `modules/m20_phi`: per-organisation inventory, redaction of stored text, payload minimization, number masking |
| M21 | Vendor BAAs and PHI eligibility | 8 | done (Phase 8 scope) | `modules/m21_vendors`: append-only vendor BAA records; routing uses only eligible providers, fallback included |
| M22-healthcare | Recording consent in Healthcare Mode | 8 | partial | `m22_consent/recordings.py`: access needs the policy, consent and phi:read, logged; recording storage awaiting configuration |
| M23 | PHI access log and incidents | 8 | done (Phase 8 scope) | `modules/m23_audit`: append-only PHI access log; incidents, four-factor assessment, notice plan |
| M24 | Retention, legal holds, rights requests | 8 | done (Phase 8 scope) | `modules/m24_retention`: retention purge through a guarded definer function, holds, rights requests with second-person decision, export |
| M25 | Control tests and evidence | 8 | done (Phase 8 scope) | `modules/m25_evidence`: control tests, evidence, risk register, compliance report |

## Requirement traceability (Phase 1)

| Requirement source | Requirement | Implementation | Test |
|---|---|---|---|
| LLD v1.3 §4 | Tenant isolation by PostgreSQL RLS, ENABLE + FORCE | `migrations/versions/0001_foundation.py` | `test_isolation.py::test_every_tenant_table_has_forced_rls` |
| LLD v1.3 §4 | Runtime role cannot bypass RLS | `infra/compose/postgres-init.sql` | `test_runtime_role_cannot_bypass_rls` |
| LLD v1.3 §4 | Composite tenant-aware foreign keys | `0001_foundation.py` | `test_sql_level_isolation` |
| HLD v1.3 security | MFA (TOTP) with encrypted secret | `m01_identity/service.py` | `test_mfa_enroll_and_login`, `test_mfa_secret_encrypted_at_rest` |
| HLD v1.3 security | Short-lived access tokens, refresh rotation, reuse detection | `m01_identity/service.py` | `test_refresh_rotation_and_reuse_detection` |
| HLD v1.3 security | Lockout and rate limiting | `core/ratelimit.py`, `m01_identity/service.py` | `test_lockout_after_repeated_failures` |
| HLD v1.0 §3 | Roles: owner, admin, agent designer, operator, viewer | `core/permissions.py` | `test_viewer_cannot_manage_and_denial_is_audited`, `test_role_rank_and_last_owner_guards` |
| HLD v1.0 §2 | India and US regional defaults (currency, time zone, language, date format) | `m02_tenant/regional.py` | `test_register_creates_owner_with_country_defaults`, `test_regional_settings_validation` |
| LLD v1.3 audit | Append-only, tamper-evident audit log with no secrets | `core/audit.py` | `test_audit_log_is_append_only_for_runtime_role`, `test_audit_hash_chain_links`, `test_audit_never_contains_secrets` |
| HLD v1.3 Super Admin | Separate admin surface, platform flag + MFA, audited with reason | `m17_admin/router.py` | `test_platform_admin_requires_flag_and_mfa` |
| Master prompt §IDOR | Cross-tenant identifiers return 404; tenant id in body ignored | `m02_tenant/router.py` | `test_api_cannot_reach_other_tenant_resources`, `test_tenant_id_in_body_is_ignored` |

## Requirement traceability (Phase 2)

| Requirement source | Requirement | Implementation | Test |
|---|---|---|---|
| HLD v1.0 §AI / master prompt Phase 2 | Provider abstraction for LLM, STT and TTS | `m03_ai/adapters/` | `test_ai_adapters.py` (12 contract tests) |
| HLD v1.3 / CR-012 | Ordered fallback and circuit breaker per provider | `m03_ai/gateway.py`, `m03_ai/breaker.py` | `test_failover_to_next_provider_and_breaker_opens` |
| HLD v1.0 §2 / CR-016 | Language-aware routing (en-IN, hi-IN, Hinglish, en-US) | `m03_ai/routing.py` | `test_language_and_capability_filters_explain_skips` |
| CR-018 | Customer-owned provider keys, encrypted, never returned | `m03_ai/router.py`, `core/security.py` | `test_customer_key_is_encrypted_never_returned_and_cost_borne_by_customer` |
| LLD v1.3 §4 | Tenant isolation for keys, routes and usage | `0002_ai_providers.py` (FORCE RLS) | `test_other_tenants_keys_and_usage_are_invisible` |
| Master prompt metering | Usage in provider units, idempotent, append-only | `m15_usage/metering.py` | `test_chat_tts_stt_metered_in_provider_units_with_cost`, `test_usage_is_idempotent_per_key`, `test_runtime_role_cannot_write_catalog_or_rewrite_usage` |
| Addendum (no invented vendors or prices) | Unconfigured vendors shown as awaiting configuration; no seeded commercial prices | `0002_ai_providers.py` | `test_catalog_marks_unconfigured_providers_awaiting_configuration` |
| HLD v1.3 healthcare | PHI routing only to providers with a signed BAA | `0002_ai_providers.py` check, `m03_ai/admin.py` | `test_admin_catalog_management_requires_mfa_admin_and_baa_for_phi` |
| Master prompt environments | Mock provider refused outside development and test | `m03_ai/routing.py` | `test_mock_provider_is_refused_in_production_like_environments` |

## Requirement traceability (Phase 3)

| Requirement source | Requirement | Implementation | Test |
|---|---|---|---|
| MP §6, Phase 0 §E | One engine for every channel; channel adapter is the only channel-aware part | `xplovoice_engine/channel.py`, `xplovoice_worker/livekit_channel.py` | `test_browser_call_end_to_end_through_api_and_gateway` |
| MP §7, Phase 0 §G | Barge-in cuts speech; only heard words enter history | `xplovoice_engine/session.py` | `test_barge_in_cuts_reply_and_keeps_only_spoken_words`, `test_short_backchannel_does_not_interrupt` |
| Phase 0 §G | TTS starts on the first clause | `xplovoice_engine/clauses.py` | `test_clause_splitter_starts_speech_on_first_clause` |
| Phase 3 gate | Worker kill-and-recover | `xplovoice_worker/queue.py`, `m08_calls/internal.py` | `test_worker_killed_mid_call_is_recovered_by_another_worker` (SIGKILL) |
| Phase 3 gate | First latency benchmark | `scripts/voice_benchmark.py` | [benchmark](benchmarks/phase-3-latency.md) |
| MP §9 | Calls pin an immutable agent version | `0003_voice_engine.py`, `m05_agents` | `test_agent_versions_are_immutable_and_calls_pin_them` |
| CR-003 | Order-tolerant, idempotent call events | `m08_calls/lifecycle.py` | `test_late_or_repeated_state_updates_never_move_a_call_backwards`, `test_recording_is_idempotent` |
| CR-012 | No provider: fixed message, clean end | `xplovoice_engine/session.py` | `test_no_provider_plays_fixed_message_and_ends`, `test_call_with_no_provider_ends_cleanly_as_failed` |
| Phase 0 §H voice sessions | Room-scoped, short-lived tokens; opaque rooms | `m08_calls/livekit.py` | `test_voice_session_token_is_scoped_short_lived_and_dispatched` |
| LLD v1.3 §5 | Workers use only /internal/v1 with a worker credential scoped to one call | `m08_calls/internal.py` | `test_internal_api_requires_worker_key_and_matching_call_token` |
| LLD v1.3 §4 | Calls, transcripts, agents isolated per tenant | `0003_voice_engine.py` (FORCE RLS) | `test_calls_are_isolated_between_tenants`, `test_every_tenant_table_has_forced_rls` |
| Phase 0 §E guards | Per-call duration and silence limits | `xplovoice_engine/session.py` | `test_max_duration_guard`, `test_silence_prompts_then_ends` |

## Requirement traceability (Phase 5)

| Requirement source | Requirement | Implementation | Test |
|---|---|---|---|
| Phase 0 O6, addendum G | Retrieval reads only the tenant's granted, active knowledge | `m12_knowledge/service.py`, `0005_knowledge_tools.py` (FORCE RLS) | `test_retrieval_reads_only_the_agents_own_tenant_and_granted_active_knowledge` |
| Addendum G | Retrieved text is data, not instructions | `m12_knowledge/service.py::reference_block` | `test_retrieved_text_is_marked_as_data_not_instructions` |
| CR-020 | Uploads scanned before storage; typed by content | `m12_knowledge/ingest.py` | `test_documents_are_scanned_typed_by_content_chunked_and_searchable`, `test_scanner_is_required_outside_development` |
| Phase 0 O7, addendum G | Tools run only when granted, enabled, valid and once | `m09_tools/gateway.py` | `test_tools_run_only_when_granted_enabled_valid_and_never_twice` |
| Addendum G | Sensitive actions need a person's approval | `m09_tools/gateway.py::decide` | `test_sensitive_actions_wait_for_a_person` |
| Addendum G | Tool failures are contained and timed out | `m09_tools/gateway.py` | `test_tool_failures_are_contained` |
| Addendum H | Native booking, leads, follow-ups, tickets | `m11_workflows`, `m14_support` | `test_booking_by_chat_runs_tools_server_side_and_records_everything`, `test_availability_respects_hours_notice_holidays_and_bookings`, `test_leads_and_follow_ups_from_a_chat`, `test_tickets_from_tools_and_from_escalation` |
| Addendum (no invented vendors) | Messages never reported as sent without a provider | `m14_support/service.py` | `test_only_approved_messages_are_sent_and_never_claimed_delivered` |
| CR-021 | Signed, retried, isolated webhooks; SSRF guard | `m13_integrations/dispatch.py` | `test_webhook_urls_must_be_public_https`, `test_events_are_signed_delivered_retried_and_isolated`, `test_dead_after_max_attempts` |
| MP §6 | Same tools in voice calls through the worker API | `m08_calls/internal.py`, `xplovoice_engine/backend.py` | `test_tools_during_a_voice_call_go_through_the_worker_api` |


## Requirement traceability (Phase 6)

| Requirement source | Requirement | Implementation | Test |
|---|---|---|---|
| Addendum D | Carrier abstraction; LiveKit SIP trunks, calls and transfer | `m04_telephony/adapters/` | `test_livekit_sip_adapter_requests` |
| Addendum E, CR-003 | 15 states; idempotent, order-tolerant, verified events | `m08_calls/lifecycle.py`, `m04_telephony/service.py::ingest`, `m04_telephony/webhooks.py` | `test_carrier_webhooks_are_verified_deduplicated_and_order_tolerant`, `test_livekit_webhook_routes_sip_callers_and_ends_calls` |
| Addendum I inbound, CR-009 | Number-to-tenant routing, queue, fallback, kill switch | `m06_inbound/service.py` | `test_inbound_routes_queues_and_falls_back`, `test_queue_times_out_to_fallback_and_hangup`, `test_inbound_unknown_unpublished_and_paused`, `test_inbound_calls_stay_in_their_organisation` |
| Addendum I outbound, CR-009 | Approval, consent, do-not-call, window, caps, retries | `m07_campaigns/` | `test_campaigns_need_approval_by_another_person`, `test_consent_and_do_not_call_block_before_any_carrier_request`, `test_toll_fraud_caps`, `test_calling_window_in_the_persons_local_time`, `test_window_defers_and_no_window_blocks`, `test_retry_then_exhausted_and_carrier_outcomes` |
| Addendum I, CR-011 | Opt-out on a call; consent records; recording consent | `m22_consent/service.py`, `m08_calls/internal.py` | `test_opt_out_on_a_call_stops_every_campaign`, `test_recording_consent_on_the_call`, `test_engine_phone.py` |
| Addendum D | Transfer with destination checks | `m08_calls/internal.py::transfer` | `test_transfer_success_failure_and_destination_rules`, `test_transfer_success_ends_the_agent_leg`, `test_failed_transfer_comes_back_and_takes_a_message` |
| Addendum D | Billing pulses | `m04_telephony/service.py::finalize` | `test_usage_is_billed_in_carrier_pulses` |
| Addendum D | Keypad tones (DTMF) | `xplovoice_engine/session.py`, `xplovoice_worker/livekit_channel.py` | `test_keypad_digits_become_a_typed_reply_and_zero_asks_for_a_person` |

## Requirement traceability (Phase 7)

| Requirement source | Requirement | Implementation | Test |
|---|---|---|---|
| Master prompt §22, CR-022 | Plans, dated prices, no seeded prices or vendors | `0007_billing.py`, `m15_usage/billing_admin.py` | `test_no_plans_or_prices_are_seeded_and_only_platform_admins_write_the_catalog`, `test_plan_activation_needs_a_fee_and_prices_are_append_only` |
| Master prompt §22 | INR and USD; provider cost kept apart from tenant charges | `billing.py::rate`, `billing_admin.py::overview` | `test_phone_minutes_rated_with_included_minutes_then_invoiced_with_tax`, `test_admin_assigns_credits_voids_and_sees_cost_next_to_charges` |
| Master prompt §22 | Idempotent billing events, auditable ledger | `charge_ledger` (append-only, unique source key) | `test_rating_is_idempotent_keeps_the_price_in_force_and_skips_customer_keys`, `test_billing_permissions_isolation_and_append_only_ledger` |
| Master prompt §22 | Subscriptions, trials, pay-as-you-go, plan changes | `billing.py::subscribe`, `close_due` | `test_trial_waives_the_fee_and_ends_into_a_paid_period`, `test_plan_change_and_cancellation_apply_when_the_period_ends`, `test_default_plan_on_registration` |
| Master prompt §22, CR-013 | Quotas, spending limits, cost alerts, plan limits | `billing.py::admission`, `_alerts` | `test_spending_limit_alerts_once_and_hard_limit_blocks_new_calls`, `test_quota_blocks_inbound_and_defers_campaign_calls`, `test_plan_limits_on_agents_numbers_and_concurrent_calls`, `test_overdue_invoice_blocks_new_calls_until_paid` |
| Master prompt §22 | Invoices with tax | `billing.py::issue_invoice` | `test_phone_minutes_rated_with_included_minutes_then_invoiced_with_tax` |
| Master prompt §22 | Payments (test provider only), verified deduplicated webhooks | `m15_usage/payments.py` | `test_test_payment_settles_through_the_signed_webhook_once`, `test_wrong_amount_in_a_webhook_fails_the_payment`, `test_test_payment_provider_is_refused_in_production` |
| Master prompt Phase 7 | Analytics | `m16_analytics/router.py` | `test_analytics_counts_calls_outcomes_and_charges` |

## Requirement traceability (Phase 8)

| Requirement source | Requirement | Implementation | Test |
|---|---|---|---|
| LLD v1.3 M19 | Off by default; gate; four-eyes activation; versioned policy | `0008_healthcare.py`, `m19_healthcare/gate.py`, `admin.py`, `router.py` | `test_healthcare_mode_is_off_by_default_and_changes_nothing`, `test_activation_gate_and_four_eyes`, `test_gate_names_what_is_missing`, `test_policy_versions_need_a_second_person`, `test_request_needs_us_two_factor_and_synthetic_data` |
| LLD v1.3 M20 | Redaction and minimization | `m20_phi/classify.py`, `m13_integrations/events.py` | `test_redaction_masks_identifiers_and_minimize_keeps_only_ids`, `test_audit_log_phi_log_and_webhooks_hold_no_phi` |
| LLD v1.3 M21 | PHI only to vendors with a BAA | `m21_vendors/service.py`, `m03_ai/routing.py::candidates` | `test_phi_goes_only_to_providers_with_a_baa_in_force_including_fallback`, `test_expired_vendor_baa_is_skipped` |
| LLD v1.3 M22 | Recording consent; administrative guardrail | `m22_consent/recordings.py`, `m05_agents/runtime.py` | `test_recording_needs_consent_a_phi_role_and_the_policy`, `test_every_agent_gets_the_guardrail_and_the_privacy_notice` |
| LLD v1.3 M23 | Minimum necessary, PHI access log, incidents | `m08_calls/router.py::_restrict`, `m23_audit/` | `test_phi_is_withheld_without_phi_read_and_every_access_is_logged`, `test_incident_assessment_schedules_the_right_notices`, `test_notification_plan_for_large_breaches_and_business_associates` |
| LLD v1.3 M24 | Retention, legal holds, rights requests | `purge_call_content`, `m24_retention/router.py` | `test_retention_purges_old_call_content_except_under_legal_hold`, `test_rights_requests_are_decided_by_a_second_person_exported_and_deleted` |
| LLD v1.3 M25 | Control tests, evidence | `m25_evidence/` | `test_control_tests_evidence_and_report`, `test_a_failing_control_test_blocks_activation` |
| LLD v1.3 | Privacy officer role; suspension | `core/permissions.py`, `m15_usage/billing.py::admission` | `test_privacy_officer_role`, `test_suspension_stops_new_calls_but_keeps_every_protection` |

## Requirement traceability (Phase 9)

| Requirement source | Requirement | Implementation | Test |
|---|---|---|---|
| Master prompt §28 Security | Asymmetric token signing with rotation; algorithm-confusion protection | `core/security.py`, `m18_ops/router.py` (JWKS) | `test_access_tokens_are_signed_with_ed25519_and_published_in_jwks`, `test_forged_tokens_are_refused`, `test_signing_key_rotation` |
| Master prompt §28 Security | Authorization on every route; tenant isolation; mass assignment; injection | route sweeps over the OpenAPI schema | `test_every_tenant_route_needs_a_valid_token`, `test_every_admin_route_refuses_tenant_users_and_records_it`, `test_every_worker_route_needs_the_worker_key`, `test_tenant_id_and_admin_flag_in_a_body_are_ignored`, `test_injection_payloads_are_plain_data` |
| Master prompt §28 Security | Size and rate limits; headers; no leaks; safe configuration; secrets from files | `core/limits.py`, `main.py`, `core/config.py::validate` | `test_oversized_requests_are_refused_before_they_are_read`, `test_per_address_rate_limit`, `test_security_headers_and_cors`, `test_errors_do_not_leak_internals`, `test_production_refuses_to_start_with_development_secrets`, `test_secrets_can_come_from_files`, `test_production_turns_off_api_docs` |
| Master prompt §28 Performance | Load testing | `scripts/load_test.py`, in-progress limit, commit before response | [phase-9-load.md](benchmarks/phase-9-load.md) |
| Master prompt §28 Voice quality | Latency against 1.5 s, per-call and per-agent quality; WER, noise, audio checks | `m16_analytics/quality.py`, `xplovoice_engine/quality.py`, `turns.py::EnergyVad` | `test_voice_quality.py` (20 tests) |
| Master prompt §28 Backup and DR | Encrypted backups, restore drill, retention, decrypt for restore | `m18_ops/backup.py`, `ops.py`, `scripts/backup-loop.sh` | `test_encrypted_backup_and_restore_drill`, `test_altered_truncated_or_wrongly_keyed_backups_fail_the_drill`, `test_backup_chunks_cannot_be_reordered_or_dropped`, `test_decrypt_backup_command_gives_a_dump_pg_restore_reads`, `test_backup_retention_keeps_the_newest` |
| Master prompt §28, §30 | Readiness checks, audit chain, smoke test, operations console | `m18_ops/preflight.py`, `core/audit.py::verify_chain`, `m18_ops/smoke.py`, `m18_ops/admin.py` | `test_preflight_in_production_names_every_unsafe_setting`, `test_preflight_passes_configuration_checks_when_production_is_set_up`, `test_audit_chain_verifies_and_detects_tampering`, `test_smoke_test_against_the_app`, `test_operations_console_is_platform_admin_only_and_audited` |
| Master prompt §30 Deployment | Staging and production on one VPS; monitoring; rollback | `infra/compose/docker-compose.prod.yml`, `infra/deploy/deploy.sh`, `infra/monitoring/`, `infra/caddy/` | CI `deploy-config` job; [deployment](operations/deployment.md) |
