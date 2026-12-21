"""Authentication helpers: salted PBKDF2 passwords and signed HTTP-only session cookies."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Optional

from fastapi import Cookie, Depends, HTTPException, Request, Response, status
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

SESSION_COOKIE_NAME = "sm_session"
SESSION_MAX_AGE_SECONDS = 60 * 60 * 24 * 7  # 7 days
BASE_DIR = Path(__file__).resolve().parent.parent
_FAILED_LOGINS: dict[str, list[float]] = {}
_LOGIN_WINDOW_SECONDS = 300
_MAX_FAILED_ATTEMPTS = 15
_MAX_RATE_LIMIT_KEYS = 2000


def is_production() -> bool:
    """Return True when running with SM_ENV=production."""
    return os.environ.get("SM_ENV", "development").strip().lower() == "production"


def is_cookie_secure() -> bool:
    """Return True when session cookies should require HTTPS."""
    raw = os.environ.get("SM_COOKIE_SECURE", "").strip().lower()
    if raw in ("true", "1", "yes"):
        return True
    if raw in ("false", "0", "no"):
        return False
    return is_production()


def check_login_rate_limit(key: str) -> None:
    """Block repeated failed logins from the same client/email key."""
    now = time.monotonic()
    recent = [t for t in _FAILED_LOGINS.get(key, []) if now - t < _LOGIN_WINDOW_SECONDS]
    if recent:
        _FAILED_LOGINS[key] = recent
    else:
        _FAILED_LOGINS.pop(key, None)
    if len(recent) >= _MAX_FAILED_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please try again in 5 minutes.",
        )


def record_failed_login(key: str) -> None:
    """Record a failed login timestamp."""
    now = time.monotonic()
    if len(_FAILED_LOGINS) >= _MAX_RATE_LIMIT_KEYS:
        expired = [k for k, ts in _FAILED_LOGINS.items() if not ts or now - ts[-1] >= _LOGIN_WINDOW_SECONDS]
        for k in expired:
            _FAILED_LOGINS.pop(k, None)
        if len(_FAILED_LOGINS) >= _MAX_RATE_LIMIT_KEYS:
            _FAILED_LOGINS.pop(next(iter(_FAILED_LOGINS)), None)
    recent = [t for t in _FAILED_LOGINS.get(key, []) if now - t < _LOGIN_WINDOW_SECONDS]
    recent.append(now)
    _FAILED_LOGINS[key] = recent


def clear_failed_logins(key: str) -> None:
    """Reset failed login counter on successful authentication."""
    _FAILED_LOGINS.pop(key, None)


def _get_secret_key() -> str:
    env_key = os.environ.get("SM_SECRET_KEY", "").strip()
    if env_key:
        if is_production() and len(env_key) < 16:
            raise RuntimeError("SM_SECRET_KEY must be at least 16 characters in production (32+ recommended).")
        return env_key
    if is_production():
        raise RuntimeError("SM_SECRET_KEY environment variable must be set when SM_ENV=production.")
    for key_file in (BASE_DIR / ".secret_key", Path("/tmp/.sm_secret_key")):
        if key_file.exists():
            return key_file.read_text(encoding="utf-8").strip()
    new_key = secrets.token_urlsafe(48)
    for key_file in (BASE_DIR / ".secret_key", Path("/tmp/.sm_secret_key")):
        try:
            key_file.write_text(new_key, encoding="utf-8")
            return new_key
        except OSError:
            continue
    return new_key


def _get_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(_get_secret_key(), salt="student-mission-auth")


def hash_password(password: str) -> str:
    """Hash a plain-text password with a random salt using PBKDF2-HMAC-SHA256."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000).hex()
    return f"{salt}${digest}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plain-text password against stored salt$digest."""
    try:
        salt, expected_digest = stored_hash.split("$", 1)
    except ValueError:
        return False
    computed = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000).hex()
    return hmac.compare_digest(computed, expected_digest)


def create_session_token(user_id: int, role: str) -> str:
    """Serialize user id and role into a signed token."""
    return _get_serializer().dumps({"uid": user_id, "role": role})


def decode_session_token(token: str) -> Optional[dict]:
    """Decode and validate a signed session token."""
    try:
        data = _get_serializer().loads(token, max_age=SESSION_MAX_AGE_SECONDS)
        if isinstance(data, dict) and "uid" in data and "role" in data:
            return data
        return None
    except (BadSignature, SignatureExpired):
        return None


def set_session_cookie(response: Response, user_id: int, role: str) -> None:
    """Attach HTTP-only signed session cookie to response."""
    token = create_session_token(user_id, role)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=is_cookie_secure(),
    )


def clear_session_cookie(response: Response) -> None:
    """Clear authentication session cookie."""
    response.delete_cookie(key=SESSION_COOKIE_NAME, secure=is_cookie_secure(), samesite="lax")


def fetch_user_from_cookie(conn: sqlite3.Connection, session_token: Optional[str]) -> Optional[dict]:
    """Return active user record for a valid session cookie, or None."""
    if not session_token:
        return None
    payload = decode_session_token(session_token)
    if not payload:
        return None
    row = conn.execute(
        "SELECT id, name, email, phone, role, is_active, created_at FROM users WHERE id = ?",
        (payload["uid"],),
    ).fetchone()
    if not row or not row["is_active"]:
        return None
    return dict(row)
