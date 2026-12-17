"""Argon2id password hashing, opaque session token utilities, and login rate limiting."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta, timezone
import hashlib
import secrets
import threading
import time

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_HASHER = PasswordHasher(type=Type.ID)


def hash_password(password: str) -> str:
    """Hash a plaintext password with Argon2id."""
    if not isinstance(password, str) or len(password) < 4:
        raise ValueError("Password must be at least 4 characters.")
    return _HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify plaintext password against stored Argon2id hash in constant time."""
    if not password or not password_hash:
        return False
    try:
        return _HASHER.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def generate_session_token() -> tuple[str, str]:
    """Generate a high-entropy opaque bearer token and its SHA-256 digest."""
    raw_token = secrets.token_urlsafe(32)
    return raw_token, hash_token(raw_token)


def hash_token(raw_token: str) -> str:
    """Hash an opaque session token before DB lookup or storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def compute_session_expiry(ttl_seconds: int) -> str:
    """Return UTC ISO-8601 expiration timestamp."""
    return (datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)).isoformat()


def is_expired(iso_timestamp: str) -> bool:
    """Check whether an ISO-8601 timestamp is in the past."""
    try:
        dt = datetime.fromisoformat(iso_timestamp.replace("Z", "+00:00"))
    except ValueError:
        return True
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt <= datetime.now(timezone.utc)


class LoginRateLimiter:
    """Bounded in-memory sliding-window rate limiter for failed login attempts."""

    def __init__(self, *, max_attempts: int = 8, window_seconds: float = 60.0) -> None:
        self.max_attempts = max(1, int(max_attempts))
        self.window_seconds = float(window_seconds)
        self._lock = threading.Lock()
        self._attempts: dict[str, deque[float]] = {}

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self._attempts.get(key)
        if q is None:
            q = deque()
            self._attempts[key] = q
        cutoff = now - self.window_seconds
        while q and q[0] < cutoff:
            q.popleft()
        return q

    def check_allowed(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            q = self._prune(key, now)
            if len(q) >= self.max_attempts:
                retry_after = max(1, int(self.window_seconds - (now - q[0])))
                return False, retry_after
            return True, 0

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._prune(key, now)
            q.append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)


class WebSocketTicketStore:
    """Short-lived, single-use in-memory ticket store for browser WebSocket handshakes."""

    def __init__(self, *, ttl_seconds: float = 30.0) -> None:
        self.ttl_seconds = float(ttl_seconds)
        self._lock = threading.Lock()
        self._tickets: dict[str, tuple[str, float]] = {}

    def issue(self, raw_session_token: str) -> str:
        """Issue a single-use ticket mapped to a validated session token."""
        ticket = secrets.token_urlsafe(24)
        expires_at = time.monotonic() + self.ttl_seconds
        with self._lock:
            now = time.monotonic()
            expired = [k for k, (_, exp) in self._tickets.items() if exp <= now]
            for k in expired:
                self._tickets.pop(k, None)
            self._tickets[ticket] = (raw_session_token, expires_at)
        return ticket

    def consume(self, ticket: str | None) -> str | None:
        """Consume a ticket once; return underlying raw session token if unexpired."""
        if not ticket or not ticket.strip():
            return None
        with self._lock:
            entry = self._tickets.pop(ticket.strip(), None)
        if entry is None:
            return None
        raw_session_token, expires_at = entry
        if time.monotonic() > expires_at:
            return None
        return raw_session_token
