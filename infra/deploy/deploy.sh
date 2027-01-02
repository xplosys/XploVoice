#!/usr/bin/env bash
# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
# Deploys an image tag to staging or production on the VPS, with validation and automatic rollback.
#
#   infra/deploy/deploy.sh <staging|production> <image-tag>
#
# 0. First install (empty database): runs migrations, a first backup and a restore drill, which preflight expects.
# 1. Pulls the tag (with XV_BUILD_ON_SERVER=true in the env file, builds it from this checkout instead) and runs
#    the readiness checks (preflight --before-migrations) with the new image against the live database.
#    Any blocking failure stops here, before anything changes.
# 2. Takes an encrypted backup (the rollback point for data).
# 3. Runs migrations, runs the readiness checks again (now requiring the exact migration head), then restarts api,
#    web and the voice worker on the new tag.
# 4. Waits for /readyz, then runs the smoke test against the public addresses.
# 5. If 4 fails, switches the containers back to the previous tag. Migrations are not reversed automatically:
#    every migration is written so the previous release still runs against it (expand, then contract in a later
#    release); if one is not, docs/operations/deployment.md#rollback says how to restore the backup from step 2.
set -euo pipefail

ENV_NAME="${1:?usage: deploy.sh <staging|production> <image-tag>}"
TAG="${2:?usage: deploy.sh <staging|production> <image-tag>}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
COMPOSE=(docker compose -f "$ROOT/infra/compose/docker-compose.prod.yml")
# Server-only additions (not in git), e.g. attaching Caddy to another stack's network for a site in
# infra/caddy/sites/. See docs/operations/deployment.md.
LOCAL_COMPOSE="$ROOT/infra/compose/docker-compose.local.yml"
[[ -f "$LOCAL_COMPOSE" ]] && COMPOSE+=(-f "$LOCAL_COMPOSE")
STATE="$ROOT/infra/env/.deployed-$ENV_NAME"
export XV_DEPLOY_ENV="$ENV_NAME"

set -a
# shellcheck disable=SC1090
. "$ROOT/infra/env/$ENV_NAME.env"
set +a

PREVIOUS="$(cat "$STATE" 2>/dev/null || true)"
echo "Deploying $TAG to $ENV_NAME (previous: ${PREVIOUS:-none})"

export XV_IMAGE_TAG="$TAG"
if [ "${XV_BUILD_ON_SERVER:-false}" = "true" ]; then
  # No registry: build the release from the code checked out here. The web image takes XV_LIVEKIT_URL at build time.
  echo "== Building $TAG on this server"
  "${COMPOSE[@]}" build api web backup
else
  "${COMPOSE[@]}" pull api web voice-worker backup migrate
fi
"${COMPOSE[@]}" up -d --wait postgres redis
"${COMPOSE[@]}" up -d clamav

# First install: an empty database has no schema, backup or restore drill yet, and the readiness checks look for
# all three. Create them first; there is no data to protect, so nothing here can be lost.
FIRST_INSTALL=false
if [ "$("${COMPOSE[@]}" exec -T postgres psql -U postgres -d xplovoice -tAc \
      "select to_regclass('public.alembic_version') is null")" = "t" ]; then
  FIRST_INSTALL=true
  echo "== First install: migrations, first backup and restore drill"
  "${COMPOSE[@]}" up -d --no-deps migrate
  "${COMPOSE[@]}" wait migrate
  "${COMPOSE[@]}" run --rm --no-deps backup python -m xplovoice_api.ops backup
  "${COMPOSE[@]}" run --rm --no-deps backup python -m xplovoice_api.ops verify-backup
fi

# The backup service runs the checks: it has the release's code and, unlike the API, the backup secrets.
echo "== Readiness checks with the new release"
# --before-migrations: the database may still be behind this release on its migration chain; step 3 migrates it.
"${COMPOSE[@]}" run --rm --no-deps backup python -m xplovoice_api.ops preflight --before-migrations || {
  echo "Preflight failed: nothing was changed." >&2
  exit 1
}

if [ "$FIRST_INSTALL" = "false" ]; then
  echo "== Backup before migrating"
  "${COMPOSE[@]}" run --rm --no-deps backup python -m xplovoice_api.ops backup

  echo "== Migrations and restart"
  "${COMPOSE[@]}" up -d --no-deps migrate
  "${COMPOSE[@]}" wait migrate
fi

# After migrating, every check again, now requiring the exact migration head. The running containers are still the
# previous release, which runs against the migrated schema (migrations are expand-only), so stopping here is safe.
echo "== Readiness checks after migrations"
"${COMPOSE[@]}" run --rm --no-deps backup python -m xplovoice_api.ops preflight || {
  echo "Post-migration checks failed: the previous release is still serving. Investigate before retrying." >&2
  exit 1
}
# The voice worker is restarted last and on its own: the old one drains for up to its 15-minute stop grace period
# so calls in progress can finish, and Compose would otherwise hold the new api and web until it exits.
SERVICES=(api web backup livekit caddy)
# Phone calls through your own SIP trunk: only when this server has a SIP bridge configuration.
if [[ -f "$ROOT/infra/env/sip.$ENV_NAME.yaml" ]]; then
  COMPOSE+=(--profile sip)
  SERVICES+=(sip)
fi
"${COMPOSE[@]}" up -d --no-deps "${SERVICES[@]}"

echo "== Waiting for the API"
for _ in $(seq 1 60); do
  if "${COMPOSE[@]}" exec -T api python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/readyz')" 2>/dev/null; then
    break
  fi
  sleep 2
done

echo "== Voice worker (the old one finishes its calls first; the app is already serving the new release)"
"${COMPOSE[@]}" up -d --no-deps voice-worker

echo "== Smoke test"
# On a first install (or new names) Caddy is still obtaining certificates for a minute or so: give it up to
# three attempts, 30 s apart, before treating the release as broken.
smoke() {
  "${COMPOSE[@]}" run --rm --no-deps api python -m xplovoice_api.ops smoke \
    --api "https://$XV_API_HOST" --web "https://$XV_WEB_HOST"
}
SMOKE_OK=false
for attempt in 1 2 3; do
  if smoke; then SMOKE_OK=true; break; fi
  [ "$attempt" -lt 3 ] && { echo "Smoke test attempt $attempt failed; retrying in 30 s" >&2; sleep 30; }
done
if [ "$SMOKE_OK" = "true" ]; then
  echo "$TAG" > "$STATE"
  echo "Deployed $TAG to $ENV_NAME."
  exit 0
fi

echo "Smoke test failed." >&2
if [ -n "$PREVIOUS" ]; then
  echo "Rolling back to $PREVIOUS" >&2
  export XV_IMAGE_TAG="$PREVIOUS"
  "${COMPOSE[@]}" up -d --no-deps api web backup
  "${COMPOSE[@]}" up -d --no-deps voice-worker
fi
exit 1
