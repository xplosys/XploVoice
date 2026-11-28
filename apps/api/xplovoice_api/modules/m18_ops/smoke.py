# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Post-deploy smoke test (Phase 9 deployment validation). Runs from outside, against the public addresses, and
reads nothing private: it needs no account. The deploy script runs it after switching traffic and rolls back if it
fails. Each check says what it saw."""

from dataclasses import asdict, dataclass

import httpx


@dataclass
class Check:
    key: str
    name: str
    passed: bool
    detail: str


def run(
    api: str,
    web: str | None = None,
    *,
    production: bool = True,
    timeout: float = 10.0,
    http: httpx.Client | None = None,
) -> dict:
    api = api.rstrip("/")
    out: list[Check] = []

    def add(key: str, name: str, ok: bool, detail: str) -> None:
        out.append(Check(key, name, ok, detail))

    with http or httpx.Client(timeout=timeout, follow_redirects=False) as c:
        try:
            r = c.get(f"{api}/healthz")
            add("healthz", "API answers its liveness check", r.status_code == 200, f"HTTP {r.status_code}")
        except httpx.HTTPError as e:
            add("healthz", "API answers its liveness check", False, type(e).__name__)
            return {"passed": False, "results": [asdict(x) for x in out]}
        r = c.get(f"{api}/readyz")
        add(
            "readyz", "API reaches its database and Redis", r.status_code == 200, f"HTTP {r.status_code} {r.text[:120]}"
        )

        h = r.headers
        want = {"x-content-type-options": "nosniff", "x-frame-options": "DENY"}
        missing = [k for k, v in want.items() if h.get(k) != v]
        if production and "strict-transport-security" not in h:
            missing.append("strict-transport-security")
        add("headers", "Security headers are sent", not missing, "All present." if not missing else ", ".join(missing))

        r = c.get(f"{api}/metrics")
        add(
            "metrics_private",
            "Metrics are not reachable from outside",
            r.status_code in (403, 404),
            f"HTTP {r.status_code}",
        )
        if production:
            r = c.get(f"{api}/docs")
            add("docs_off", "Interactive API docs are off", r.status_code == 404, f"HTTP {r.status_code}")

        r = c.get(f"{api}/.well-known/jwks.json")
        keys = r.json().get("keys", []) if r.status_code == 200 else []
        ok = bool(keys) and all(k.get("alg") == "EdDSA" and "d" not in k for k in keys)
        add("jwks", "Public signing keys are published (no private parts)", ok or not production, f"{len(keys)} key(s)")

        r = c.get(f"{api}/v1/auth/me")
        add("auth_required", "Protected routes need a token", r.status_code == 401, f"HTTP {r.status_code}")

        r = c.options(
            f"{api}/v1/auth/login",
            headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
        )
        allowed = r.headers.get("access-control-allow-origin")
        add("cors", "Unknown origins are not allowed", allowed is None, f"allow-origin={allowed!r}")

        r = c.post(
            f"{api}/v1/auth/login", content=b"x" * (11 * 1024 * 1024), headers={"Content-Type": "application/json"}
        )
        add("size_limit", "Oversized requests are refused", r.status_code == 413, f"HTTP {r.status_code}")

        if web:
            web = web.rstrip("/")
            r = c.get(f"{web}/login")
            csp = r.headers.get("content-security-policy", "")
            add(
                "web",
                "Web app serves the sign-in page with a content security policy",
                r.status_code == 200 and "frame-ancestors 'none'" in csp,
                f"HTTP {r.status_code}, CSP {'set' if csp else 'missing'}",
            )
    return {"passed": all(x.passed for x in out), "results": [asdict(x) for x in out]}
