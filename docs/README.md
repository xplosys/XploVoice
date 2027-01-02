# XploVoice engineering documentation

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys

| Document | Purpose |
|---|---|
| [Module register](module-register.md) | Module IDs, phase, status and traceability to the HLD/LLD |
| [Change requests](change-requests.md) | Gaps and conflicts in the design baseline, and their status |
| [ADRs](adr/) | Architecture decisions taken while building |
| [Phase 1 acceptance](acceptance/phase-1.md) | Definition-of-done evidence for the foundation slice |
| [Acceptance reports](acceptance/) | Definition-of-done evidence per phase |
| [Test cases](testing/test-cases/) | Manual and automated test cases per phase |
| [Benchmarks](benchmarks/) | Voice latency (Phase 3) and API load (Phase 9) |
| [Local development](local-development.md) | Running the stack and the tests |
| [Deployment](operations/deployment.md) | Staging and production on one VPS, deploy and rollback |
| [Backup and recovery](operations/backup-and-recovery.md) | Encrypted backups, restore drills, restoring production |
| [Security operations](operations/security.md) | Controls, tests and operator duties |
| [Monitoring](operations/monitoring.md) and [runbooks](operations/runbooks.md) | Metrics, alerts and what to do for each |
| [Healthcare Mode in production](operations/healthcare.md) | What must be true before any real PHI |
| [Production readiness checklist](operations/production-readiness-checklist.md) | What is still needed before a launch |

Design baseline (held outside the repository): HLD v1.0, HLD v1.3, LLD v1.3, Xplosys Client SaaS Development Governance
Handbook v1.0. Phase 0 architecture validation report: https://claude.ai/artifact/XCjRbp3fSrWNJmoHro4hjX

No document in this repository claims HIPAA compliance or production readiness. Those require the evidence listed in
LLD v1.3 and the Governance Handbook.
