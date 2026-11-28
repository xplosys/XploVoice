# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest
from prometheus_client.core import GaugeMetricFamily
from sqlalchemy import text

from ...core import ratelimit
from ...core.db import get_engine
from ...core.security import jwks

router = APIRouter(tags=["M18 Observability & Operations"])


class BackupCollector:
    """xv_backup_last_success_timestamp_seconds{kind="backup"|"restore_drill"}, read at scrape time so the
    BackupMissing and RestoreDrillMissing alerts (infra/monitoring/alerts.yml) need no extra exporter."""

    def collect(self):  # type: ignore[no-untyped-def]
        g = GaugeMetricFamily(
            "xv_backup_last_success_timestamp_seconds",
            "Unix time of the last successful backup or restore drill",
            labels=["kind"],
        )
        try:
            with get_engine().begin() as c:
                c.execute(text("select set_config('app.platform_admin', 'on', true)"))
                for kind, ts in c.execute(
                    text(
                        "select kind, extract(epoch from max(finished_at)) from ops_backup_runs "
                        "where status = 'succeeded' group by kind"
                    )
                ):
                    g.add_metric([kind], float(ts))
        except Exception:  # noqa: BLE001, S110 - metrics must never fail the scrape
            pass
        yield g


_collector = BackupCollector()
try:
    REGISTRY.register(_collector)
except ValueError:  # already registered (module reloaded)
    pass


@router.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@router.get("/readyz")
def readyz(response: Response) -> dict:
    checks = {}
    try:
        with get_engine().connect() as c:
            c.execute(text("select 1"))
        checks["database"] = "ok"
    except Exception:  # noqa: BLE001
        checks["database"] = "error"
    try:
        ratelimit.client().ping()
        checks["redis"] = "ok"
    except Exception:  # noqa: BLE001
        checks["redis"] = "error"
    ok = all(v == "ok" for v in checks.values())
    response.status_code = 200 if ok else 503
    return {"status": "ok" if ok else "degraded", "checks": checks}


@router.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    # Exposed on the internal network only (reverse proxy blocks /metrics publicly). No tenant or PII labels.
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@router.get("/.well-known/jwks.json")
def jwks_document(response: Response) -> dict:
    """Public keys that verify XploVoice access tokens (Ed25519). Safe to cache for a few minutes."""
    response.headers["Cache-Control"] = "public, max-age=300"
    return jwks()
