"""Passwords, login sessions, encryption of stored keys, and secret redaction."""

import base64
import hashlib
import hmac
import os
import re
import secrets
import time
from collections import defaultdict, deque
from functools import lru_cache
from typing import Deque, Dict, Iterable, Optional

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, Request
from sqlalchemy import delete, insert, select

from app.config import get_settings
from app.db import auth_sessions, data_dir, engine, now_ms, users

COOKIE = "sdlc_session"
SESSION_DAYS = 14


# ---- passwords -------------------------------------------------------------

def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    salt, digest = stored.split("$")
    got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024)
    return hmac.compare_digest(got.hex(), digest)


# Verified against when the email is unknown, so response time does not reveal who has an account.
@lru_cache()
def dummy_hash() -> str:
    return hash_password(secrets.token_hex(8))


# ---- login sessions --------------------------------------------------------

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    with engine().begin() as c:
        c.execute(delete(auth_sessions).where(auth_sessions.c.expires_at < now_ms()))
        c.execute(insert(auth_sessions).values(
            token_hash=_token_hash(token), user_id=user_id, expires_at=now_ms() + SESSION_DAYS * 86_400_000))
    return token


def end_session(token: str) -> None:
    with engine().begin() as c:
        c.execute(delete(auth_sessions).where(auth_sessions.c.token_hash == _token_hash(token)))


def current_user(request: Request) -> Dict[str, str]:
    """FastAPI dependency: the signed-in user, or 401."""
    token = request.cookies.get(COOKIE)
    if token:
        with engine().connect() as c:
            row = c.execute(
                select(users.c.id, users.c.email).join(auth_sessions, auth_sessions.c.user_id == users.c.id)
                .where(auth_sessions.c.token_hash == _token_hash(token), auth_sessions.c.expires_at > now_ms())
            ).first()
        if row:
            return {"id": row.id, "email": row.email}
    raise HTTPException(status_code=401, detail="Sign in to continue")


class RateLimiter:
    """Sliding window, per process. Enough to blunt password guessing on a single node."""

    def __init__(self, limit: int, window_s: int):
        self.limit, self.window = limit, window_s
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        now = time.monotonic()
        if len(self._hits) > 10_000:
            self._hits.clear()
        hits = self._hits[key]
        while hits and hits[0] < now - self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            raise HTTPException(status_code=429, detail="Too many attempts. Wait a few minutes and try again.")
        hits.append(now)


# ---- encryption of stored keys ---------------------------------------------

@lru_cache()
def _fernet() -> Fernet:
    settings = get_settings()
    secret = settings.app_secret_key
    if not secret:
        if settings.is_production:
            raise RuntimeError("APP_SECRET_KEY must be set in production")
        path = data_dir() / "secret.key"
        if not path.exists():
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(secrets.token_urlsafe(48))
        secret = path.read_text().strip()
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken:
        raise HTTPException(status_code=409, detail="This key was saved under a different APP_SECRET_KEY. Add it again.")


# ---- redaction -------------------------------------------------------------

_SECRET_PATTERNS = re.compile(
    r"sk-[A-Za-z0-9_\-]{16,}|gsk_[A-Za-z0-9]{20,}|xai-[A-Za-z0-9]{20,}|AIza[A-Za-z0-9_\-]{30,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_\-]{16,}"
    r"|AKIA[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9\-]{10,}|eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"
)


def redact_known(text: str, known: Iterable[Optional[str]]) -> str:
    for secret in known:
        if secret and len(secret) >= 8:
            text = text.replace(secret, "[redacted]")
    return text


def redact(text: str, known: Iterable[Optional[str]] = ()) -> str:
    """Remove the user's own secrets and anything shaped like a key."""
    return _SECRET_PATTERNS.sub("[redacted]", redact_known(text, known))
