# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Password hashing (Argon2id), token signing, secret encryption and hashing helpers."""

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet, MultiFernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .config import get_settings

_hasher = PasswordHasher()  # argon2-cffi defaults to Argon2id
# A fixed dummy hash so unknown-user logins cost the same time as known-user logins.
_DUMMY_HASH = _hasher.hash("xplovoice-timing-equalizer")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def token_hash(token: str) -> str:
    """Keyed hash for storing bearer secrets (refresh tokens, invitations). Never store the raw token."""
    key = get_settings().jwt_secret.encode()
    return hmac.new(key, token.encode(), hashlib.sha256).hexdigest()


def ip_hash(ip: str | None) -> str | None:
    if not ip:
        return None
    return hmac.new(get_settings().jwt_secret.encode(), ip.encode(), hashlib.sha256).hexdigest()[:32]


def _fernet() -> MultiFernet:
    """Configured keys first (the first one encrypts), then the key derived from the JWT secret so data written
    in development before keys were configured stays readable."""
    s = get_settings()
    derived = Fernet(base64.urlsafe_b64encode(hashlib.sha256(("enc:" + s.jwt_secret).encode()).digest()))
    return MultiFernet([*(Fernet(k) for k in s.encryption_keys), derived])


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_secret(value: str) -> str:
    return _fernet().decrypt(value.encode()).decode()


@dataclass(frozen=True)
class SigningKey:
    kid: str
    private: Ed25519PrivateKey
    public: Ed25519PublicKey


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def split_pems(blob: str) -> list[str]:
    marker = "-----BEGIN "
    return [marker + part.strip() for part in blob.split(marker) if part.strip()]


def load_signing_keys(blob: str) -> list[SigningKey]:
    """Ed25519 private keys in PEM, newest first. The key id is a hash of the public key, so it is stable and
    reveals nothing."""
    keys = []
    for pem in split_pems(blob):
        key = serialization.load_pem_private_key(pem.encode(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("XV_JWT_KEYS must hold Ed25519 private keys")
        raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        keys.append(SigningKey(hashlib.sha256(raw).hexdigest()[:16], key, key.public_key()))
    return keys


@lru_cache(maxsize=4)
def _keys_for(blob: str) -> tuple[SigningKey, ...]:
    return tuple(load_signing_keys(blob))


def signing_keys() -> tuple[SigningKey, ...]:
    return _keys_for(get_settings().jwt_keys)


def new_signing_key_pem() -> str:
    return (
        Ed25519PrivateKey.generate()
        .private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        .decode()
    )


def jwks() -> dict:
    """Public verification keys (RFC 8037 OKP). Empty in development when tokens are signed with HS256."""
    return {
        "keys": [
            {
                "kty": "OKP",
                "crv": "Ed25519",
                "use": "sig",
                "alg": "EdDSA",
                "kid": k.kid,
                "x": _b64url(k.public.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)),
            }
            for k in signing_keys()
        ]
    }


def issue_access_token(
    *, user_id: UUID, tenant_id: UUID, membership_id: UUID, session_id: UUID, mfa: bool
) -> tuple[str, datetime]:
    s = get_settings()
    now = datetime.now(UTC)
    exp = now + timedelta(minutes=s.access_token_minutes)
    payload = {
        "iss": s.jwt_issuer,
        "sub": str(user_id),
        "tid": str(tenant_id),
        "mid": str(membership_id),
        "sid": str(session_id),
        "amr": ["pwd", "otp"] if mfa else ["pwd"],
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "typ": "access",
    }
    keys = signing_keys()
    if keys:
        return jwt.encode(payload, keys[0].private, algorithm="EdDSA", headers={"kid": keys[0].kid}), exp
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256"), exp


def decode_access_token(token: str) -> dict:
    """With signing keys configured only EdDSA with a known key id is accepted, so neither an HS256 token made
    with the public key as its secret (algorithm confusion) nor an unsigned token gets through."""
    s = get_settings()
    keys = signing_keys()
    opts = {"require": ["exp", "iat", "sub", "tid", "sid"]}
    if keys:
        kid = jwt.get_unverified_header(token).get("kid")
        key = next((k for k in keys if k.kid == kid), None)
        if key is None:
            raise jwt.InvalidTokenError("unknown signing key")
        claims = jwt.decode(token, key.public, algorithms=["EdDSA"], issuer=s.jwt_issuer, options=opts)
    else:
        claims = jwt.decode(token, s.jwt_secret, algorithms=["HS256"], issuer=s.jwt_issuer, options=opts)
    if claims.get("typ") != "access":
        raise jwt.InvalidTokenError("wrong token type")
    return claims
