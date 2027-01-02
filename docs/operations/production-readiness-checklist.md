# Production readiness checklist

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys

XploVoice is **not** production ready, and nothing in this repository claims so. This list is what has to be done,
and evidenced, before a first production launch with real customers. *Automated* items are checked by the readiness
checks (`python -m xplovoice_api.ops preflight`, also run by `deploy.sh` and from the admin *Operations* page);
the rest need a named person and a date.

## Platform (automated, blocking in staging and production)

- [ ] Access tokens signed with Ed25519 keys (`signing_keys`)
- [ ] No development secrets; every required secret set (`secrets`)
- [ ] CORS limited to the web origin over HTTPS (`cors`)
- [ ] Public URLs use HTTPS (`public_urls`)
- [ ] Backups configured: database URL, key, directory, restore account (`backups_configured`)
- [ ] Runtime database role is not superuser and cannot bypass RLS (`runtime_role`)
- [ ] FORCE RLS on every tenant table (`rls_forced`)
- [ ] Append-only tables refuse updates and deletes (`append_only`)
- [ ] Migrations at head (`migrations`)
- [ ] Audit hash chain verifies (`audit_chain`)
- [ ] A backup in the last 26 h and a passing restore drill in the last 8 days (`recent_backup`)
- [ ] Redis reachable (`redis`)
- [ ] Malware scanner reachable (`malware_scanner`, warning only) and the release recorded (`release`, warning only)

## Before launch (people)

**Security**
- [ ] Independent penetration test of staging, findings fixed or accepted in writing
- [ ] Dependency and image scans clean of high and critical findings
- [ ] SSH, firewall and patching as in [security](security.md); two named platform admins with two-factor
- [ ] Secrets generated on the server, backup and encryption keys in a password manager two people can open
- [ ] SSO decision for enterprise customers (CR-026)

**Reliability**
- [ ] Load test on the staging VPS with real vendors, numbers recorded next to the
      [development run](../benchmarks/phase-9-load.md); `XV_API_WORKERS` and VPS size chosen from them
- [ ] Voice benchmark with real STT, LLM and TTS vendors meets the 1.5 s p95 target (CR-004)
- [ ] Off-server backup copy running and one copy restored from it on a different machine
- [ ] Full recovery rehearsed on a fresh VPS, RTO measured
- [ ] Alert receivers set in Alertmanager and every alert fired once on staging
- [ ] Deploy and automatic rollback rehearsed on staging

**Product and legal**
- [ ] Vendor accounts and keys for AI, telephony, email and payments (items "awaiting configuration")
- [ ] Payment gateway live and the test payment provider off (`XV_BILLING_REQUIRE_PLAN=true`)
- [ ] Terms, privacy notice, DPA and sub-processor list published; recording consent wording reviewed per country
- [ ] Telephony rules per country (India: TRAI/DLT; US: TCPA, state recording consent) reviewed by counsel
- [ ] Healthcare Mode stays off until every item in [healthcare](healthcare.md) is done

**Operations**
- [ ] On-call rota and escalation; runbooks read by everyone on it
- [ ] Status page and customer support contact
- [ ] Incident response tabletop exercise held and recorded
