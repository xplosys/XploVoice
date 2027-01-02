# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Operations command line (Phase 9). Run inside the API image or next to it:

python -m xplovoice_api.ops preflight [--json] [--before-migrations]
                                                  readiness checks; exit 1 if a blocking check fails
python -m xplovoice_api.ops backup                  encrypted backup into XV_BACKUP_DIR, then prune
python -m xplovoice_api.ops verify-backup [FILE]    restore drill of FILE (default: the newest backup)
python -m xplovoice_api.ops decrypt-backup FILE OUT  decrypt FILE to a pg_restore custom-format dump OUT
python -m xplovoice_api.ops smoke --api URL [--web URL] [--dev]
python -m xplovoice_api.ops gen-jwt-key             a new Ed25519 signing key (PEM) for XV_JWT_KEYS
python -m xplovoice_api.ops gen-backup-key          a new XV_BACKUP_KEY
"""

import argparse
import json
import sys
from pathlib import Path

from .core.config import get_settings
from .core.context import enable_platform_admin
from .core.db import session_scope
from .core.security import new_signing_key_pem
from .modules.m18_ops import backup, preflight, smoke


def _print(result: dict, as_json: bool, key: str = "status") -> None:
    if as_json:
        print(json.dumps(result, indent=2, default=str))
        return
    for r in result["results"]:
        mark = {"pass": "PASS", "warn": "WARN", "fail": "FAIL", True: "PASS", False: "FAIL"}[
            r.get(key, r.get("passed"))
        ]
        print(f"[{mark}] {r['name']}: {r['detail']}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m xplovoice_api.ops")
    sub = p.add_subparsers(dest="cmd", required=True)
    pf = sub.add_parser("preflight")
    pf.add_argument("--json", action="store_true")
    pf.add_argument(
        "--before-migrations",
        action="store_true",
        help="deploy check of a new release: a database behind it on the same migration chain passes",
    )
    sub.add_parser("backup")
    vb = sub.add_parser("verify-backup")
    vb.add_argument("file", nargs="?")
    db = sub.add_parser("decrypt-backup")
    db.add_argument("file")
    db.add_argument("out")
    sm = sub.add_parser("smoke")
    sm.add_argument("--api", required=True)
    sm.add_argument("--web")
    sm.add_argument("--dev", action="store_true", help="development target: skip HSTS, docs and JWKS checks")
    sm.add_argument("--json", action="store_true")
    sub.add_parser("gen-jwt-key")
    sub.add_parser("gen-backup-key")
    a = p.parse_args(argv)

    if a.cmd == "gen-jwt-key":
        print(new_signing_key_pem(), end="")
        return 0
    if a.cmd == "gen-backup-key":
        print(backup.new_backup_key())
        return 0
    if a.cmd == "preflight":
        with session_scope() as s:
            enable_platform_admin(s)
            result = preflight.run(s, before_migrations=a.before_migrations)
        _print(result, a.json)
        if not a.json:
            print(f"\n{result['blocking_failures']} blocking failure(s), {result['warnings']} warning(s).")
        return 0 if result["passed"] else 1
    if a.cmd == "backup":
        try:
            r = backup.create_backup()
        except backup.BackupError as e:
            print(f"Backup failed: {e}", file=sys.stderr)
            return 1
        removed = backup.prune()
        print(f"Backup written: {r.path} ({sum(r.manifest['tables'].values())} rows). Pruned {len(removed)}.")
        return 0
    if a.cmd == "verify-backup":
        try:
            d = backup.verify_backup(Path(a.file) if a.file else None)
        except backup.BackupError as e:
            print(f"Restore drill could not start: {e}", file=sys.stderr)
            return 1
        for c in d.checks:
            print(f"[{'PASS' if c.passed else 'FAIL'}] {c.name}: {c.detail}")
        print(f"\nRestore drill of {d.file}: {'passed' if d.passed else 'FAILED'} ({d.restore_seconds} s restore).")
        return 0 if d.passed else 1
    if a.cmd == "decrypt-backup":
        out = Path(a.out)
        if out.exists():
            print(f"{out} exists; refusing to overwrite it", file=sys.stderr)
            return 1
        try:
            with open(a.file, "rb") as src, open(out, "xb") as dst:
                digest = backup.decrypt_stream(src, dst, backup.key_from(get_settings()))
        except backup.BackupError as e:
            out.unlink(missing_ok=True)
            print(f"Decryption failed: {e}", file=sys.stderr)
            return 1
        out.chmod(0o600)
        print(f"Decrypted to {out} (sha256 {digest}, the same as in the manifest). Delete it once restored.")
        return 0
    if a.cmd == "smoke":
        result = smoke.run(a.api, a.web, production=not a.dev)
        _print(result, a.json, key="passed")
        return 0 if result["passed"] else 1
    return 2


if __name__ == "__main__":
    get_settings()
    sys.exit(main())
