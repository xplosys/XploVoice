# Server-only Caddy sites

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys

Files named `*.caddy` here are imported by `infra/caddy/Caddyfile` and are **not in git** (`.gitignore`).
Use them for other sites served by the same Caddy on this host, for example another stack's app. Deploys
unpack the repository over the checkout and never overwrite or delete them.

If such a site's upstream is on another Docker network, attach Caddy to it in the server-only
`infra/compose/docker-compose.local.yml` (also not in git), which `infra/deploy/deploy.sh` adds when present:

```yaml
services:
  caddy:
    networks: [default, other_stack_default]
networks:
  other_stack_default:
    external: true
```

Refer to upstreams by container name, never by a bare service name such as `livekit`, which another stack's
network may also answer to.
