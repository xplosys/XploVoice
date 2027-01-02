# Healthcare Mode in staging and production

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys

Healthcare Mode (ADR-0011) is off on the platform (`XV_HEALTHCARE_ENABLED=false`) in both environment templates.
XploVoice makes no HIPAA compliance claim. Turning it on with real patient data is a business and legal decision
for Xplosys and the customer, outside this repository, and needs every item below first.

## Never

- Never turn on Healthcare Mode with real PHI on the low-cost development VPS, on staging, or on any server that
  also holds development or test data.
- Never copy production backups to staging or a laptop. Restore drills run on the production server itself.
- Never put PHI in tickets, chat, logs you export, or screenshots.

## Before real PHI (all required)

1. Signed BAAs: Xplosys with each customer, and Xplosys with every vendor that receives PHI (hosting, AI
   providers, telephony, email, backup storage). Record vendor BAAs in the admin console; routing uses only them.
2. A dedicated production server or account for healthcare tenants, with disk encryption, and backups copied to
   storage covered by a BAA.
3. An independent security assessment and penetration test of that environment, with findings closed.
4. Named privacy and security officers; incident response tested with a tabletop exercise.
5. Workforce training records, access reviews, and the risk analysis in the M25 risk register.
6. The [readiness checklist](production-readiness-checklist.md) complete, and a passing restore drill.
7. Retention, logging and audit settings reviewed against the customer agreement.

Only then set `XV_HEALTHCARE_ENABLED=true` for that environment and activate tenants through the activation gate,
which still checks each organisation on its own.

## What the platform does once on

See ADR-0011: PHI only to providers with a BAA in force (fallback included), minimum-necessary views, the PHI access
log, consent before recording, retention and legal holds, rights requests, incidents and notices, control tests and
evidence. Backups contain PHI once it is on: they are encrypted, but treat the backup volume and its off-server copy
as PHI stores.
