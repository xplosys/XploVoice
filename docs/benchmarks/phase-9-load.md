# Phase 9 load test of the control-plane API

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys

**What this measures.** The API under concurrent dashboard and test-chat traffic: sign-in checks, call and agent
lists, analytics, voice quality and text-chat turns (agent config, tool gateway, retrieval, the AI gateway and
metering) with `scripts/load_test.py`. Virtual users loop for 30 s at each level, with no think time, over four
synthetic organisations (two in India, two in the US).

**What this does not measure.** Real AI vendors (the mock provider answers at once), voice media (LiveKit and SIP;
see the [Phase 3 voice benchmark](phase-3-latency.md)), and production hardware. It is **not** a capacity
statement for production. Rerun it on the staging VPS before launch and record the numbers there.

**Where it ran.** One 4 vCPU, 15 GB cloud container running everything at once: the API (uvicorn, 4 processes),
PostgreSQL 16, Redis 7 and the load generator itself. `XV_ENVIRONMENT=development`, the per-address rate limit
raised for the single load generator, commit of this pull request, 28 November 2026.

```
XV_API_RATE_LIMIT_PER_MINUTE=1000000 uv run uvicorn xplovoice_api.main:app --workers 4
uv run python scripts/load_test.py --levels 10,50,100,200 --seconds 30
```

## What the first runs found, and what changed

The first run, before the fixes below, had **requests hanging for 30 seconds** at 100 users (ReadTimeout on 0.9%
of requests) and, after a first attempt at a fix, 11% errors at 200 users.

1. **Thread and connection deadlock.** A request holds its pooled database connection while it waits for a worker
   thread, and a thread can block waiting for a connection. Under load every thread was waiting for a connection
   held by a request that was waiting for a thread, until the pool timed out. Each API process now admits at most
   `XV_API_MAX_IN_FLIGHT` (16) requests at once; the rest wait without a thread or a connection, and get a 503
   with `Retry-After` after `XV_API_QUEUE_TIMEOUT_SECONDS` (15 s) rather than hanging. Pool size, overflow and
   checkout timeout are settings, and a pool timeout answers 503 too.
2. **A success was sent before it was saved.** The request transaction committed after the response had gone out,
   so a client that acted on a success at once could miss its own write. Two chat turns sent back to back got the
   same transcript position and the second failed with a 500. Every route now commits before it responds.

## Results after the fixes

| Users | Requests | Requests/s | Errors | Read p95 (ms) |
|---|---|---|---|---|
| 10 | 5072 | 168.6 | 0.00% | 126 |
| 50 | 4419 | 145.3 | 0.02% | 960 |
| 100 | 4236 | 138.4 | 0.00% | 2000 |
| 200 | 3475 | 109.6 | 0.00% | 5155 |

The single error at 50 users is a client-side `ReadError` (a connection the generator dropped), not a server
error. No request hung and the server logged no exceptions.

**Reading the numbers.** At 10 users every request type stays under 250 ms at p95 (reads under 170 ms). From 50
users on, the four API processes and PostgreSQL saturate the four shared CPUs (top showed each API process at
60–100% CPU, with the load generator taking most of a core), so extra users queue: latency grows with the queue,
errors stay at zero. Throughput falls a little at 200 users because the generator and the server compete for the
same cores. On this machine the API's working limit is roughly 140–170 requests per second; production sizing
needs a staging run on the real VPS, with the generator on a separate machine.

**10 users**

| Request | Count | p50 ms | p95 ms | p99 ms |
|---|---|---|---|---|
| me | 1508 | 13 | 95 | 113 |
| calls | 1012 | 18 | 123 | 146 |
| agents | 756 | 16 | 108 | 127 |
| analytics | 504 | 23 | 169 | 200 |
| voice_quality | 239 | 19 | 125 | 150 |
| chat_turn | 1053 | 36 | 232 | 253 |

**100 users**

| Request | Count | p50 ms | p95 ms | p99 ms |
|---|---|---|---|---|
| me | 1311 | 449 | 1992 | 3228 |
| calls | 848 | 425 | 1970 | 3469 |
| agents | 621 | 467 | 2073 | 3543 |
| analytics | 399 | 470 | 1935 | 3071 |
| voice_quality | 193 | 416 | 2170 | 3415 |
| chat_turn | 864 | 494 | 1997 | 3168 |

## Thresholds

`load_test.py` exits with status 1 when a level has more than 1% errors or a read p95 over `--read-p95-ms`
(500 ms by default). On this machine the 10-user level passes and the saturated levels fail the latency threshold,
as expected. Use the staging run to set the production threshold and alert levels (`ApiSlow` in
`infra/monitoring/alerts.yml` fires at a 500 ms p95).
