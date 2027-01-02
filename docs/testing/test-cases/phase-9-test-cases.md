# XploVoice test cases: Phase 9 (hardening, performance, backups, deployment)

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys

Synthetic data only. Automated cases name the pytest test that checks them (`apps/api/tests/test_hardening.py`
and `test_voice_quality.py`); manual cases are run in the browser or on a staging server. Backup tests need the
PostgreSQL 16 client (`pg_dump`, `pg_restore`) and the `xplovoice_backup` role from `postgres-init.sql`.

36 test cases.

| ID | Area | Test case | Preconditions | Steps | Expected result | Type / automated test |
|---|---|---|---|---|---|---|
| TC-P9-01 | Tokens | Access tokens are Ed25519 and published | `XV_JWT_KEYS` set | Sign in; decode the token header; fetch `/.well-known/jwks.json` | `alg` EdDSA with a `kid`; the JWKS holds that key's public part only | Auto: test_access_tokens_are_signed_with_ed25519_and_published_in_jwks |
| TC-P9-02 | Tokens | Forged tokens are refused | Keys set | Send `alg: none`, HS256 with the public key, unknown kid, wrong key, expired, other issuer, refresh token, other tenant | 401 each time | Auto: test_forged_tokens_are_refused |
| TC-P9-03 | Tokens | Signing key rotation | Old key in use | Put a new key first; use an old token; remove the old key | Old token works while listed, then refused; new tokens use the new kid | Auto: test_signing_key_rotation |
| TC-P9-04 | Authorization | Every tenant route needs a token | — | Call every `/v1` route in the schema without a token | 401 for all but the public sign-up, sign-in and reference routes | Auto: test_every_tenant_route_needs_a_valid_token |
| TC-P9-05 | Authorization | Every admin route refuses tenant users | Tenant owner | Call every `/admin` route | 403 and an audit event for each | Auto: test_every_admin_route_refuses_tenant_users_and_records_it |
| TC-P9-06 | Authorization | Worker routes need the worker key | — | Call every internal route without and with a wrong key | 401 or 403 | Auto: test_every_worker_route_needs_the_worker_key |
| TC-P9-07 | Isolation | Tenant id and admin flag in a body are ignored | Two tenants | Register with `is_platform_admin` in the body; send another tenant's id | Account is not a platform admin; only the caller's tenant is touched | Auto: test_tenant_id_and_admin_flag_in_a_body_are_ignored |
| TC-P9-08 | Input | Injection payloads are plain data | — | Send SQL, script and template strings as search terms and names | Treated as text: empty results, nothing dropped or run | Auto: test_injection_payloads_are_plain_data |
| TC-P9-09 | Limits | Oversized bodies refused before reading | 10 MiB limit | Send 11 MiB with `Content-Length`; send it chunked | 413 both ways | Auto: test_oversized_requests_are_refused_before_they_are_read |
| TC-P9-10 | Limits | Per-address rate limit | Low limit | Send more requests than the limit | 429 after the limit; health checks never limited | Auto: test_per_address_rate_limit |
| TC-P9-11 | Headers | Security headers and CORS | — | Request from an allowed and a foreign origin | Headers present; foreign origin gets no CORS grant | Auto: test_security_headers_and_cors |
| TC-P9-12 | Errors | Errors do not leak internals | — | Trigger 404, 422 and a server error | No stack trace, SQL or path in the reply | Auto: test_errors_do_not_leak_internals |
| TC-P9-13 | Config | Production refuses development secrets | `XV_ENVIRONMENT=production` | Start with defaults; without keys | Start refused, each setting named | Auto: test_production_refuses_to_start_with_development_secrets |
| TC-P9-14 | Config | Secrets from files | `XV_SECRETS_DIR` with files | Load settings | Values come from the files | Auto: test_secrets_can_come_from_files |
| TC-P9-15 | Config | API docs off in production | Production settings | Open `/docs`, `/openapi.json` | 404 | Auto: test_production_turns_off_api_docs |
| TC-P9-16 | Preflight | Unsafe production settings are named | Production with defaults | Run the readiness checks | Each unsafe setting fails and blocks | Auto: test_preflight_in_production_names_every_unsafe_setting |
| TC-P9-17 | Preflight | Checks pass when production is set up | Keys, secrets, CORS, HTTPS, backups set | Run the checks | All pass except the backup age in a fresh database | Auto: test_preflight_passes_configuration_checks_when_production_is_set_up |
| TC-P9-18 | Preflight | Command line | Development | `ops preflight`; `ops gen-jwt-key` | Warnings only, exit 0; a PEM key printed | Auto: test_preflight_command_line |
| TC-P9-19 | Audit | Chain verifies and detects tampering | Events written | Verify; alter one event as superuser; verify | First ok; then the altered event is named | Auto: test_audit_chain_verifies_and_detects_tampering, test_audit_chain_check_matches_how_events_are_written |
| TC-P9-20 | Backup | Encrypted backup and restore drill | Backup role and key | Back up; run the drill | File encrypted and mode 600; six checks pass; scratch database dropped; runs shown in the console and metrics | Auto: test_encrypted_backup_and_restore_drill |
| TC-P9-21 | Backup | Damaged or wrongly keyed backups fail | A backup | Flip a byte; truncate; use another key | Drill fails each time and is recorded | Auto: test_altered_truncated_or_wrongly_keyed_backups_fail_the_drill |
| TC-P9-22 | Backup | Chunks cannot be reordered or dropped | — | Swap two chunks; drop the last | Decryption refused | Auto: test_backup_chunks_cannot_be_reordered_or_dropped |
| TC-P9-23 | Backup | Decrypt for a restore | A backup | `ops decrypt-backup FILE OUT`; again to the same OUT; with another key | A `pg_restore` dump, mode 600; never overwrites; wrong key leaves no file | Auto: test_decrypt_backup_command_gives_a_dump_pg_restore_reads |
| TC-P9-24 | Backup | Retention keeps the newest | Old and new backups | Prune | Old ones removed, never fewer than the minimum | Auto: test_backup_retention_keeps_the_newest, test_backup_needs_its_settings |
| TC-P9-25 | Console | Operations console is platform admin only | Admin with two-factor; tenant owner | Open overview; run checks without a reason | Tenant 403; reason required; runs audited | Auto: test_operations_console_is_platform_admin_only_and_audited, test_ops_tables_are_invisible_without_the_platform_flag |
| TC-P9-26 | Deploy | Smoke test | Running API | `ops smoke --api ... --dev` | Every check passes | Auto: test_smoke_test_against_the_app |
| TC-P9-27 | Voice quality | Score and its reasons | Synthetic turns | Score fast, slow and interrupted calls | Fast is good; every deduction explained | Auto: test_score_rewards_fast_replies_and_explains_every_deduction, test_percentile_is_nearest_rank |
| TC-P9-28 | Voice quality | A real call and the per-agent report | Mock providers | Run a voice call; open its quality; open the report | Per-call score; agent p50/p95 against the target | Auto: test_quality_of_a_real_call_and_per_agent_report, test_latency_target_is_configurable |
| TC-P9-29 | Voice quality | No provider scores poor and is counted | No AI routes | Run a call | Grade poor; `no_provider` counted in metrics | Auto: test_a_call_no_provider_could_answer_scores_poor |
| TC-P9-30 | Voice harness | Word error rate per launch language | — | Compare reference and recognized text in en, hi, hi-Latn | Expected WER; Hindi vowel signs kept, danda dropped | Auto: test_word_error_rate_in_each_launch_language, test_normalization_keeps_hindi_vowel_signs_and_drops_the_danda |
| TC-P9-31 | Voice harness | Audio report | Silent, clipped, offset audio | Run the report | Each problem flagged | Auto: test_audio_report_flags_silent_clipped_and_offset_speech |
| TC-P9-32 | Voice harness | Speech in noise | Noise at several levels | Feed noise only; speech in noise; loud steady noise at 10 dB SNR | No turn from noise; speech detected once with its timing | Auto: test_background_noise_does_not_start_a_turn, test_speech_in_noise_is_detected_with_its_timing, test_loud_steady_noise_is_learned_and_speech_at_10_db_snr_is_one_turn |
| TC-P9-33 | Voice harness | Each launch language through the engine | Mock providers | Run a call per language | Greeting and reply in that language | Auto: test_each_launch_language_runs_through_the_engine |
| TC-P9-34 | Performance | Load test | API with 4 workers | `scripts/load_test.py --levels 10,50,100,200` | No server errors; numbers recorded in the benchmark | Manual: docs/benchmarks/phase-9-load.md |
| TC-P9-35 | Web | Operations page, voice quality on call detail and analytics | Admin with two-factor; voice calls | Open each page; run the readiness checks with a reason | Results, backups and drills shown; quality cards with the target | Manual: browser walkthrough |
| TC-P9-36 | Deploy | Deploy and rollback on staging | Staging VPS | `deploy.sh staging <tag>`; deploy a tag that fails the smoke test | First deploys; second rolls back to the first | Manual: staging (before launch) |
