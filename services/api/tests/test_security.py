"""Unit tests for request helpers in ``interviewer_api.security``."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from starlette.requests import Request

from interviewer_api.security import client_ip, safe_next_path

TRUSTED = ["127.0.0.1", "::1"]


def _request(peer: str, forwarded: str | None = None) -> Request:
    settings = SimpleNamespace(trusted_proxy_ips=TRUSTED)
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    scope = {
        "type": "http",
        "app": SimpleNamespace(state=SimpleNamespace(settings=settings)),
        "client": (peer, 50000),
        "headers": headers,
        "method": "GET",
        "path": "/",
    }
    return Request(scope)


@pytest.mark.parametrize(
    ("peer", "forwarded", "expected"),
    [
        ("203.0.113.5", None, "203.0.113.5"),
        # Untrusted peers can't choose their address with the header.
        ("203.0.113.5", "198.51.100.7", "203.0.113.5"),
        # Trusted peer (the website): the right-most address that isn't ours.
        ("127.0.0.1", "198.51.100.7", "198.51.100.7"),
        ("127.0.0.1", "198.51.100.7, 203.0.113.9", "203.0.113.9"),
        ("127.0.0.1", "203.0.113.9, ::ffff:127.0.0.1", "203.0.113.9"),
        # IPv4 written as IPv6 (what Node.js reports) counts as the same address.
        ("::ffff:127.0.0.1", "198.51.100.7", "198.51.100.7"),
        ("127.0.0.1", "::ffff:7f00:1", "127.0.0.1"),
        ("127.0.0.1", "::ffff:203.0.113.9", "203.0.113.9"),
        # Garbage in the header falls back to the peer.
        ("127.0.0.1", "not-an-ip", "127.0.0.1"),
    ],
)
def test_client_ip(peer: str, forwarded: str | None, expected: str) -> None:
    assert client_ip(_request(peer, forwarded)) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("/app", "/app"),
        ("/invite?token=abc", "/invite?token=abc"),
        ("//evil.example", None),
        ("https://evil.example", None),
        (None, None),
    ],
)
def test_safe_next_path(value: str | None, expected: str | None) -> None:
    assert safe_next_path(value) == expected
