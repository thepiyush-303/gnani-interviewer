"""Sign-in, sessions and companies (decisions.md Q15: D2, D3, D11, D14, T1-T5)."""

from __future__ import annotations

import hashlib

import httpx
from tests.conftest import (
    ClientFactory,
    Db,
    latest_token,
    owner_conn,
    sign_in,
    sign_up_company,
    unique_email,
)


async def test_magic_link_flow(make_client: ClientFactory, db: Db) -> None:
    client = make_client()
    email = unique_email()
    r = await client.post("/v1/auth/magic-link", json={"email": email.upper()})
    assert r.status_code == 202
    assert "on its way" in r.json()["message"]

    token = latest_token(db, email)  # stored lower-cased
    with owner_conn(db) as conn:
        body = conn.execute(
            "SELECT body_text FROM email_outbox WHERE to_email = %s", (email,)
        ).fetchone()
        stored = conn.execute(
            "SELECT token_hash FROM login_tokens WHERE email = %s", (email,)
        ).fetchone()
    assert body is not None and f"http://localhost:3000/auth/verify?token={token}" in body[0]
    assert stored is not None
    assert bytes(stored[0]) == hashlib.sha256(token.encode()).digest()  # only the hash

    # D14: looking at the link doesn't use it up.
    r = await client.post("/v1/auth/magic-link/inspect", json={"token": token})
    assert r.json() == {"status": "valid", "email": email}

    r = await client.post("/v1/auth/verify", json={"token": token})
    assert r.status_code == 200
    me = r.json()["me"]
    assert me["user"]["email"] == email
    assert me["active_org"] is None and me["orgs"] == [] and me["permissions"] == []
    cookie = r.headers["set-cookie"]
    assert "iv_session=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie

    r = await client.get("/v1/me")
    assert r.status_code == 200 and r.json()["user"]["email"] == email

    # One use only.
    r = await client.post("/v1/auth/magic-link/inspect", json={"token": token})
    assert r.json()["status"] == "used"
    r = await make_client().post("/v1/auth/verify", json={"token": token})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "link_used"


async def test_unknown_and_expired_links(make_client: ClientFactory, db: Db) -> None:
    client = make_client()
    bogus = "x" * 43
    r = await client.post("/v1/auth/magic-link/inspect", json={"token": bogus})
    assert r.json() == {"status": "unknown", "email": None}
    r = await client.post("/v1/auth/verify", json={"token": bogus})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "invalid_link"

    email = unique_email()
    await client.post("/v1/auth/magic-link", json={"email": email})
    token = latest_token(db, email)
    with owner_conn(db) as conn:
        conn.execute(
            "UPDATE login_tokens SET expires_at = now() - interval '1 second' WHERE email = %s",
            (email,),
        )
    r = await client.post("/v1/auth/magic-link/inspect", json={"token": token})
    assert r.json()["status"] == "expired"
    r = await client.post("/v1/auth/verify", json={"token": token})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "link_expired"


async def test_origin_check(make_client: ClientFactory) -> None:
    client = make_client()
    body = {"email": unique_email()}
    for headers in ({"origin": "https://evil.example"}, {"origin": ""}):
        r = await client.post("/v1/auth/magic-link", json=body, headers=headers)
        assert r.status_code == 403, headers
        assert r.json()["detail"]["code"] == "bad_origin"
    del client.headers["origin"]
    r = await client.post("/v1/auth/magic-link", json=body)
    assert r.status_code == 403
    r = await client.get("/v1/auth/config")  # reads need no Origin
    assert r.status_code == 200


async def test_magic_link_rate_limit_per_email(make_client: ClientFactory) -> None:
    email = unique_email()
    for _ in range(5):
        r = await make_client().post("/v1/auth/magic-link", json={"email": email})
        assert r.status_code == 202
    r = await make_client().post("/v1/auth/magic-link", json={"email": email})
    assert r.status_code == 429
    assert r.json()["detail"]["code"] == "too_many_requests"


async def test_magic_link_rate_limit_per_ip(make_client: ClientFactory) -> None:
    client = make_client()  # one IP address
    for _ in range(20):
        r = await client.post("/v1/auth/magic-link", json={"email": unique_email()})
        assert r.status_code == 202
    r = await client.post("/v1/auth/magic-link", json={"email": unique_email()})
    assert r.status_code == 429


async def test_rejects_malformed_email(make_client: ClientFactory) -> None:
    r = await make_client().post("/v1/auth/magic-link", json={"email": "not-an-email"})
    assert r.status_code == 422


async def test_next_path_is_kept_only_when_safe(make_client: ClientFactory, db: Db) -> None:
    for next_path, expected in (
        ("/invite?token=abc", "/invite?token=abc"),
        ("//evil.example", None),
    ):
        client = make_client()
        email = unique_email()
        await client.post("/v1/auth/magic-link", json={"email": email, "next": next_path})
        r = await client.post("/v1/auth/verify", json={"token": latest_token(db, email)})
        assert r.json()["next_path"] == expected


async def test_logout_ends_this_session_only(make_client: ClientFactory, db: Db) -> None:
    email = unique_email()
    laptop, phone = make_client(), make_client()
    await sign_in(laptop, db, email)
    await sign_in(phone, db, email)
    r = await laptop.post("/v1/auth/logout")
    assert r.status_code == 204
    assert (await laptop.get("/v1/me")).status_code == 401
    assert (await phone.get("/v1/me")).status_code == 200


async def test_session_expiry(make_client: ClientFactory, db: Db) -> None:
    """D11: 7 days without use, 30 days at most."""
    for column, age in (("last_seen_at", "8 days"), ("created_at", "31 days")):
        client = make_client()
        me = await sign_in(client, db, unique_email())
        assert (await client.get("/v1/me")).status_code == 200
        with owner_conn(db) as conn:
            conn.execute(
                f"UPDATE user_sessions SET {column} = now() - interval '{age}' WHERE user_id = %s",
                (me["user"]["id"],),
            )
        r = await client.get("/v1/me")
        assert r.status_code == 401, column
        assert r.json()["detail"]["code"] == "not_signed_in"


async def test_not_signed_in(make_client: ClientFactory) -> None:
    client = make_client()
    for method, url in (("GET", "/v1/me"), ("GET", "/v1/interviews"), ("POST", "/v1/orgs")):
        r = await client.request(method, url, json={"name": "X Co"} if method == "POST" else None)
        assert r.status_code == 401, url


async def test_create_company_makes_creator_admin(make_client: ClientFactory, db: Db) -> None:
    client = make_client()
    me = await sign_up_company(client, db, company="Zen Labs")
    org = me["active_org"]
    assert org["name"] == "Zen Labs" and org["role"] == "admin"
    assert me["user"]["name"] == "Ada Admin"
    assert {"interviews.write", "team.manage", "audit.read", "org.manage"} <= set(me["permissions"])
    with owner_conn(db) as conn:
        key = conn.execute("SELECT 1 FROM org_keys WHERE org_id = %s", (org["id"],)).fetchone()
        actions = [
            row[0]
            for row in conn.execute(
                "SELECT action FROM audit_logs WHERE org_id = %s ORDER BY id", (org["id"],)
            )
        ]
        settings = conn.execute(
            "SELECT settings FROM organizations WHERE id = %s", (org["id"],)
        ).fetchone()
    assert key is not None  # the company's own data key (ADR 0005)
    assert actions == ["org.created", "team.member_added"]
    assert settings is not None and settings[0]["retention"]["recordings_days"] == 180


async def test_switch_company(make_client: ClientFactory, db: Db) -> None:
    email = unique_email()
    client = make_client()
    first = await sign_up_company(client, db, email=email, company="First Co")
    r = await client.post("/v1/orgs", json={"name": "Second Co"})
    second = r.json()
    assert second["active_org"]["name"] == "Second Co"
    assert {o["name"] for o in second["orgs"]} == {"First Co", "Second Co"}

    r = await client.post("/v1/auth/active-org", json={"org_id": first["active_org"]["id"]})
    assert r.status_code == 200 and r.json()["active_org"]["name"] == "First Co"

    stranger = make_client()
    await sign_up_company(stranger, db, company="Other Co")
    r = await stranger.post("/v1/auth/active-org", json={"org_id": first["active_org"]["id"]})
    assert r.status_code == 403

    # A new sign-in returns to the company used last.
    again = await sign_in(make_client(), db, email)
    assert again["active_org"]["name"] == "First Co"


async def test_update_name(make_client: ClientFactory, db: Db) -> None:
    client = make_client()
    await sign_in(client, db, unique_email())
    r = await client.patch("/v1/me", json={"name": "  Priya  "})
    assert r.status_code == 200 and r.json()["user"]["name"] == "Priya"


async def test_auth_config_outside_dev(client: httpx.AsyncClient) -> None:
    r = await client.get("/v1/auth/config")
    assert r.json() == {"demo_login": False, "dev_outbox": False, "demo_roles": []}
