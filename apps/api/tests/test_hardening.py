# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Phase 9: production hardening. Security regression tests (token signing, forged tokens, every route's
authentication, size and rate limits, headers, CORS, production settings), the readiness checks, encrypted
backups with the restore drill, the audit chain check and the operations console. Synthetic data only."""

import base64
import io
import json
import os
import re
import time
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from xplovoice_api.core import audit
from xplovoice_api.core.config import Settings, get_settings, load_settings, validate
from xplovoice_api.core.db import session_scope
from xplovoice_api.core.security import load_signing_keys, new_signing_key_pem
from xplovoice_api.main import create_app
from xplovoice_api.modules.m18_ops import backup, preflight, smoke
from xplovoice_api.ops import main as ops_main

from .conftest import PASSWORD, auth, register
from .test_tenancy import _mfa_login

SUPERUSER_URL = os.environ.get(
    "XV_TEST_SUPERUSER_URL", "postgresql+psycopg://postgres:postgres-ci-only@localhost:5432/postgres"
)
BACKUP_URL = os.environ.get(
    "XV_TEST_BACKUP_URL", "postgresql+psycopg://xplovoice_backup:xplovoice_backup@localhost:5432/xplovoice"
)
REASON = "Phase 9 hardening test"


@pytest.fixture
def keys(monkeypatch):
    """Ed25519 signing on, as in staging and production."""
    pems = [new_signing_key_pem(), new_signing_key_pem()]
    monkeypatch.setattr(get_settings(), "jwt_keys", pems[0])
    return pems


@pytest.fixture
def admin(client, owner_engine):
    staff = register(client, org="Xplosys Ops")
    with owner_engine.begin() as c:
        c.execute(text("update users set is_platform_admin = true where email = :e"), {"e": staff["email"]})
    out = _mfa_login(client, staff)
    out["email"] = staff["email"]
    return out


@pytest.fixture
def superuser_engine():
    eng = create_engine(SUPERUSER_URL.rsplit("/", 1)[0] + "/xplovoice")
    yield eng
    eng.dispose()


@pytest.fixture
def backup_settings(tmp_path, monkeypatch):
    s = get_settings()
    for k, v in {
        "backup_database_url": BACKUP_URL,
        "backup_dir": str(tmp_path / "backups"),
        "backup_key": backup.new_backup_key(),
        "restore_admin_url": SUPERUSER_URL,
    }.items():
        monkeypatch.setattr(s, k, v)
    return s


def _claims(t) -> dict:
    return jwt.decode(t["access_token"], options={"verify_signature": False})


# ------------------------------------------------------------------ token signing
def test_access_tokens_are_signed_with_ed25519_and_published_in_jwks(client, keys):
    t = register(client)
    header = jwt.get_unverified_header(t["access_token"])
    assert header["alg"] == "EdDSA" and header["kid"]
    assert client.get("/v1/auth/me", headers=auth(t)).status_code == 200
    r = client.get("/.well-known/jwks.json")
    assert r.status_code == 200 and "max-age=300" in r.headers["cache-control"]
    (k,) = r.json()["keys"]
    assert k["kid"] == header["kid"] and k["kty"] == "OKP" and k["crv"] == "Ed25519" and "d" not in k
    # Anyone holding only the published key can verify the token.
    pub = jwt.PyJWK(k).key
    assert jwt.decode(t["access_token"], pub, algorithms=["EdDSA"], issuer=get_settings().jwt_issuer)["sub"]


def test_forged_tokens_are_refused(client, keys):
    t = register(client)
    claims = _claims(t)
    s = get_settings()
    (k,) = client.get("/.well-known/jwks.json").json()["keys"]
    public_raw = base64.urlsafe_b64decode(k["x"] + "==")
    signer = load_signing_keys(keys[0])[0]
    other = load_signing_keys(new_signing_key_pem())[0]
    forged = {
        "hs256 with the old shared secret": jwt.encode(claims, s.jwt_secret, algorithm="HS256"),
        "hs256 with the public key (algorithm confusion)": jwt.encode(claims, public_raw, algorithm="HS256"),
        "unsigned": jwt.encode(claims, None, algorithm="none"),
        "unknown key id": jwt.encode(claims, other.private, algorithm="EdDSA", headers={"kid": "0" * 16}),
        "right kid, wrong key": jwt.encode(claims, other.private, algorithm="EdDSA", headers={"kid": signer.kid}),
        "expired": jwt.encode(
            claims | {"exp": int(time.time()) - 5}, signer.private, algorithm="EdDSA", headers={"kid": signer.kid}
        ),
        "other issuer": jwt.encode(
            claims | {"iss": "https://evil.example"}, signer.private, algorithm="EdDSA", headers={"kid": signer.kid}
        ),
        "not an access token": jwt.encode(
            claims | {"typ": "refresh"}, signer.private, algorithm="EdDSA", headers={"kid": signer.kid}
        ),
        "other tenant id": jwt.encode(
            claims | {"tid": str(uuid.uuid4())}, signer.private, algorithm="EdDSA", headers={"kid": signer.kid}
        ),
    }
    head, body, sig = t["access_token"].split(".")
    payload = json.loads(base64.urlsafe_b64decode(body + "=="))
    payload["mid"] = str(uuid.uuid4())
    tampered = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    forged["payload changed after signing"] = f"{head}.{tampered}.{sig}"
    for name, tok in forged.items():
        r = client.get("/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 401, name


def test_signing_key_rotation(client, monkeypatch, keys):
    old_token = register(client)
    s = get_settings()
    monkeypatch.setattr(s, "jwt_keys", keys[1] + "\n" + keys[0])  # new key in front: it signs, both verify
    assert client.get("/v1/auth/me", headers=auth(old_token)).status_code == 200
    new = client.post("/v1/auth/login", json={"email": old_token["email"], "password": PASSWORD}).json()
    assert jwt.get_unverified_header(new["access_token"])["kid"] == load_signing_keys(keys[1])[0].kid
    assert len(client.get("/.well-known/jwks.json").json()["keys"]) == 2
    monkeypatch.setattr(s, "jwt_keys", keys[1])  # old key retired
    assert client.get("/v1/auth/me", headers=auth(old_token)).status_code == 401
    assert client.get("/v1/auth/me", headers=auth(new)).status_code == 200


# ------------------------------------------------------------------ every route
PUBLIC = {  # the only routes that work without a session
    ("POST", "/v1/auth/register"),
    ("POST", "/v1/auth/login"),
    ("POST", "/v1/auth/refresh"),
    ("POST", "/v1/invitations/accept-new"),
    ("GET", "/v1/reference/countries"),
}


def _routes(prefix: str):
    """Every documented route under `prefix`, with path parameters filled in."""
    for path, ops in create_app().openapi()["paths"].items():
        if path.startswith(prefix):
            for m in ops:
                yield m.upper(), path, re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)


def test_every_tenant_route_needs_a_valid_token(client):
    checked = 0
    for method, path, url in _routes("/v1/"):
        if (method, path) in PUBLIC or path.startswith("/v1/webhooks/"):
            continue
        for headers in ({}, {"Authorization": "Bearer not-a-token"}):
            r = client.request(method, url, headers=headers)
            assert r.status_code == 401, (method, path, r.status_code)
        checked += 1
    assert checked > 150  # the sweep really covered the API


def test_every_admin_route_refuses_tenant_users_and_records_it(client, owner_engine):
    t = register(client)
    checked = 0
    for method, path, url in _routes("/admin/"):
        assert client.request(method, url).status_code == 401, (method, path)
        r = client.request(method, url, headers=auth(t))
        assert r.status_code == 403, (method, path, r.status_code)
        checked += 1
    assert checked > 30
    with owner_engine.begin() as c:
        c.execute(text("select set_config('app.tenant_id', :t, true)"), {"t": t["tenant_id"]})
        denied = c.scalar(text("select count(*) from audit_log where action = 'admin.access' and result = 'denied'"))
    assert denied >= checked


def test_every_worker_route_needs_the_worker_key(client):
    from xplovoice_api.modules.m08_calls.internal import router as worker_router

    checked = 0
    for route in worker_router.routes:
        method, path = next(iter(route.methods - {"HEAD"})), route.path
        url = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)
        r = client.request(method, url, headers={"Authorization": "Bearer x"})
        assert r.status_code in (401, 403), (method, path, r.status_code)
        checked += 1
    assert checked > 5


def test_tenant_id_and_admin_flag_in_a_body_are_ignored(client, owner_engine):
    r = client.post(
        "/v1/auth/register",
        json={
            "email": "mass-assign@example.com",
            "password": PASSWORD,
            "display_name": "X",
            "organization_name": "Org",
            "country_code": "IN",
            "is_platform_admin": True,
            "tenant_id": str(uuid.uuid4()),
            "role": "owner",
        },
    )
    assert r.status_code == 201
    with owner_engine.begin() as c:
        assert c.scalar(text("select is_platform_admin from users where email = 'mass-assign@example.com'")) is False


def test_injection_payloads_are_plain_data(client, admin):
    victim = register(client, org="Victim Clinic")
    for q in ("' or 1=1 --", "%' union select null --", "\\'; drop table tenants; --"):
        r = client.get("/admin/v1/tenants", params={"q": q}, headers=auth(admin))
        assert r.status_code == 200 and r.json() == [], q
    assert client.get("/v1/auth/me", headers=auth(victim)).status_code == 200  # nothing was dropped


# ------------------------------------------------------------------ limits, headers, CORS
def test_oversized_requests_are_refused_before_they_are_read(client):
    big = b"{" + b" " * (get_settings().max_request_bytes + 10) + b"}"
    r = client.post("/v1/auth/login", content=big, headers={"Content-Type": "application/json"})
    assert r.status_code == 413 and r.json()["detail"]["code"] == "payload_too_large"

    def chunks():  # no Content-Length: counted as it streams
        for _ in range(12):
            yield b" " * (1024 * 1024)

    r = client.post("/v1/auth/login", content=chunks(), headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_per_address_rate_limit(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "api_rate_limit_per_minute", 5)
    codes = [client.get("/v1/reference/countries").status_code for _ in range(7)]
    assert codes[:5] == [200] * 5 and codes[5:] == [429, 429]
    assert client.get("/healthz").status_code == 200  # health checks are never limited


def test_security_headers_and_cors(client):
    r = client.get("/v1/reference/countries")
    for k, v in {
        "x-content-type-options": "nosniff",
        "x-frame-options": "DENY",
        "referrer-policy": "no-referrer",
        "cache-control": "no-store",
        "cross-origin-opener-policy": "same-origin",
    }.items():
        assert r.headers.get(k) == v, k
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert re.fullmatch(r"[0-9a-f-]{36}", r.headers["x-request-id"])
    pre = {"Access-Control-Request-Method": "POST"}
    bad = client.options("/v1/auth/login", headers={"Origin": "https://evil.example"} | pre)
    assert "access-control-allow-origin" not in bad.headers
    good = client.options("/v1/auth/login", headers={"Origin": "http://localhost:3000"} | pre)
    assert good.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "X-Worker-Key" not in good.headers.get("access-control-allow-headers", "")


def test_errors_do_not_leak_internals(client):
    r = client.get(f"/v1/calls/{uuid.uuid4()}", headers={"Authorization": "Bearer x"})
    assert r.json() == {"detail": {"code": "invalid_token", "message": "Invalid or expired token"}}
    r = client.post("/v1/auth/login", content=b"{not json", headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and "Traceback" not in r.text


# ------------------------------------------------------------------ production settings
def test_production_refuses_to_start_with_development_secrets():
    base = {"environment": "production"}
    with pytest.raises(RuntimeError, match="must be set outside development"):
        validate(Settings(**base, jwt_secret="dev-only-" + "x" * 30))
    good = base | {
        "jwt_secret": "x" * 40,
        "worker_key": "w" * 40,
        "livekit_api_secret": "l" * 40,
        "encryption_keys": ["k"],
    }
    with pytest.raises(RuntimeError, match="XV_JWT_KEYS"):
        validate(Settings(**good))
    assert validate(Settings(**good, jwt_keys=new_signing_key_pem())).environment == "production"


def test_secrets_can_come_from_files(tmp_path, monkeypatch):
    (tmp_path / "XV_WORKER_KEY").write_text("worker-key-from-a-secret-file")
    (tmp_path / "XV_JWT_KEYS").write_text(new_signing_key_pem())
    monkeypatch.delenv("XV_WORKER_KEY", raising=False)
    monkeypatch.setenv("XV_SECRETS_DIR", str(tmp_path))
    s = load_settings()
    assert s.worker_key == "worker-key-from-a-secret-file"
    assert len(load_signing_keys(s.jwt_keys)) == 1


def test_production_turns_off_api_docs(monkeypatch):
    monkeypatch.setattr(get_settings(), "environment", "production")
    with TestClient(create_app()) as c:
        assert c.get("/docs").status_code == 404 and c.get("/openapi.json").status_code == 404
        assert "max-age=63072000" in c.get("/healthz").headers["strict-transport-security"]


# ------------------------------------------------------------------ readiness checks
def _by_key(result: dict) -> dict:
    return {r["key"]: r for r in result["results"]}


def test_preflight_in_production_names_every_unsafe_setting():
    unsafe = get_settings().model_copy(update={"environment": "production"})
    with session_scope() as s:
        s.execute(text("select set_config('app.platform_admin', 'on', true)"))
        result = preflight.run(s, unsafe)
    checks = _by_key(result)
    assert result["passed"] is False
    for key in ("signing_keys", "secrets", "cors", "public_urls", "backups_configured", "recent_backup"):
        assert checks[key]["status"] == "fail", key
    assert "worker_key" in checks["secrets"]["detail"] and "encryption_keys" in checks["secrets"]["detail"]
    assert "http://localhost:3000" in checks["cors"]["detail"]
    # The database is sound: these pass in any environment.
    for key in ("runtime_role", "rls_forced", "append_only", "migrations", "audit_chain", "redis"):
        assert checks[key]["status"] == "pass", (key, checks[key]["detail"])
    # Non-blocking checks only warn.
    assert checks["malware_scanner"]["status"] == "warn" and checks["release"]["status"] == "warn"


def test_preflight_passes_configuration_checks_when_production_is_set_up(backup_settings):
    good = backup_settings.model_copy(
        update={
            "environment": "production",
            "jwt_keys": new_signing_key_pem(),
            "jwt_secret": "s" * 40,
            "worker_key": "w" * 40,
            "simulated_carrier_secret": "c" * 40,
            "test_payment_secret": "p" * 40,
            "livekit_api_key": "APIprod",
            "livekit_api_secret": "l" * 40,
            "encryption_keys": ["k"],
            "cors_origins": ["https://app.xplovoice.com"],
            "livekit_url": "wss://voice.xplovoice.com",
            "clamav_url": "tcp://clamav:3310",
            "commit_sha": "abc1234",
        }
    )
    with session_scope() as s:
        s.execute(text("select set_config('app.platform_admin', 'on', true)"))
        checks = _by_key(preflight.run(s, good))
    failing = {k: v["detail"] for k, v in checks.items() if v["status"] != "pass"}
    assert set(failing) == {"recent_backup"}, failing  # no backup has run in this test database


def test_preflight_command_line(capsys):
    assert ops_main(["preflight"]) == 0  # development defaults only warn in test
    out = capsys.readouterr().out
    assert "[PASS] Row-level security is forced on every tenant table" in out and "0 blocking failure(s)" in out
    assert ops_main(["gen-jwt-key"]) == 0 and "BEGIN PRIVATE KEY" in capsys.readouterr().out


# ------------------------------------------------------------------ audit chain
def test_audit_chain_verifies_and_detects_tampering(client, admin, superuser_engine):
    register(client, org="Chain Clinic")
    r = client.post("/admin/v1/ops/audit-chain/verify", headers=auth(admin), json={"reason": REASON})
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["chains"] >= 2
    with superuser_engine.begin() as c:  # only a database superuser could do this
        victim = c.scalar(text("select id from audit_log where tenant_id is not null order by id limit 1"))
        c.execute(text("update audit_log set action = 'auth.nothing_happened' where id = :i"), {"i": victim})
    body = client.post("/admin/v1/ops/audit-chain/verify", headers=auth(admin), json={"reason": REASON}).json()
    assert body["ok"] is False and body["breaks"][0] == {
        "id": victim,
        "chain": body["breaks"][0]["chain"],
        "problem": "content",
    }
    with superuser_engine.begin() as c:  # removing an event breaks the next one's link
        c.execute(text("delete from audit_log where id = :i"), {"i": victim})
    body = client.post("/admin/v1/ops/audit-chain/verify", headers=auth(admin), json={"reason": REASON}).json()
    assert body["ok"] is False and body["breaks"][0]["problem"] == "link"


def test_audit_chain_check_matches_how_events_are_written(owner_engine):
    with session_scope() as s:
        s.execute(text("select set_config('app.platform_admin', 'on', true)"))
        audit.record(
            s,
            action="test.event",
            result="success",
            tenant_id=None,
            metadata={"n": 1, "when": datetime(2026, 1, 1, tzinfo=UTC), "id": uuid.uuid4(), "password": "x"},
        )
        assert audit.verify_chain(s)["ok"] is True


# ------------------------------------------------------------------ backups and restore drill
def test_encrypted_backup_and_restore_drill(client, admin, backup_settings):
    t = register(client, org="Backup Clinic", email="backup-owner@example.com")
    r = backup.create_backup(backup_settings)
    raw = r.path.read_bytes()
    assert raw.startswith(backup.MAGIC) and b"PGDMP" not in raw and b"backup-owner@example.com" not in raw
    assert oct(r.path.stat().st_mode)[-3:] == "600"
    m = r.manifest
    assert m["alembic_revision"] == "0016_audit_chain_head"
    assert m["tables"]["tenants"] >= 2 and len(m["sha256"]) == 64
    assert "backup-owner" not in json.dumps(m)  # the manifest holds counts, never data

    drill = backup.verify_backup(r.path, backup_settings)
    assert drill.passed, [c for c in drill.checks if not c.passed]
    assert {c.key for c in drill.checks} == {"integrity", "restore", "revision", "rows", "audit_chain", "rls"}

    runs = client.get("/admin/v1/ops/backups", headers=auth(admin)).json()
    assert [x["kind"] for x in runs[:2]] == ["restore_drill", "backup"]
    assert all(x["status"] == "succeeded" for x in runs[:2])
    assert runs[0]["details"]["restore_seconds"] >= 0 and len(runs[0]["details"]["checks"]) == 6
    ov = client.get("/admin/v1/ops/overview", headers=auth(admin)).json()
    assert ov["last_backup"]["file_name"] == r.path.name and ov["last_drill"]["status"] == "succeeded"
    metrics = client.get("/metrics").text
    assert 'xv_backup_last_success_timestamp_seconds{kind="backup"}' in metrics
    assert 'xv_backup_last_success_timestamp_seconds{kind="restore_drill"}' in metrics
    # The tenant still works, and the scratch database is gone.
    assert client.get("/v1/auth/me", headers=auth(t)).status_code == 200
    with create_engine(SUPERUSER_URL).connect() as c:
        assert c.scalar(text("select count(*) from pg_database where datname like 'xv_restore_drill_%'")) == 0
    # The readiness check now sees a recent backup and drill.
    with session_scope() as s:
        s.execute(text("select set_config('app.platform_admin', 'on', true)"))
        assert _by_key(preflight.run(s, backup_settings))["recent_backup"]["status"] == "pass"


def test_altered_truncated_or_wrongly_keyed_backups_fail_the_drill(client, admin, backup_settings, monkeypatch):
    register(client)
    r = backup.create_backup(backup_settings)
    data = bytearray(r.path.read_bytes())
    data[len(data) // 2] ^= 0x01
    r.path.write_bytes(bytes(data))
    drill = backup.verify_backup(r.path, backup_settings)
    assert not drill.passed and "altered" in drill.checks[-1].detail

    r2 = backup.create_backup(backup_settings)
    r2.path.write_bytes(r2.path.read_bytes()[:-100])
    assert not backup.verify_backup(r2.path, backup_settings).passed

    r3 = backup.create_backup(backup_settings)
    monkeypatch.setattr(backup_settings, "backup_key", backup.new_backup_key())
    assert not backup.verify_backup(r3.path, backup_settings).passed
    failed = [x for x in client.get("/admin/v1/ops/backups", headers=auth(admin)).json() if x["status"] == "failed"]
    assert len(failed) == 3 and all(x["kind"] == "restore_drill" and x["error"] for x in failed)


def test_decrypt_backup_command_gives_a_dump_pg_restore_reads(backup_settings, monkeypatch, tmp_path, capsys):
    import xplovoice_api.ops as ops_cli

    r = backup.create_backup(backup_settings)
    monkeypatch.setattr(ops_cli, "get_settings", lambda: backup_settings)
    out = tmp_path / "restore.dump"
    assert ops_main(["decrypt-backup", str(r.path), str(out)]) == 0
    assert r.manifest["sha256"] in capsys.readouterr().out
    assert out.read_bytes().startswith(b"PGDMP") and oct(out.stat().st_mode)[-3:] == "600"
    assert ops_main(["decrypt-backup", str(r.path), str(out)]) == 1  # never overwrites
    monkeypatch.setattr(backup_settings, "backup_key", backup.new_backup_key())
    assert ops_main(["decrypt-backup", str(r.path), str(tmp_path / "x.dump")]) == 1
    assert not (tmp_path / "x.dump").exists()


def test_backup_chunks_cannot_be_reordered_or_dropped(monkeypatch):
    monkeypatch.setattr(backup, "CHUNK", 16)
    key = os.urandom(32)
    plain = bytes(range(256)) * 3
    enc = io.BytesIO()
    sha = backup.encrypt_stream(io.BytesIO(plain), enc, key)
    out = io.BytesIO()
    assert backup.decrypt_stream(io.BytesIO(enc.getvalue()), out, key) == sha and out.getvalue() == plain
    blob = enc.getvalue()
    head, body = blob[: len(backup.MAGIC) + 8], blob[len(backup.MAGIC) + 8 :]
    size = 4 + 16 + 16  # length, 16 bytes of data, GCM tag
    chunks = [body[i : i + size] for i in range(0, len(body), size)]
    for bad in (head + chunks[1] + chunks[0] + b"".join(chunks[2:]), head + b"".join(chunks[:-1])):
        with pytest.raises(backup.BackupError):
            backup.decrypt_stream(io.BytesIO(bad), io.BytesIO(), key)


def test_backup_retention_keeps_the_newest(backup_settings, monkeypatch):
    d = backup_settings.backup_dir
    os.makedirs(d, exist_ok=True)
    now = datetime.now(UTC)
    for i in range(10):
        p = os.path.join(d, f"xplovoice-2026010{i}T000000Z-aaaaaa{backup.SUFFIX}")
        open(p, "wb").close()
        old = (now - timedelta(days=30 - i)).timestamp()
        os.utime(p, (old, old))
    monkeypatch.setattr(backup_settings, "backup_keep_min", 3)
    removed = backup.prune(backup_settings)
    assert len(removed) == 7 and len(backup.list_backups(backup_settings)) == 3


def test_backup_needs_its_settings(monkeypatch):
    with pytest.raises(backup.BackupError, match="XV_BACKUP_DATABASE_URL"):
        backup.create_backup(get_settings().model_copy(update={"backup_database_url": None}))


# ------------------------------------------------------------------ operations console and smoke test
def test_operations_console_is_platform_admin_only_and_audited(client, admin, owner_engine):
    t = register(client)
    assert client.get("/admin/v1/ops/overview", headers=auth(t)).status_code == 403
    ov = client.get("/admin/v1/ops/overview", headers=auth(admin)).json()
    assert ov["environment"] == "test" and ov["signing"].startswith("HS256") and ov["voice_latency_target_ms"] == 1500
    assert client.post("/admin/v1/ops/readiness/run", headers=auth(admin), json={"reason": "x"}).status_code == 422
    run = client.post("/admin/v1/ops/readiness/run", headers=auth(admin), json={"reason": REASON}).json()
    assert run["passed"] is True and run["environment"] == "test" and len(run["results"]) >= 14
    assert client.get("/admin/v1/ops/readiness", headers=auth(admin)).json()[0]["id"] == run["id"]
    assert client.get("/admin/v1/ops/overview", headers=auth(admin)).json()["latest_check"]["id"] == run["id"]
    with owner_engine.begin() as c:
        c.execute(text("select set_config('app.platform_admin', 'on', true)"))
        actions = set(c.scalars(text("select action from audit_log where tenant_id is null")))
    app_engine = create_engine(os.environ["XV_DATABASE_URL"])
    with app_engine.connect() as c, pytest.raises(Exception, match="permission denied"):
        c.execute(text("update ops_check_runs set passed = false"))
    app_engine.dispose()
    assert {"admin.ops_viewed", "admin.readiness_run"} <= actions


def test_ops_tables_are_invisible_without_the_platform_flag(client, admin, owner_engine):
    client.post("/admin/v1/ops/readiness/run", headers=auth(admin), json={"reason": REASON})
    app_engine = create_engine(os.environ["XV_DATABASE_URL"])
    with app_engine.begin() as c:
        assert c.scalar(text("select count(*) from ops_check_runs")) == 0
        with pytest.raises(Exception, match="row-level security|permission denied"):
            c.execute(
                text(
                    "insert into ops_check_runs (passed, results, environment, reason) "
                    "values (true, '[]', 'x', 'xxxxx')"
                )
            )
    app_engine.dispose()


def test_smoke_test_against_the_app(client):
    with TestClient(create_app(), base_url="http://api") as http:
        result = smoke.run("http://api", production=False, http=http)
    failing = {r["key"]: r["detail"] for r in result["results"] if not r["passed"]}
    # /metrics answers inside the network; in production the reverse proxy blocks it (infra/caddy/Caddyfile).
    assert set(failing) == {"metrics_private"}, failing


# ------------------------------------------------------------------ audit chain: failed sign-ins, reviewed breaks
def _platform_events(c) -> list:
    return c.execute(text("select id, prev_hash, event_hash from audit_log where tenant_id is null order by id")).all()


def test_failed_sign_ins_link_to_the_platform_chain_they_cannot_read(client, superuser_engine):
    """A failed sign-in has no user, so RLS hides the platform chain from it; it must still link to the chain head
    (migration 0016), or every failed sign-in after the first would break the chain."""
    for _ in range(3):
        r = client.post("/v1/auth/login", json={"email": "nobody@example.com", "password": "Wrong-Passw0rd!"})
        assert r.status_code == 401
    with superuser_engine.begin() as c:
        rows = _platform_events(c)
    assert len(rows) >= 3
    assert rows[0].prev_hash is None
    for before, after in zip(rows, rows[1:], strict=False):
        assert after.prev_hash == before.event_hash
    with session_scope() as s:
        s.execute(text("select set_config('app.platform_admin', 'on', true)"))
        assert audit.verify_chain(s)["ok"] is True


def test_chain_head_lookup_does_not_reveal_another_organisation(client):
    register(client, org="Head Clinic A")
    register(client, org="Head Clinic B")
    with session_scope() as s:
        s.execute(text("select set_config('app.platform_admin', 'on', true)"))
        ids = s.execute(text("select distinct tenant_id from audit_log where tenant_id is not null")).scalars().all()
    assert len(ids) >= 2
    with session_scope(tenant_id=ids[0]) as s:
        assert s.scalar(text("select audit_chain_head(cast(:t as uuid))"), {"t": ids[0]}) is not None
        assert s.scalar(text("select audit_chain_head(cast(:t as uuid))"), {"t": ids[1]}) is None


def test_only_the_pinned_reviewed_break_is_accepted(client, superuser_engine, monkeypatch):
    shipped = audit.ACCEPTED_BREAKS
    assert [(a["id"], a["chain"], a["problem"]) for a in shipped] == [(13, "platform", "link")]
    assert shipped[0]["event_hash"] == "f2e6ec473c88dadad8185ec4b9d31bbd2fde9c23012ddba7acf5aedaf6921b8f"

    for _ in range(2):
        client.post("/v1/auth/login", json={"email": "nobody@example.com", "password": "Wrong-Passw0rd!"})
    with superuser_engine.begin() as c:  # recreate the production break: a platform event with no link
        victim = _platform_events(c)[-1]
        c.execute(text("update audit_log set prev_hash = null where id = :i"), {"i": victim.id})
        # its stored hash was computed with the old link, so recompute it the way the unlinked event was written
        row = c.execute(text("select * from audit_log where id = :i"), {"i": victim.id}).mappings().one()
        h = audit.event_hash(
            tenant_id=None,
            actor_user_id=row["actor_user_id"],
            actor_kind=row["actor_kind"],
            action=row["action"],
            resource_type=row["resource_type"],
            resource_id=row["resource_id"],
            result=row["result"],
            reason=row["reason"],
            meta=row["metadata"] or {},
            prev=None,
        )
        c.execute(text("update audit_log set event_hash = :h where id = :i"), {"h": h, "i": victim.id})

    def verify():
        with session_scope() as s:
            s.execute(text("select set_config('app.platform_admin', 'on', true)"))
            return audit.verify_chain(s)

    r = verify()
    assert r["ok"] is False and r["breaks"][0] == {"id": victim.id, "chain": "platform", "problem": "link"}

    pin = {"id": victim.id, "chain": "platform", "problem": "link", "event_hash": h}
    monkeypatch.setattr(audit, "ACCEPTED_BREAKS", (pin,))
    r = verify()
    assert r["ok"] is True and r["accepted"] == [{"id": victim.id, "chain": "platform", "problem": "link"}]

    # The same id with any other stored hash is not the reviewed event.
    monkeypatch.setattr(audit, "ACCEPTED_BREAKS", ({**pin, "event_hash": "0" * 64},))
    assert verify()["ok"] is False

    # A new break anywhere else still fails, even with the reviewed one accepted.
    monkeypatch.setattr(audit, "ACCEPTED_BREAKS", (pin,))
    client.post("/v1/auth/login", json={"email": "nobody@example.com", "password": "Wrong-Passw0rd!"})
    with superuser_engine.begin() as c:
        newest = _platform_events(c)[-1]
        c.execute(text("update audit_log set action = 'auth.nothing_happened' where id = :i"), {"i": newest.id})
    r = verify()
    assert r["ok"] is False and r["breaks"] == [{"id": newest.id, "chain": "platform", "problem": "content"}]
    assert r["accepted"] == [{"id": victim.id, "chain": "platform", "problem": "link"}]


# ------------------------------------------------------------------ deploy check: migrations behind the release
def test_migration_check_before_a_deploy_accepts_only_a_database_behind_on_the_chain(owner_engine):
    chain = preflight.migration_chain()
    head, previous = chain[-1], chain[-3]
    s = get_settings()

    def check(version, **kw):
        with owner_engine.connect() as conn:
            trans = conn.begin()
            try:
                conn.execute(text("update alembic_version set version_num = :v"), {"v": version})
                from sqlalchemy.orm import Session

                return preflight.migrations_at_head(Session(bind=conn), s, **kw)
            finally:
                trans.rollback()

    assert check(head).status == "pass" and check(head, before_migrations=True).status == "pass"
    behind = check(previous, before_migrations=True)
    assert behind.status == "pass" and "applies 2 migration(s)" in behind.detail
    # Failures only warn outside staging and production (see _ok), so assert "not a pass" rather than "fail".
    assert check(previous).status != "pass"  # after migrating, only the exact head passes
    assert check("9999_from_a_newer_release", before_migrations=True).status != "pass"  # ahead or off-chain


def test_deploy_runs_the_checks_before_and_after_migrating():
    import pathlib

    script = (pathlib.Path(__file__).parents[3] / "infra/deploy/deploy.sh").read_text()
    before = script.index("ops preflight --before-migrations")
    migrate = script.index("wait migrate", before)
    after = script.index("ops preflight ||", migrate)
    restart = script.index('up -d --no-deps "${SERVICES[@]}"', after)
    assert before < migrate < after < restart


def test_deploy_does_not_hold_the_app_while_the_voice_worker_drains():
    """The old voice worker may take its 15-minute grace period to stop. Restarting it with api and web made Compose
    leave the new app stopped meanwhile (a 10-minute outage), so it restarts on its own after the API is ready."""
    import pathlib
    import re

    script = (pathlib.Path(__file__).parents[3] / "infra/deploy/deploy.sh").read_text()
    services = re.search(r"^SERVICES=\((.*)\)$", script, re.M)
    assert services and "voice-worker" not in services.group(1).split() and "api" in services.group(1).split()
    ready = script.index("== Waiting for the API")
    worker = script.index("up -d --no-deps voice-worker", ready)
    assert ready < worker < script.index("== Smoke test")


def test_caddy_reaches_this_stacks_livekit_and_keeps_server_only_sites():
    """Caddy shared a network with another stack whose LiveKit also answered to "livekit", so browser calls went to
    the wrong server (401 invalid API key). Server-only sites live outside git so deploys cannot drop them."""
    import pathlib

    root = pathlib.Path(__file__).parents[3]
    caddyfile = (root / "infra/caddy/Caddyfile").read_text()
    compose = (root / "infra/compose/docker-compose.prod.yml").read_text()
    assert "reverse_proxy xplovoice-livekit:7880" in caddyfile and "reverse_proxy livekit:" not in caddyfile
    assert "aliases: [xplovoice-livekit]" in compose
    assert "import /etc/caddy/sites/*.caddy" in caddyfile
    assert "../caddy/sites:/etc/caddy/sites:ro" in compose
    gitignore = (root / ".gitignore").read_text()
    assert "infra/caddy/sites/*.caddy" in gitignore and "infra/compose/docker-compose.local.yml" in gitignore
    assert "docker-compose.local.yml" in (root / "infra/deploy/deploy.sh").read_text()


def test_the_sip_bridge_is_optional_and_shares_livekits_redis():
    """Phone calls need LiveKit's SIP bridge. It starts only where a server has its configuration, so a fresh
    install without a carrier trunk deploys unchanged; the bridge and LiveKit must use the same Redis."""
    import pathlib

    import yaml

    root = pathlib.Path(__file__).parents[3]
    compose = yaml.safe_load((root / "infra/compose/docker-compose.prod.yml").read_text())
    sip = compose["services"]["sip"]
    assert sip["profiles"] == ["sip"] and sip["image"].startswith("livekit/sip:v")
    assert "../env/sip.${XV_DEPLOY_ENV:-production}.yaml:/sip/config.yaml:ro" in sip["volumes"]
    deploy = (root / "infra/deploy/deploy.sh").read_text()
    assert 'if [[ -f "$ROOT/infra/env/sip.$ENV_NAME.yaml" ]]' in deploy and "--profile sip" in deploy
    example = yaml.safe_load((root / "infra/env/sip.production.yaml.example").read_text())
    assert example["ws_url"] == "ws://xplovoice-livekit:7880" and example["redis"] == {"address": "redis:6379", "db": 2}
    assert "infra/env/sip.*.yaml" in (root / ".gitignore").read_text()
