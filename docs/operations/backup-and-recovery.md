# Backup and recovery

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys

Design: ADR-0012. Code: `apps/api/xplovoice_api/modules/m18_ops/backup.py`. Commands run inside the `backup`
service (`docker compose -f infra/compose/docker-compose.prod.yml run --rm --no-deps backup <command>`).

## Targets

| | Target now | How |
|---|---|---|
| RPO (data that can be lost) | 24 hours | daily backup; WAL archiving for a shorter RPO is CR-027 |
| RTO (time to service) | 2 hours on a fresh VPS | restore drill timing plus a deploy; measure it on staging |
| Retention | 14 days, never fewer than 7 backups | `XV_BACKUP_KEEP_DAYS`, `XV_BACKUP_KEEP_MIN` |
| Proof | a passing restore drill every week | `ops_backup_runs`, alert `RestoreDrillMissing` |

These are starting targets for synthetic-data environments, not commitments to customers.

## What a backup is

- `pg_dump -Fc` of the `xplovoice` database by the read-only `xplovoice_backup` role, inside an exported snapshot.
  Row counts per table are taken in the same snapshot.
- Encrypted while it is written: AES-256-GCM in 1 MiB chunks with `XV_BACKUP_KEY`. The chunk index and a final flag
  are authenticated, so a reordered, cut or altered file does not decrypt. The plain dump never touches the disk.
- `<file>.dump.xvbk` plus `<file>.dump.xvbk.json` (the manifest: time, size, SHA-256 of the dump, migration
  revision, row counts, environment, release). The manifest holds counts, never data.
- Files are mode 600 in the `backups` volume. Every run is a row in `ops_backup_runs`, shown on the admin
  *Operations* page, and the time of the last success is the `xv_backup_last_success_timestamp_seconds` gauge.

Redis is not backed up: it holds rate-limit counters and dispatch state that rebuild themselves. Call recordings,
once their object storage is configured (CR-011), need that store's own versioning and copies.

## Schedule

The `backup` service runs `scripts/backup-loop.sh`: a backup every day at `XV_BACKUP_HOUR_UTC`, then pruning, and on
Sundays a restore drill of that backup. `deploy.sh` also takes a backup before every migration.

## Off-server copies

A backup on the same VPS does not survive losing the VPS. Copy the `backups` volume off the server every day, for
example with `rclone sync` or `restic` to an object store in another region, run from the host's cron. The files are
already encrypted; the key must **not** be stored next to them. Keep `XV_BACKUP_KEY` and `XV_ENCRYPTION_KEYS` in a
password manager that two named people can open.

## Restore drill

```
python -m xplovoice_api.ops verify-backup            # the newest backup
python -m xplovoice_api.ops verify-backup /backups/<file>.dump.xvbk
```

The drill decrypts the file, restores it into a scratch database `xv_restore_drill_<random>` with the
`XV_RESTORE_ADMIN_URL` account, and checks:

| Check | Passes when |
|---|---|
| integrity | the file decrypts and its SHA-256 matches the manifest |
| restore | `pg_restore` finishes without errors |
| revision | the restored migration revision is the manifest's |
| rows | row counts per table equal the manifest's |
| audit_chain | the audit hash chain verifies with no breaks |
| rls | FORCE RLS is on for every tenant table |

The scratch database is then dropped. The result is recorded in `ops_backup_runs`. A failed drill is an incident:
backups cannot be trusted until a drill passes again.

Run a drill by hand after changing the backup key, after a PostgreSQL upgrade and before every production launch.

## Restoring production

Use this when the database is lost or damaged, or to roll back a migration that broke data
([deployment rollback](deployment.md#rollback)). Writes after the backup time are lost: record the window.

1. Pick the backup and run the restore drill on it first. Do not restore a file whose drill fails.
2. Stop writers: `docker compose -f infra/compose/docker-compose.prod.yml stop caddy voice-worker api web backup`.
3. Decrypt it inside the backup container (the plain dump is mode 600):
   `python -m xplovoice_api.ops decrypt-backup /backups/<file>.dump.xvbk /backups/restore.dump`
4. As the postgres superuser, rename the damaged database (`alter database xplovoice rename to xplovoice_damaged`;
   keep it until the incident is closed), create an empty `xplovoice` owned by `xplovoice_owner`, then
   `pg_restore --no-owner --role=xplovoice_owner -d xplovoice /backups/restore.dump`. The dump carries the grants to
   the runtime and backup roles, row-level security policies and the definer functions; the roles themselves are
   cluster-wide and are not in it, so on a new server create them first (`postgres-init.sql`).
5. Delete `/backups/restore.dump`.
6. Start the stack with the release that matches the backup's migration revision (`deploy.sh`), which also runs
   the readiness checks (audit chain, RLS, migrations) and the smoke test.
7. Record the incident, the backup used and the lost window ([runbooks](runbooks.md#incident-record)).

## Losing the VPS

1. Build a new VPS as in [deployment](deployment.md#first-time-setup), with the same secrets from the password manager.
2. Copy the newest off-server backup into the `backups` volume.
3. Start postgres, then follow *Restoring production* from step 3, and deploy the tag recorded in the manifest.
4. Point DNS at the new server. LiveKit and SIP trunks follow the DNS names.

## Key rotation

- **Backup key.** Generate a new key, put it in `XV_BACKUP_KEY`, keep the old key in the password manager until the
  last backup made with it has been pruned (14 days), and run a drill.
- **Encryption keys** (customer AI keys and secrets in the database): add the new Fernet key at the front of
  `XV_ENCRYPTION_KEYS`; older keys still decrypt. Backups taken before need the keys that were current then.
