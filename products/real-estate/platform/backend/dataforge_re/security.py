"""Passwords (scrypt), session JWTs, TOTP MFA, API keys, encryption helpers and a rate limiter."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets
import struct
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import jwt

from .settings import get_settings, is_production

log = logging.getLogger(__name__)
_warned = False


def secret_key() -> bytes:
    global _warned
    k = get_settings().secret_key
    if not k:
        if is_production():
            raise RuntimeError("DFRE_SECRET_KEY must be set in production")
        if not _warned:
            log.warning("DFRE_SECRET_KEY not set - using an insecure development key")
            _warned = True
        k = "dfre-dev-insecure-key-" + get_settings().database_url
    return k.encode()


def derive(purpose: str) -> bytes:
    return hmac.new(secret_key(), purpose.encode(), hashlib.sha256).digest()


# ------------------------------------------------------------------ passwords
_N, _R, _P = 2**14, 8, 1


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(pw: str, stored: Optional[str]) -> bool:
    if not stored:
        return False
    try:
        _, n, r, p, salt, dk = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(got, base64.b64decode(dk))
    except Exception:
        return False


COMMON = {"password", "password1", "12345678", "123456789", "qwerty123", "letmein", "welcome1", "admin123", "iloveyou"}


def password_problems(pw: str, email: str = "") -> list[str]:
    s = get_settings()
    out = []
    if len(pw) < s.password_min_length:
        out.append(f"at least {s.password_min_length} characters")
    if pw.lower() in COMMON or (email and email.split("@")[0].lower() in pw.lower() and len(email.split("@")[0]) > 3):
        out.append("not a common password or your email name")
    classes = sum(bool(any(f(c) for c in pw)) for f in (str.islower, str.isupper, str.isdigit, lambda c: not c.isalnum()))
    if classes < 3:
        out.append("a mix of at least three of: lowercase, uppercase, numbers, symbols")
    return out


# ------------------------------------------------------------------ tokens
def random_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def sha256(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def new_api_key() -> tuple[str, str, str]:
    """returns (full_key, prefix, hash). Only the hash is stored."""
    prefix = "dfre_" + secrets.token_hex(4)
    full = f"{prefix}_{secrets.token_urlsafe(32)}"
    return full, prefix, sha256(full)


def issue_session(user_id: str, org_id: Optional[str], mfa: bool = False, hours: Optional[int] = None) -> str:
    now = datetime.now(timezone.utc)
    payload = {"sub": user_id, "org": org_id, "mfa": mfa, "iat": int(now.timestamp()),
               "exp": int((now + timedelta(hours=hours or get_settings().session_hours)).timestamp()), "jti": secrets.token_hex(8)}
    return jwt.encode(payload, derive("session"), algorithm="HS256")


def read_session(token: str) -> Optional[dict[str, Any]]:
    try:
        return jwt.decode(token, derive("session"), algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


def sign_state(data: dict[str, Any], minutes: int = 10) -> str:
    data = dict(data, exp=int(time.time()) + minutes * 60)
    return jwt.encode(data, derive("state"), algorithm="HS256")


def read_state(token: str) -> Optional[dict[str, Any]]:
    try:
        return jwt.decode(token, derive("state"), algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


# ------------------------------------------------------------------ symmetric encryption (MFA secrets, vault)
def fernet(purpose: str = "general"):
    from cryptography.fernet import Fernet

    s = get_settings()
    if purpose == "vault" and s.vault_key:
        return Fernet(s.vault_key.encode())
    return Fernet(base64.urlsafe_b64encode(derive("fernet:" + purpose)))


def encrypt(text: str, purpose: str = "general") -> str:
    return fernet(purpose).encrypt(text.encode()).decode()


def decrypt(token: str, purpose: str = "general") -> str:
    return fernet(purpose).decrypt(token.encode()).decode()


# ------------------------------------------------------------------ TOTP (RFC 6238)
def new_totp_secret() -> str:
    return base64.b32encode(os.urandom(20)).decode().rstrip("=")


def totp(secret: str, at: Optional[float] = None, step: int = 30, digits: int = 6) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    counter = int((at or time.time()) // step)
    h = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    code = (struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def verify_totp(secret: str, code: str, window: int = 1) -> bool:
    code = (code or "").strip().replace(" ", "")
    now = time.time()
    return any(hmac.compare_digest(totp(secret, now + i * 30), code) for i in range(-window, window + 1))


def totp_uri(secret: str, email: str, issuer: str) -> str:
    from urllib.parse import quote

    return f"otpauth://totp/{quote(issuer)}:{quote(email)}?secret={secret}&issuer={quote(issuer)}&digits=6&period=30"


# ------------------------------------------------------------------ rate limiting (per process; use a shared store for many replicas)
class RateLimiter:
    def __init__(self):
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_s: int) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= now - window_s:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def reset(self, key: str):
        with self._lock:
            self._hits.pop(key, None)


limiter = RateLimiter()
