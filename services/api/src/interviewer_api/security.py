"""Tokens, the session cookie, the Origin check and the client IP (decisions.md Q15).

* Magic-link, invite and session tokens are 256-bit random strings. Only their
  SHA-256 is stored, so a database leak doesn't hand out working links or logins.
* The session cookie is httpOnly (page scripts can't read it) and SameSite=Lax (T1).
* State-changing requests must carry an ``Origin`` header naming our website (T2).
  Browsers always send it on POST/PUT/PATCH/DELETE, and another site can't fake it,
  which blocks cross-site request forgery.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import secrets

from fastapi import HTTPException, Request, Response

from interviewer_api.settings import ApiSettings

TOKEN_BYTES = 32
MAGIC_LINK_TTL = dt.timedelta(minutes=15)  # D11
INVITE_TTL = dt.timedelta(days=7)  # T5
SESSION_IDLE = dt.timedelta(days=7)  # D11
SESSION_MAX = dt.timedelta(days=30)  # D11
SESSION_TOUCH_EVERY = dt.timedelta(minutes=5)
"""``last_seen_at`` is updated at most this often, to avoid a write per request."""

MAGIC_LINKS_PER_EMAIL_PER_HOUR = 5  # T4
MAGIC_LINKS_PER_IP_PER_HOUR = 20  # T4

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def new_token() -> tuple[str, bytes]:
    """A fresh token and the hash to store."""
    token = secrets.token_urlsafe(TOKEN_BYTES)
    return token, hash_token(token)


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


def cookie_name(settings: ApiSettings) -> str:
    # The __Host- prefix makes browsers insist on Secure, Path=/ and no Domain.
    return "__Host-iv_session" if settings.secure_cookies else "iv_session"


def set_session_cookie(response: Response, settings: ApiSettings, token: str) -> None:
    response.set_cookie(
        cookie_name(settings),
        token,
        max_age=int(SESSION_MAX.total_seconds()),
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response, settings: ApiSettings) -> None:
    response.delete_cookie(
        cookie_name(settings),
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        path="/",
    )


def require_trusted_origin(request: Request) -> None:
    """Router dependency: refuse state-changing requests from other websites (T2)."""
    if request.method not in UNSAFE_METHODS:
        return
    settings: ApiSettings = request.app.state.settings
    origin = request.headers.get("origin")
    if origin is None or origin.rstrip("/") not in settings.allowed_origins:
        raise HTTPException(
            status_code=403,
            detail={"code": "bad_origin", "message": "Request did not come from our website."},
        )


def _valid_ip(value: str | None) -> str | None:
    """Normalised IP text, or None. ``::ffff:127.0.0.1`` (IPv4 written as IPv6) -> ``127.0.0.1``."""
    if not value:
        return None
    try:
        ip = ipaddress.ip_address(value.strip())
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return str(ip.ipv4_mapped)
    return str(ip)


def client_ip(request: Request) -> str | None:
    """The browser's IP address.

    The direct peer is normally the Next.js server. Only when that peer is
    trusted do we read ``X-Forwarded-For``, from the right, skipping trusted hops.
    """
    settings: ApiSettings = request.app.state.settings
    peer = _valid_ip(request.client.host if request.client else None)
    trusted = set(settings.trusted_proxy_ips)
    forwarded = request.headers.get("x-forwarded-for")
    if peer is None or peer not in trusted or not forwarded:
        return peer
    for hop in reversed(forwarded.split(",")):
        ip = _valid_ip(hop)
        if ip is not None and ip not in trusted:
            return ip
    return peer


def user_agent(request: Request) -> str | None:
    value = request.headers.get("user-agent")
    return value[:400] if value else None


def safe_next_path(value: str | None) -> str | None:
    """Only same-site paths may be used as a redirect after login (no open redirects)."""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return None
    return value[:500]
