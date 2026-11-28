# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Encrypted database backups and the restore drill (M18, ADR-0012).

Backup: pg_dump (custom format) through the read-only backup role, inside an exported snapshot so the row counts
in the manifest describe exactly what was dumped. The dump is encrypted as it streams (AES-256-GCM in 1 MiB
chunks, each bound to its position and to whether it is the last, so chunks cannot be reordered, dropped or cut
off) and never touches the disk in clear. A JSON manifest sits next to it: no data, only counts, the schema
revision and the dump's SHA-256.

Restore drill: decrypts a backup, restores it into a new scratch database, then checks it: the restore finished,
the schema revision and every table's row count match the manifest, the audit hash chain verifies end to end,
and row-level security is still forced on every tenant table. The scratch database is always dropped. Each run is
recorded in ops_backup_runs, which the admin console, the readiness check and the metrics read.

Copying backups off the server (S3-compatible storage) is awaiting configuration; see
docs/operations/backup-and-recovery.md.
"""

import base64
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO, Any

import psycopg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from ...core import audit
from ...core.config import Settings, get_settings
from ..m25_evidence import controls

MAGIC = b"XVBK1\n"
CHUNK = 1 << 20
SUFFIX = ".dump.xvbk"


class BackupError(RuntimeError):
    pass


# ------------------------------------------------------------------ encryption
def new_backup_key() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


def key_from(settings: Settings) -> bytes:
    if not settings.backup_key:
        raise BackupError("XV_BACKUP_KEY is not set")
    key = base64.urlsafe_b64decode(settings.backup_key.encode())
    if len(key) != 32:
        raise BackupError("XV_BACKUP_KEY must be 32 bytes, base64")
    return key


def _aad(index: int, final: bool) -> bytes:
    return MAGIC + index.to_bytes(4, "big") + (b"\x01" if final else b"\x00")


def encrypt_stream(src: IO[bytes], dst: IO[bytes], key: bytes) -> str:
    """Encrypts src into dst and returns the SHA-256 of the plaintext."""
    aes, prefix, digest = AESGCM(key), os.urandom(8), hashlib.sha256()
    dst.write(MAGIC + prefix)
    index, buf = 0, src.read(CHUNK)
    while True:
        nxt = src.read(CHUNK)
        final = not nxt
        digest.update(buf)
        ct = aes.encrypt(prefix + index.to_bytes(4, "big"), buf, _aad(index, final))
        dst.write(len(ct).to_bytes(4, "big") + ct)
        if final:
            return digest.hexdigest()
        buf, index = nxt, index + 1


def decrypt_stream(src: IO[bytes], dst: IO[bytes], key: bytes) -> str:
    if src.read(len(MAGIC)) != MAGIC:
        raise BackupError("Not an XploVoice backup file")
    aes, prefix, digest = AESGCM(key), src.read(8), hashlib.sha256()

    def chunk() -> bytes | None:
        head = src.read(4)
        if not head:
            return None
        if len(head) != 4:
            raise BackupError("Backup file is truncated")
        size = int.from_bytes(head, "big")
        body = src.read(size)
        if len(body) != size:
            raise BackupError("Backup file is truncated")
        return body

    index, ct = 0, chunk()
    if ct is None:
        raise BackupError("Backup file is empty")
    while ct is not None:
        nxt = chunk()
        try:
            pt = aes.decrypt(prefix + index.to_bytes(4, "big"), ct, _aad(index, nxt is None))
        except InvalidTag:
            raise BackupError("Backup cannot be decrypted: wrong key, or the file was altered or cut off") from None
        digest.update(pt)
        dst.write(pt)
        ct, index = nxt, index + 1
    return digest.hexdigest()


# ------------------------------------------------------------------ helpers
def libpq(url: str) -> str:
    """SQLAlchemy URL -> libpq connection string (drops the +driver part)."""
    u = make_url(url)
    return u.set(drivername="postgresql").render_as_string(hide_password=False)


def _env_for(url: str) -> tuple[str, dict[str, str]]:
    """Connection string without the password, and PGPASSWORD for the child process, so the password never
    shows in the process list."""
    u = make_url(url)
    env = {**os.environ}
    if u.password:
        env["PGPASSWORD"] = str(u.password)
    return u.set(drivername="postgresql", password=None).render_as_string(hide_password=False), env


PG_MAJOR = 16  # the server version the stack pins (pgvector/pgvector:pg16)


def _tool(name: str) -> str:
    """The PostgreSQL 16 client when it is installed next to other versions (Debian and Ubuntu keep each major
    version in /usr/lib/postgresql/<n>/bin). A newer pg_dump writes settings a 16 server refuses on restore,
    such as transaction_timeout in 17, so the drill must use the matching client."""
    versioned = Path(f"/usr/lib/postgresql/{PG_MAJOR}/bin/{name}")
    path = str(versioned) if versioned.exists() else shutil.which(name)
    if not path:
        raise BackupError(f"{name} is not installed")
    return path


def _counts(cur: psycopg.Cursor) -> dict[str, int]:
    cur.execute(
        "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
        "where n.nspname = 'public' and c.relkind in ('r', 'p') order by 1"
    )
    tables = [r[0] for r in cur.fetchall()]
    out = {}
    for t in tables:
        cur.execute(f'select count(*) from public."{t}"')  # noqa: S608 - names from the catalog
        out[t] = int(cur.fetchone()[0])  # type: ignore[index]
    return out


def _revision(cur: psycopg.Cursor) -> str | None:
    cur.execute("select to_regclass('public.alembic_version') is not null")
    if not cur.fetchone()[0]:  # type: ignore[index]
        return None
    cur.execute("select version_num from alembic_version")
    row = cur.fetchone()
    return row[0] if row else None


def record_run(settings: Settings, **row: Any) -> None:
    """Writes one ops_backup_runs row through the backup role. A failure to record never hides the result."""
    url = settings.backup_database_url
    if not url:
        return
    row.setdefault("details", {})
    cols = [
        "kind",
        "status",
        "started_at",
        "file_name",
        "size_bytes",
        "sha256",
        "alembic_revision",
        "tables_count",
        "rows_count",
        "details",
        "error",
    ]
    values = {c: row.get(c) for c in cols}
    values["details"] = json.dumps(values["details"], default=str)
    values["environment"] = settings.environment
    values["commit_sha"] = settings.commit_sha
    names = ", ".join(values)
    marks = ", ".join(f"%({k})s" for k in values)
    with psycopg.connect(libpq(url), autocommit=True) as c:
        c.execute(f"insert into ops_backup_runs ({names}) values ({marks})", values)  # noqa: S608 - fixed names


@dataclass
class BackupResult:
    path: Path
    manifest: dict[str, Any]


def _manifest_path(path: Path) -> Path:
    return path.with_name(path.name.removesuffix(SUFFIX) + ".manifest.json")


def list_backups(settings: Settings) -> list[Path]:
    d = Path(settings.backup_dir)
    return sorted(d.glob(f"*{SUFFIX}"), key=lambda p: p.name) if d.is_dir() else []


# ------------------------------------------------------------------ backup
def create_backup(settings: Settings | None = None) -> BackupResult:
    settings = settings or get_settings()
    started = datetime.now(UTC)
    if not settings.backup_database_url:
        raise BackupError("XV_BACKUP_DATABASE_URL is not set")
    key = key_from(settings)
    out_dir = Path(settings.backup_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, stat.S_IRWXU)  # owner only
    name = f"xplovoice-{started.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}{SUFFIX}"
    path = out_dir / name
    try:
        conninfo, env = _env_for(settings.backup_database_url)
        with psycopg.connect(libpq(settings.backup_database_url)) as c:
            c.execute("set transaction isolation level repeatable read, read only")
            snapshot = c.execute("select pg_export_snapshot()").fetchone()[0]  # type: ignore[index]
            with c.cursor() as cur:
                counts = _counts(cur)
                revision = _revision(cur)
            cmd = [_tool("pg_dump"), "--format=custom", f"--snapshot={snapshot}", "--no-password", "-d", conninfo]
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with (
                os.fdopen(fd, "wb") as f,
                subprocess.Popen(  # noqa: S603 - fixed tool, no shell
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
                ) as proc,
            ):
                assert proc.stdout is not None
                sha = encrypt_stream(proc.stdout, f, key)
                err = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
                proc.wait()
            if proc.returncode != 0:
                raise BackupError(f"pg_dump failed: {err.strip()[:500]}")
            c.rollback()
        manifest = {
            "format": "xplovoice-backup/1",
            "file": name,
            "created_at": started.isoformat(),
            "environment": settings.environment,
            "commit_sha": settings.commit_sha,
            "alembic_revision": revision,
            "sha256": sha,
            "encryption": "AES-256-GCM, 1 MiB chunks",
            "tables": counts,
        }
        mpath = _manifest_path(path)
        fd = os.open(mpath, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(manifest, f, indent=2, sort_keys=True)
    except Exception as e:
        path.unlink(missing_ok=True)
        record_run(settings, kind="backup", status="failed", started_at=started, error=str(e)[:500])
        raise
    record_run(
        settings,
        kind="backup",
        status="succeeded",
        started_at=started,
        file_name=name,
        size_bytes=path.stat().st_size,
        sha256=sha,
        alembic_revision=revision,
        tables_count=len(counts),
        rows_count=sum(counts.values()),
        details={"seconds": round((datetime.now(UTC) - started).total_seconds(), 2)},
    )
    return BackupResult(path, manifest)


def prune(settings: Settings | None = None, *, now: datetime | None = None) -> list[str]:
    """Deletes backups older than backup_keep_days, always keeping the newest backup_keep_min."""
    settings = settings or get_settings()
    now = now or datetime.now(UTC)
    files = list_backups(settings)
    keep = set(files[-settings.backup_keep_min :]) if settings.backup_keep_min else set()
    cutoff = now - timedelta(days=settings.backup_keep_days)
    removed = []
    for p in files:
        if p in keep:
            continue
        if datetime.fromtimestamp(p.stat().st_mtime, UTC) < cutoff:
            p.unlink(missing_ok=True)
            _manifest_path(p).unlink(missing_ok=True)
            removed.append(p.name)
    return removed


# ------------------------------------------------------------------ restore drill
@dataclass
class Check:
    key: str
    name: str
    passed: bool
    detail: str


@dataclass
class DrillResult:
    passed: bool
    file: str
    checks: list[Check] = field(default_factory=list)
    restore_seconds: float = 0.0


def verify_backup(path: Path | None = None, settings: Settings | None = None) -> DrillResult:
    settings = settings or get_settings()
    started = datetime.now(UTC)
    if not settings.restore_admin_url:
        raise BackupError("XV_RESTORE_ADMIN_URL is not set")
    if path is None:
        files = list_backups(settings)
        if not files:
            raise BackupError(f"No backups in {settings.backup_dir}")
        path = files[-1]
    mpath = _manifest_path(path)
    if not mpath.exists():
        raise BackupError(f"Manifest missing for {path.name}")
    manifest = json.loads(mpath.read_text())
    result = DrillResult(passed=False, file=path.name)
    scratch = f"xv_restore_drill_{uuid.uuid4().hex[:10]}"
    admin = make_url(settings.restore_admin_url)
    scratch_url = admin.set(database=scratch).render_as_string(hide_password=False)
    tmp = tempfile.mkdtemp(prefix="xv-restore-")  # created owner-only (0700)
    created = False
    try:
        dump = Path(tmp) / "restore.dump"
        with open(path, "rb") as src, open(dump, "wb") as dst:
            sha = decrypt_stream(src, dst, key_from(settings))
        result.checks.append(
            Check(
                "integrity",
                "Backup decrypts and matches its checksum",
                sha == manifest["sha256"],
                f"SHA-256 {sha[:12]}…" if sha == manifest["sha256"] else "Checksum differs from the manifest",
            )
        )
        with psycopg.connect(libpq(settings.restore_admin_url), autocommit=True) as c:
            c.execute(f'create database "{scratch}"')
            created = True
        conninfo, env = _env_for(scratch_url)
        t0 = time.perf_counter()
        proc = subprocess.run(  # noqa: S603 - fixed tool, no shell
            [_tool("pg_restore"), "--exit-on-error", "--no-password", "-d", conninfo, str(dump)],
            capture_output=True,
            env=env,
            check=False,
        )
        result.restore_seconds = round(time.perf_counter() - t0, 2)
        ok = proc.returncode == 0
        result.checks.append(
            Check(
                "restore",
                "pg_restore completes into a new database",
                ok,
                f"Restored in {result.restore_seconds} s."
                if ok
                else proc.stderr.decode(errors="replace").strip()[:300],
            )
        )
        if ok:
            with psycopg.connect(libpq(scratch_url)) as c, c.cursor() as cur:
                revision = _revision(cur)
                counts = _counts(cur)
            result.checks.append(
                Check(
                    "revision",
                    "Schema revision matches the backup",
                    revision == manifest["alembic_revision"],
                    f"{revision}" if revision == manifest["alembic_revision"] else f"{revision} != manifest",
                )
            )
            expected: dict[str, int] = manifest["tables"]
            diff = [t for t in sorted(set(expected) | set(counts)) if expected.get(t) != counts.get(t)]
            result.checks.append(
                Check(
                    "rows",
                    "Every table has the rows the backup recorded",
                    not diff,
                    f"{len(counts)} tables, {sum(counts.values())} rows."
                    if not diff
                    else "Differ: " + ", ".join(diff[:10]),
                )
            )
            eng = create_engine(scratch_url)
            try:
                with Session(eng) as s:
                    chain = audit.verify_chain(s)
                    rls = controls.rls_forced(s)
            finally:
                eng.dispose()
            result.checks.append(
                Check(
                    "audit_chain",
                    "Audit hash chain verifies end to end",
                    chain["ok"],
                    f"{chain['events']} events in {chain['chains']} chains."
                    if chain["ok"]
                    else f"{len(chain['breaks'])} breaks, first at event {chain['breaks'][0]['id']}",
                )
            )
            result.checks.append(Check("rls", "Row-level security is forced after restore", rls.passed, rls.detail))
        result.passed = all(c.passed for c in result.checks)
    except BackupError as e:
        result.checks.append(Check("integrity", "Backup decrypts and matches its checksum", False, str(e)))
        result.passed = False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if created:
            with psycopg.connect(libpq(settings.restore_admin_url), autocommit=True) as c:
                c.execute(f'drop database if exists "{scratch}" with (force)')
    record_run(
        settings,
        kind="restore_drill",
        status="succeeded" if result.passed else "failed",
        started_at=started,
        file_name=path.name,
        sha256=manifest.get("sha256"),
        alembic_revision=manifest.get("alembic_revision"),
        tables_count=len(manifest.get("tables", {})),
        rows_count=sum(manifest.get("tables", {}).values()),
        details={
            "restore_seconds": result.restore_seconds,
            "checks": [c.__dict__ for c in result.checks],
        },
        error=None if result.passed else "; ".join(c.detail for c in result.checks if not c.passed)[:500],
    )
    return result
