# Deployment (staging and production on one VPS)

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys

This guide sets up and deploys XploVoice on one Ubuntu VPS with Docker Compose (master prompt §30, ADR-0012). It is
a deployment procedure, not a statement that the platform is ready for production: work through the
[production readiness checklist](production-readiness-checklist.md) first. The low-cost development VPS is for
synthetic data only; never turn on Healthcare Mode with real patient data on it ([healthcare.md](healthcare.md)).

## What runs

| Service | Image | Reachable from outside |
|---|---|---|
| caddy | `caddy` | 80, 443 (TLS for the web, API and LiveKit names) |
| web | `xplovoice-web:<tag>` | through Caddy |
| api | `xplovoice-api:<tag>` | through Caddy; `/metrics`, `/internal`, docs blocked |
| voice-worker | `xplovoice-api:<tag>` | no |
| livekit | `livekit/livekit-server` | 7881/tcp, 50000–50200/udp (media), signalling through Caddy |
| sip (optional) | `livekit/sip` | 5060/udp+tcp (carrier signalling), 20000–20100/udp (call audio) |
| postgres, redis | pinned images | no |
| clamav | `clamav/clamav` | no (scans knowledge-base uploads; about 1.5 GB of memory) |
| migrate | `xplovoice-api:<tag>` | no (runs `alembic upgrade head` and exits) |
| backup | `xplovoice-api-backup:<tag>` | no (daily backup, Sunday restore drill) |
| prometheus, alertmanager, grafana, loki, promtail | `--profile monitoring` | Grafana on 127.0.0.1:3001 only (SSH tunnel) |

Images are built, scanned and pushed to GHCR by `.github/workflows/release.yml` (on a `v*` tag or by hand) and
pulled by tag. The backup image is the API image built with `docker build --target backup` (adds the PostgreSQL 16
client). Set the repository variable `XV_LIVEKIT_PUBLIC_URL` (for example `wss://voice.example.com`) before a
release: the web image's Content-Security-Policy is fixed at build time, and without it browsers may only reach
`ws://localhost:7880`, so test calls fail.

**Other sites on the same server.** Caddy imports `infra/caddy/sites/*.caddy`, and `deploy.sh` adds
`infra/compose/docker-compose.local.yml` when present. Both are server-only and not in git, so deploys never
overwrite them: put other stacks' sites there, never in `infra/caddy/Caddyfile` (see
[infra/caddy/sites/README.md](../../infra/caddy/sites/README.md)). XploVoice's own upstreams use stack-unique names
(LiveKit is `xplovoice-livekit`), because Caddy may share a network with another stack's `livekit`.

**Phone calls (optional).** To take and place calls through your own carrier's SIP trunk, copy
`infra/env/sip.production.yaml.example` to `sip.production.yaml` (LiveKit's key pair), add the same `redis` block to
`livekit.production.yaml` (see its example), and open 5060/udp+tcp and 20000–20100/udp. `deploy.sh` starts the `sip`
service whenever that file exists. Before the first deploy with it, check nothing else on the server listens on
those ports (`ss -lunpt`). Then add the trunk under Phone numbers and point the carrier at the server's address.

**Without registry access.** With `XV_BUILD_ON_SERVER=true` in the env file, `deploy.sh` builds the three images
from the code checked out on the server instead of pulling them (about 10 minutes, and at least 4 GB of memory).
The tag is then just a label, such as the short commit. The web image takes `XV_LIVEKIT_URL` from the env file.

## First-time setup

1. **Server.** Ubuntu 24.04, Docker Engine with the Compose plugin, a non-root deploy user in the `docker` group,
   SSH keys only, unattended security upgrades on. Firewall (ufw): allow 22 (from your addresses), 80, 443,
   7881/tcp and 50000–50200/udp; deny everything else.
2. **DNS.** Point the web, API and LiveKit names at the server.
3. **Settings.** `cp infra/env/production.env.example infra/env/production.env` and fill in the names. For
   staging use `staging.env.example`. These files hold no secrets.
4. **LiveKit.** `cp infra/env/livekit.production.yaml.example infra/env/livekit.production.yaml`; put the API key
   and secret in it (the same pair as `XV_LIVEKIT_API_KEY` and the `XV_LIVEKIT_API_SECRET` secret).
5. **Secrets.** Create `infra/env/secrets/` (mode 700, owned by root) with one file per secret, mode 600, owned by the container user that reads it (below). The list
   is at the top of `production.env.example`. Generate them on the server:

   ```
   docker run --rm ghcr.io/xplosys/xplovoice-api:<tag> python -m xplovoice_api.ops gen-jwt-key   > XV_JWT_KEYS
   docker run --rm ghcr.io/xplosys/xplovoice-api:<tag> python -m xplovoice_api.ops gen-backup-key > XV_BACKUP_KEY
   openssl rand -hex 32 > XV_JWT_SECRET; openssl rand -hex 32 > XV_WORKER_KEY
   openssl rand -hex 32 > XV_SIMULATED_CARRIER_SECRET; openssl rand -hex 32 > XV_TEST_PAYMENT_SECRET
   python3 -c "from cryptography.fernet import Fernet; print('[\"'+Fernet.generate_key().decode()+'\"]')" > XV_ENCRYPTION_KEYS
   ```

   Database passwords: one random password each for `postgres`, `xplovoice_owner`, `xplovoice_app` and
   `xplovoice_backup`, written into the four URL files. **Copy `XV_BACKUP_KEY` and `XV_ENCRYPTION_KEYS` to a
   password manager off the server**: without them backups cannot be read.

   Docker Compose (without Swarm) mounts secret files with their owner and mode unchanged, and the app images run
   as non-root users. Keep every file mode 600 but give it to the user that reads it, or the readiness checks fail
   with `Permission denied: '/run/secrets/...'`:

   ```
   chown 10001:10001 XV_*                 # api, migrate, voice-worker and backup (user xplovoice in the image)
   chown 472:root GRAFANA_ADMIN_PASSWORD  # grafana
   chown 999:999 POSTGRES_PASSWORD        # postgres (only read when the database is first created)
   ```
6. **Database roles.** On first start `postgres-init.sql` creates the roles with development passwords. Change
   them to the generated ones before the first deploy:

   ```
   docker compose -f infra/compose/docker-compose.prod.yml up -d postgres
   docker compose -f infra/compose/docker-compose.prod.yml exec postgres psql -U postgres \
     -c "alter role xplovoice_owner password '...'" -c "alter role xplovoice_app password '...'" \
     -c "alter role xplovoice_backup password '...'"
   ```

7. **Platform admin.** After the first deploy, create the first platform admin as in
   [local development](../local-development.md#platform-admin) and turn on two-factor for that account.

## Deploying a release

```
infra/deploy/deploy.sh production <image-tag>
```

The script:

0. on a **first install** (the database has no schema yet), runs the migrations, takes the first backup and runs the
   first restore drill, because the readiness checks look for all three;
1. pulls (or builds) the tag and runs the readiness checks (`ops preflight`, in the backup service, which holds the
   backup secrets) with the new image against the live database; any failing blocking check stops here with nothing
   changed;
2. takes an encrypted backup (the data rollback point);
3. runs migrations, then restarts api, web, the voice worker and the backup service on the new tag;
4. waits for `/readyz`, then runs the smoke test against the public names;
5. records the tag as deployed, or, if the smoke test fails, switches the containers back to the previous tag.

The voice worker has a 15-minute stop grace period so calls in progress finish before it stops. Deploy outside the
busiest calling hours.

Deploy to staging first, with the same tag, and run the [load test](../benchmarks/phase-9-load.md) there before a
production deploy that changes the call path.

## Rollback

**Automatic.** A failed smoke test switches back to the previous tag. Migrations stay applied: each migration is
written so the previous release still runs against it (add columns and tables first, remove them in a later release).

**By hand, code only.** `infra/deploy/deploy.sh production <previous-tag>` (the previous tag is in
`infra/env/.deployed-production` history or the release list).

**By hand, with data.** Only when a migration broke data and the previous release cannot run against it:

1. Stop traffic: `docker compose -f infra/compose/docker-compose.prod.yml stop caddy voice-worker api web`.
2. Restore the backup taken in step 2 of the deploy, as in
   [backup and recovery](backup-and-recovery.md#restoring-production). Writes since that backup are lost; note the
   time window for the incident record.
3. Deploy the previous tag.
4. Record the incident and the data window ([runbooks](runbooks.md#incident-record)).

## Staging

Staging is the same stack with `infra/env/staging.env` and `XV_DEPLOY_ENV=staging`. It runs on its own VPS or, on a
shared VPS, as a separate Compose project (`-p xplovoice-staging`) with its own volumes and different host ports.
Staging uses synthetic data only.
