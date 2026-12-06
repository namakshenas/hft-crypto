"""Single-user login: signed session cookie + per-IP login rate limit.

Token format (also verified by the Next.js middleware):
    base64url(json payload) "." base64url(HMAC-SHA256(SESSION_SECRET, payload part))
payload = {"u": username, "exp": unix seconds}
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import secrets
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

COOKIE_NAME = "arb_session"


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign_token(username: str, secret: str, hours: int, now: float | None = None) -> str:
    payload = {"u": username, "exp": int((now or time.time()) + hours * 3600)}
    body = _b64e(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()
    return f"{body}.{_b64e(sig)}"


def verify_token(token: str | None, secret: str, now: float | None = None) -> dict | None:
    if not token or token.count(".") != 1:
        return None
    body, sig = token.split(".")
    expected = _b64e(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(_b64d(body))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or int(payload.get("exp", 0)) < (now or time.time()):
        return None
    return payload


def check_credentials(username: str, password: str, want_user: str, want_password: str) -> bool:
    """Constant-time comparison of both fields (both are always compared)."""
    u = hmac.compare_digest(username.encode(), want_user.encode())
    p = hmac.compare_digest(password.encode(), want_password.encode())
    return u and p


def client_ip(request: Request) -> str:
    """Real client IP. X-Forwarded-For is trusted only from a private/loopback peer (our Next.js proxy),
    and only its right-most entry (the address the proxy itself saw)."""
    peer = request.client.host if request.client else "unknown"
    xff = request.headers.get("x-forwarded-for")
    if xff:
        try:
            if ipaddress.ip_address(peer).is_private or ipaddress.ip_address(peer).is_loopback:
                last = xff.split(",")[-1].strip()
                if last:
                    return last
        except ValueError:
            pass
    return peer


def is_https(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    return proto.split(",")[0].strip().lower() == "https"


class RateLimiter:
    """Sliding window: at most `limit` hits per `window` seconds per key."""

    def __init__(self, limit: int = 5, window: float = 60.0):
        self.limit, self.window = limit, window
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def hit(self, key: str, now: float | None = None) -> bool:
        now = now or time.monotonic()
        dq = self._hits[key]
        while dq and now - dq[0] > self.window:
            dq.popleft()
        if len(dq) >= self.limit:
            return False
        dq.append(now)
        if len(self._hits) > 10_000:   # don't grow forever
            for k in [k for k, v in self._hits.items() if not v]:
                del self._hits[k]
        return True


def random_secret() -> str:
    return secrets.token_urlsafe(48)


class SessionGuard:
    """FastAPI dependency: 401 unless the session cookie is valid."""

    def __init__(self, get_secret):
        self.get_secret = get_secret

    def __call__(self, request: Request) -> dict:
        payload = verify_token(request.cookies.get(COOKIE_NAME), self.get_secret())
        if payload is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        return payload
