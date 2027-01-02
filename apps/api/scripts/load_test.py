# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Phase 9 load test of the control-plane API (master prompt section 28, "Performance testing. Load testing").

Virtual users sign in once and then loop over a weighted mix of what dashboard users and test chats do: who am
I, the call list, the agent list, analytics, voice quality, and a text-chat turn with an agent (which runs the
whole conversation path: agent config, tool gateway, retrieval, the AI gateway and metering). Each level runs
for a fixed time; the report gives throughput, error rate and p50/p95/p99 latency per request type.

Development only: it uses the mock AI provider, so the chat turn measures XploVoice's own overhead, not a
vendor's. Run the API with the per-address rate limit raised (one load generator is one address):

    XV_API_RATE_LIMIT_PER_MINUTE=1000000 XV_LOGIN_RATE_LIMIT_PER_MINUTE=1000 \\
        uv run uvicorn xplovoice_api.main:app --workers 4 --port 8000
    uv run python scripts/load_test.py --api http://localhost:8000 --levels 10,50,100 --seconds 30 --out load.md

Exit status 1 if a level breaks a threshold (error rate over 1%, or read p95 over --read-p95-ms).
"""

import argparse
import asyncio
import random
import statistics
import sys
import time
import uuid
from collections import defaultdict

import httpx

PASSWORD = "Load-Test-Passw0rd-123!"  # noqa: S105 - synthetic load-test accounts only
MIX = [  # (name, weight)
    ("me", 30),
    ("calls", 20),
    ("agents", 15),
    ("analytics", 10),
    ("voice_quality", 5),
    ("chat_turn", 20),
]
READS = {"me", "calls", "agents", "analytics", "voice_quality"}


def pct(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    v = sorted(values)
    return v[max(0, min(len(v) - 1, int(round(p / 100 * (len(v) - 1)))))]


async def setup(c: httpx.AsyncClient, orgs: int) -> list[dict]:
    out = []
    for i in range(orgs):
        email = f"load-{uuid.uuid4().hex[:8]}@example.com"
        r = await c.post(
            "/v1/auth/register",
            json={
                "email": email,
                "password": PASSWORD,
                "display_name": "Load test",
                "organization_name": f"Load Test Clinic {i} (synthetic)",
                "country_code": "IN" if i % 2 == 0 else "US",
            },
        )
        r.raise_for_status()
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cat = (await c.get("/v1/ai/catalog", headers=h)).json()
        for kind, key in (("llm", "mock-chat"), ("stt", "mock-stt"), ("tts", "mock-tts")):
            mid = next(m["id"] for p in cat for m in p["models"] if m["model_key"] == key)
            (await c.put(f"/v1/ai/routes/{kind}", headers=h, json={"routes": [{"model_id": mid}]})).raise_for_status()
        a = await c.post("/v1/agents", headers=h, json={"name": "Load agent", "config": {"greeting": "Hello."}})
        a.raise_for_status()
        out.append({"email": email, "headers": h, "agent": a.json()["id"]})
    return out


async def user(c: httpx.AsyncClient, org: dict, until: float, stats: dict, errors: dict, rng: random.Random) -> None:
    h, agent = org["headers"], org["agent"]
    names = [n for n, _ in MIX]
    weights = [w for _, w in MIX]
    chat_id: str | None = None
    turns = 0
    while time.perf_counter() < until:
        name = rng.choices(names, weights)[0]
        t0 = time.perf_counter()
        try:
            if name == "me":
                r = await c.get("/v1/auth/me", headers=h)
            elif name == "calls":
                r = await c.get("/v1/calls?limit=20", headers=h)
            elif name == "agents":
                r = await c.get("/v1/agents", headers=h)
            elif name == "analytics":
                r = await c.get("/v1/analytics/overview?days=30", headers=h)
            elif name == "voice_quality":
                r = await c.get("/v1/analytics/voice-quality?days=30", headers=h)
            else:
                if chat_id is None or turns >= 5:
                    s = await c.post(f"/v1/agents/{agent}/chat", headers=h, json={})
                    s.raise_for_status()
                    chat_id, turns = s.json()["call_id"], 0
                t0 = time.perf_counter()  # time the turn only
                r = await c.post(
                    f"/v1/calls/{chat_id}/chat", headers=h, json={"text": "Do you have anything on Friday morning?"}
                )
                turns += 1
                if r.status_code == 200 and r.json().get("ended"):
                    chat_id = None
            ms = (time.perf_counter() - t0) * 1000
            stats[name].append(ms)
            if r.status_code >= 400:
                errors[name][r.status_code] += 1
        except httpx.HTTPError as e:
            errors[name][type(e).__name__] += 1


async def level(api: str, vus: int, seconds: int, orgs: list[dict]) -> dict:
    stats: dict[str, list[float]] = defaultdict(list)
    errors: dict[str, dict] = defaultdict(lambda: defaultdict(int))
    limits = httpx.Limits(max_connections=vus + 10, max_keepalive_connections=vus + 10)
    async with httpx.AsyncClient(base_url=api, timeout=30, limits=limits) as c:
        until = time.perf_counter() + seconds
        t0 = time.perf_counter()
        await asyncio.gather(
            *(user(c, orgs[i % len(orgs)], until, stats, errors, random.Random(i)) for i in range(vus))  # noqa: S311
        )
        elapsed = time.perf_counter() - t0
    total = sum(len(v) for v in stats.values())
    failed = sum(sum(e.values()) for e in errors.values())
    reads = [x for n in READS for x in stats.get(n, [])]
    return {
        "vus": vus,
        "seconds": round(elapsed, 1),
        "requests": total,
        "rps": round(total / elapsed, 1),
        "error_rate": failed / max(1, total + failed),
        "read_p95": pct(reads, 95),
        "rows": {
            n: {
                "count": len(stats.get(n, [])),
                "p50": pct(stats.get(n, []), 50),
                "p95": pct(stats.get(n, []), 95),
                "p99": pct(stats.get(n, []), 99),
                "mean": statistics.fmean(stats[n]) if stats.get(n) else float("nan"),
                "errors": dict(errors.get(n, {})),
            }
            for n, _ in MIX
        },
    }


def report(results: list[dict], args: argparse.Namespace) -> str:
    lines = [
        f"Levels: {args.levels} virtual users, {args.seconds} s each, {args.orgs} organisations, API {args.api}.",
        "",
        "| Users | Requests | Requests/s | Errors | Read p95 (ms) |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r['vus']} | {r['requests']} | {r['rps']} | {r['error_rate'] * 100:.2f}% | {r['read_p95']:.0f} |"
        )
    for r in results:
        lines += [
            "",
            f"**{r['vus']} users**",
            "",
            "| Request | Count | p50 ms | p95 ms | p99 ms | Errors |",
            "|---|---|---|---|---|---|",
        ]
        for n, row in r["rows"].items():
            errs = ", ".join(f"{k}: {v}" for k, v in row["errors"].items()) or "0"
            lines.append(f"| {n} | {row['count']} | {row['p50']:.0f} | {row['p95']:.0f} | {row['p99']:.0f} | {errs} |")
    return "\n".join(lines)


async def main_async(args: argparse.Namespace) -> int:
    async with httpx.AsyncClient(base_url=args.api, timeout=30) as c:
        orgs = await setup(c, args.orgs)
    results = []
    for vus in [int(x) for x in args.levels.split(",")]:
        r = await level(args.api, vus, args.seconds, orgs)
        print(f"{vus} users: {r['rps']} req/s, errors {r['error_rate'] * 100:.2f}%, read p95 {r['read_p95']:.0f} ms")
        results.append(r)
    text = report(results, args)
    if args.out:
        with open(args.out, "w") as f:
            f.write(text + "\n")
    print(text)
    bad = [r for r in results if r["error_rate"] > 0.01 or r["read_p95"] > args.read_p95_ms]
    return 1 if bad else 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--api", default="http://localhost:8000")
    p.add_argument("--levels", default="10,50,100")
    p.add_argument("--seconds", type=int, default=30)
    p.add_argument("--orgs", type=int, default=4)
    p.add_argument("--read-p95-ms", type=float, default=500)
    p.add_argument("--out")
    return asyncio.run(main_async(p.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
