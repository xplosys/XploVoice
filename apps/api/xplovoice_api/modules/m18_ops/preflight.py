# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Production readiness checks (preflight). Phase 9 deployment validation, ADR-0012.

Each check reads the live configuration, database catalog or Redis and reports what it saw. A check is
`blocking` in staging and production: the deploy script runs `python -m xplovoice_api.ops preflight` before it
switches traffic, and any failing blocking check stops the deploy. In development and test the same checks run
and report, but development defaults are expected, so they are warnings there, not failures.

Nothing here is a claim of production readiness: it is the subset of the readiness checklist that software can
check (docs/operations/production-readiness-checklist.md lists the rest)."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

from ...core import audit, ratelimit
from ...core.config import DEV_LIVEKIT_SECRET, DEV_SECRET_FIELDS, Settings, get_settings
from ...core.security import load_signing_keys
from ..m25_evidence import controls

MIGRATIONS = Path(__file__).resolve().parents[3] / "migrations"


@dataclass
class Check:
    key: str
    name: str
    status: str  # pass | warn | fail
    detail: str
    blocking: bool = True


def _ok(key: str, name: str, ok: bool, detail: str, settings: Settings, *, blocking: bool = True) -> Check:
    if ok:
        return Check(key, name, "pass", detail, blocking)
    # Outside staging and production a failure is expected (development defaults) and only warns.
    status = "fail" if settings.is_production_like and blocking else "warn"
    return Check(key, name, status, detail, blocking)


# ------------------------------------------------------------------ configuration
def signing_keys(s: Settings) -> Check:
    try:
        keys = load_signing_keys(s.jwt_keys)
    except ValueError as e:
        return _ok("signing_keys", "Access tokens are signed with Ed25519 keys", False, str(e), s)
    return _ok(
        "signing_keys",
        "Access tokens are signed with Ed25519 keys",
        bool(keys),
        f"{len(keys)} key(s), signing with {keys[0].kid}." if keys else "No keys: HS256 development signing.",
        s,
    )


def secrets(s: Settings) -> Check:
    weak = [f for f in DEV_SECRET_FIELDS if str(getattr(s, f)).startswith("dev-only")]
    if s.livekit_api_secret == DEV_LIVEKIT_SECRET or s.livekit_api_key == "devkey":
        weak.append("livekit_api_key/secret")
    if not s.encryption_keys:
        weak.append("encryption_keys")
    return _ok(
        "secrets",
        "No development secret is in use",
        not weak,
        "Every secret is set." if not weak else "Development values: " + ", ".join(weak),
        s,
    )


def cors(s: Settings) -> Check:
    bad = [
        o for o in s.cors_origins if o == "*" or not o.startswith("https://") or "localhost" in o or "127.0.0.1" in o
    ]
    return _ok(
        "cors",
        "Browser origins are https and named",
        bool(s.cors_origins) and not bad,
        ", ".join(s.cors_origins) if not bad else "Not allowed in production: " + ", ".join(bad),
        s,
    )


def public_urls(s: Settings) -> Check:
    bad = [
        u
        for u in (s.livekit_url, s.jwt_issuer)
        if not u.startswith(("https://", "wss://")) or "localhost" in u or "127.0.0.1" in u
    ]
    return _ok(
        "public_urls",
        "Public addresses use TLS",
        not bad,
        "LiveKit and the token issuer use TLS." if not bad else "Without TLS: " + ", ".join(bad),
        s,
    )


def malware_scanner(s: Settings) -> Check:
    return _ok(
        "malware_scanner",
        "Uploads are scanned by ClamAV",
        bool(s.clamav_url),
        s.clamav_url or "XV_CLAMAV_URL not set: staging and production refuse uploads.",
        s,
        blocking=False,
    )


def backups_configured(s: Settings) -> Check:
    missing = [
        n
        for n, v in (
            ("XV_BACKUP_DATABASE_URL", s.backup_database_url),
            ("XV_BACKUP_KEY", s.backup_key),
            ("XV_RESTORE_ADMIN_URL", s.restore_admin_url),
        )
        if not v
    ]
    return _ok(
        "backups_configured",
        "Encrypted backups and the restore drill are configured",
        not missing,
        f"Backups go to {s.backup_dir}." if not missing else "Not set: " + ", ".join(missing),
        s,
    )


def release(s: Settings) -> Check:
    return _ok(
        "release",
        "The running release is identified",
        s.commit_sha != "unknown",
        f"Commit {s.commit_sha}." if s.commit_sha != "unknown" else "XV_COMMIT_SHA not set.",
        s,
        blocking=False,
    )


CONFIG_CHECKS: tuple[Callable[[Settings], Check], ...] = (
    signing_keys,
    secrets,
    cors,
    public_urls,
    malware_scanner,
    backups_configured,
    release,
)


# ------------------------------------------------------------------ database and services
def _from_control(r: controls.Result, s: Settings) -> Check:
    return _ok(r.key, r.name, r.passed, r.detail, s)


def migration_chain() -> list[str]:
    """The release's revisions, oldest first (the migrations form one linear chain)."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    return [r.revision for r in reversed(list(ScriptDirectory.from_config(cfg).walk_revisions()))]


def migrations_at_head(session: Session, s: Settings, *, before_migrations: bool = False) -> Check:
    """At the release's head. Before a deploy migrates (`before_migrations`), a database that is behind on the same
    chain also passes: the deploy applies the missing revisions next, and the checks after it require the head.
    Ahead of the release, off its chain, or unversioned always fails."""
    chain = migration_chain()
    head = chain[-1]
    current = session.scalar(text("select version_num from alembic_version"))
    name = "Database schema is at the release's migration head"
    if current == head:
        return _ok("migrations", name, True, f"At {current}.", s)
    if before_migrations and current in chain:
        pending = chain[chain.index(current) + 1 :]
        return _ok(
            "migrations",
            name,
            True,
            f"Database at {current}; this deploy applies {len(pending)} migration(s) up to {head}.",
            s,
        )
    why = "not a revision of this release (ahead of it, or another branch)" if current else "not versioned"
    return _ok("migrations", name, False, f"Database at {current or 'none'} ({why}); release expects {head}.", s)


def audit_chain(session: Session, s: Settings) -> Check:
    r = audit.verify_chain(session)
    note = (
        f" {len(r['accepted'])} reviewed break(s) accepted (event {', '.join(str(x['id']) for x in r['accepted'])})."
        if r["accepted"]
        else ""
    )
    return _ok(
        "audit_chain",
        "Audit hash chain verifies",
        r["ok"],
        f"{r['events']} events in {r['chains']} chains.{note}"
        if r["ok"]
        else f"{len(r['breaks'])} break(s), first at event {r['breaks'][0]['id']}.{note}",
        s,
    )


def recent_backup(session: Session, s: Settings) -> Check:
    row = session.execute(
        text(
            "select max(finished_at) filter (where kind = 'backup') as b, "
            "max(finished_at) filter (where kind = 'restore_drill') as d "
            "from ops_backup_runs where status = 'succeeded'"
        )
    ).one()
    now = datetime.now(UTC)
    problems = []
    if not row.b or now - row.b > timedelta(hours=s.backup_max_age_hours):
        problems.append(f"no successful backup in {s.backup_max_age_hours} h")
    if not row.d or now - row.d > timedelta(days=s.restore_drill_max_age_days):
        problems.append(f"no passing restore drill in {s.restore_drill_max_age_days} days")
    detail = (
        f"Last backup {row.b:%Y-%m-%d %H:%M} UTC, last drill {row.d:%Y-%m-%d %H:%M} UTC."
        if not problems
        else "; ".join(problems).capitalize() + "."
    )
    return _ok("recent_backup", "A recent backup exists and has been restored", not problems, detail, s)


def redis_ok(_: Session, s: Settings) -> Check:
    try:
        ratelimit.client().ping()
        ok, detail = True, "Reachable."
    except Exception as e:  # noqa: BLE001
        ok, detail = False, f"Unreachable: {type(e).__name__}"
    return _ok("redis", "Redis (rate limits, voice dispatch) is reachable", ok, detail, s)


def runtime_role(session: Session, s: Settings) -> Check:
    return _from_control(controls.runtime_role(session), s)


def rls_forced(session: Session, s: Settings) -> Check:
    return _from_control(controls.rls_forced(session), s)


def append_only(session: Session, s: Settings) -> Check:
    return _from_control(controls.append_only(session), s)


DB_CHECKS: tuple[Callable[[Session, Settings], Check], ...] = (
    runtime_role,
    rls_forced,
    append_only,
    migrations_at_head,
    audit_chain,
    recent_backup,
    redis_ok,
)


def run(session: Session, settings: Settings | None = None, *, before_migrations: bool = False) -> dict:
    """Runs every check. `session` must see the whole audit log and ops tables (platform admin context, or the
    CLI's own transaction with app.platform_admin on). `before_migrations`: the deploy's check of a new release
    against the live database, which may still be behind on migrations (see migrations_at_head)."""
    s = settings or get_settings()
    results = [c(s) for c in CONFIG_CHECKS]
    for c in DB_CHECKS:
        try:
            with session.begin_nested():
                if c is migrations_at_head:
                    results.append(migrations_at_head(session, s, before_migrations=before_migrations))
                else:
                    results.append(c(session, s))
        except Exception as e:  # noqa: BLE001 - a broken check must fail, not crash the run
            results.append(
                _ok(
                    c.__name__, c.__name__.replace("_", " ").capitalize(), False, f"Check failed: {type(e).__name__}", s
                )
            )
    failures = [r for r in results if r.status == "fail"]
    return {
        "passed": not failures,
        "blocking_failures": len(failures),
        "warnings": sum(r.status == "warn" for r in results),
        "environment": s.environment,
        "commit_sha": s.commit_sha,
        "checked_at": datetime.now(UTC).isoformat(),
        "results": [asdict(r) for r in results],
    }
