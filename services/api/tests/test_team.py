"""Team, roles and company isolation (decisions.md Q15: D5, D12, D15 a/d, T5)."""

from __future__ import annotations

from tests.conftest import (
    ClientFactory,
    Db,
    company_with_roles,
    join_as,
    latest_token,
    owner_conn,
    sign_in,
    sign_up_company,
    unique_email,
)


async def test_invite_and_accept(make_client: ClientFactory, db: Db) -> None:
    admin = make_client()
    org = (await sign_up_company(admin, db, company="Invite Co"))["active_org"]
    email = unique_email("recruiter")
    r = await admin.post("/v1/team/invites", json={"email": email, "role": "recruiter"})
    assert r.status_code == 201
    assert r.json()["email"] == email and r.json()["role"] == "recruiter"
    token = latest_token(db, email, kind="team_invite")

    # The invitation page works before signing in.
    invitee = make_client()
    r = await invitee.post("/v1/team/invites/inspect", json={"token": token})
    assert r.json() == {
        "status": "valid",
        "org_name": "Invite Co",
        "email": email,
        "role": "recruiter",
    }
    r = await invitee.post("/v1/team/invites/accept", json={"token": token})
    assert r.status_code == 401

    await sign_in(invitee, db, email)
    r = await invitee.post("/v1/team/invites/accept", json={"token": token})
    assert r.status_code == 200
    me = r.json()
    assert me["active_org"] == {**org, "role": "recruiter"}
    assert "interviews.write" in me["permissions"] and "team.manage" not in me["permissions"]

    r = await invitee.post("/v1/team/invites/inspect", json={"token": token})
    assert r.json()["status"] == "accepted"
    r = await admin.get("/v1/team/members")
    assert {m["email"]: m["role"] for m in r.json()}[email] == "recruiter"
    assert (await admin.get("/v1/team/invites")).json() == []


async def test_only_the_invited_address_can_accept(make_client: ClientFactory, db: Db) -> None:
    admin = make_client()
    await sign_up_company(admin, db)
    invited = unique_email()
    await admin.post("/v1/team/invites", json={"email": invited, "role": "viewer"})
    token = latest_token(db, invited, kind="team_invite")
    someone_else = make_client()
    await sign_in(someone_else, db, unique_email())
    r = await someone_else.post("/v1/team/invites/accept", json={"token": token})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "wrong_account"


async def test_invite_rules(make_client: ClientFactory, db: Db) -> None:
    clients = await company_with_roles(make_client, db)
    admin = clients["admin"]

    # Only admins invite (D5).
    for role in ("recruiter", "hiring_manager", "viewer"):
        r = await clients[role].post(
            "/v1/team/invites", json={"email": unique_email(), "role": "viewer"}
        )
        assert r.status_code == 403, role
        assert (await clients[role].get("/v1/team/members")).status_code == 200

    # Already a member.
    members = (await admin.get("/v1/team/members")).json()
    recruiter_email = next(m["email"] for m in members if m["role"] == "recruiter")
    r = await admin.post("/v1/team/invites", json={"email": recruiter_email, "role": "admin"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "already_member"

    # Re-inviting replaces the earlier invitation; revoking one makes it unusable.
    email = unique_email()
    await admin.post("/v1/team/invites", json={"email": email, "role": "viewer"})
    first = latest_token(db, email, kind="team_invite")
    r = await admin.post("/v1/team/invites", json={"email": email, "role": "recruiter"})
    second_id = r.json()["id"]
    second = latest_token(db, email, kind="team_invite")
    r = await make_client().post("/v1/team/invites/inspect", json={"token": first})
    assert r.json()["status"] == "revoked"
    pending = (await admin.get("/v1/team/invites")).json()
    assert [(i["email"], i["role"]) for i in pending] == [(email, "recruiter")]

    r = await admin.delete(f"/v1/team/invites/{second_id}")
    assert r.status_code == 204
    invitee = make_client()
    await sign_in(invitee, db, email)
    r = await invitee.post("/v1/team/invites/accept", json={"token": second})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "invite_revoked"


async def test_expired_invite(make_client: ClientFactory, db: Db) -> None:
    admin = make_client()
    await sign_up_company(admin, db)
    email = unique_email()
    await admin.post("/v1/team/invites", json={"email": email, "role": "viewer"})
    token = latest_token(db, email, kind="team_invite")
    with owner_conn(db) as conn:
        conn.execute(
            "UPDATE team_invites SET expires_at = now() - interval '1 minute' WHERE email = %s",
            (email,),
        )
    r = await make_client().post("/v1/team/invites/inspect", json={"token": token})
    assert r.json()["status"] == "expired"


async def test_roles_and_last_admin(make_client: ClientFactory, db: Db) -> None:
    clients = await company_with_roles(make_client, db)
    admin = clients["admin"]
    members = {m["role"]: m for m in (await admin.get("/v1/team/members")).json()}
    admin_id = members["admin"]["user_id"]
    recruiter_id = members["recruiter"]["user_id"]

    # D15 a: the only Admin can't be demoted or removed.
    r = await admin.patch(f"/v1/team/members/{admin_id}", json={"role": "viewer"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "last_admin"
    r = await admin.delete(f"/v1/team/members/{admin_id}")
    assert r.status_code == 409

    # With a second Admin, the first may step down.
    r = await admin.patch(f"/v1/team/members/{recruiter_id}", json={"role": "admin"})
    assert r.status_code == 200 and r.json()["role"] == "admin"
    r = await admin.patch(f"/v1/team/members/{admin_id}", json={"role": "recruiter"})
    assert r.status_code == 200
    me = (await admin.get("/v1/me")).json()
    assert me["active_org"]["role"] == "recruiter"
    assert (
        await admin.post("/v1/team/invites", json={"email": unique_email(), "role": "viewer"})
    ).status_code == 403

    # Non-admins can't change roles.
    r = await clients["hiring_manager"].patch(
        f"/v1/team/members/{admin_id}", json={"role": "viewer"}
    )
    assert r.status_code == 403


async def test_removed_member_loses_access_immediately(make_client: ClientFactory, db: Db) -> None:
    """D15 d."""
    clients = await company_with_roles(make_client, db)
    admin, viewer = clients["admin"], clients["viewer"]
    viewer_me = (await viewer.get("/v1/me")).json()
    org_id = viewer_me["active_org"]["id"]
    assert (await viewer.get("/v1/interviews")).status_code == 200

    r = await admin.delete(f"/v1/team/members/{viewer_me['user']['id']}")
    assert r.status_code == 204
    r = await viewer.get("/v1/interviews")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "no_active_org"
    me = (await viewer.get("/v1/me")).json()
    assert me["active_org"] is None and me["orgs"] == []
    r = await viewer.post("/v1/auth/active-org", json={"org_id": org_id})
    assert r.status_code == 403


async def test_membership_is_rechecked_on_every_request(make_client: ClientFactory, db: Db) -> None:
    """Even if a session still points at the company, a deleted membership is refused."""
    clients = await company_with_roles(make_client, db)
    viewer = clients["viewer"]
    me = (await viewer.get("/v1/me")).json()
    with owner_conn(db) as conn:
        conn.execute("DELETE FROM memberships WHERE user_id = %s", (me["user"]["id"],))
    r = await viewer.get("/v1/interviews")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "not_a_member"


async def test_audit_log_access(make_client: ClientFactory, db: Db) -> None:
    """D12: Admin and Viewer/Auditor only."""
    clients = await company_with_roles(make_client, db)
    for role, expected in (
        ("admin", 200),
        ("viewer", 200),
        ("recruiter", 403),
        ("hiring_manager", 403),
    ):
        r = await clients[role].get("/v1/audit-logs")
        assert r.status_code == expected, role
    page = (await clients["viewer"].get("/v1/audit-logs?limit=2")).json()
    assert len(page["entries"]) == 2 and page["next_before_id"] is not None
    newest = page["entries"][0]
    assert newest["action"] == "team.invite_accepted"
    assert newest["actor_email"].startswith("viewer-")
    assert newest["ip"].startswith("10.")  # the browser's address, via X-Forwarded-For
    older = (
        await clients["viewer"].get(f"/v1/audit-logs?before_id={page['next_before_id']}")
    ).json()
    assert all(e["id"] < page["next_before_id"] for e in older["entries"])
    actions = {e["action"] for e in older["entries"] + page["entries"]}
    assert {"org.created", "team.invited", "team.invite_accepted"} <= actions


async def test_companies_are_isolated(make_client: ClientFactory, db: Db) -> None:
    a_admin, b_admin = make_client(), make_client()
    await sign_up_company(a_admin, db, company="A Co")
    await sign_up_company(b_admin, db, company="B Co")
    a_member = make_client()
    a_me = await join_as(a_admin, a_member, db, "recruiter")
    r = await a_admin.post(
        "/v1/interviews", json={"title": "A secret role", "template_id": "backend_engineer_sde2"}
    )
    a_interview = r.json()["id"]

    assert (await b_admin.get(f"/v1/interviews/{a_interview}")).status_code == 404
    assert (await b_admin.get("/v1/interviews")).json() == []
    r = await b_admin.patch(f"/v1/team/members/{a_me['user']['id']}", json={"role": "viewer"})
    assert r.status_code == 404
    emails = {m["email"] for m in (await b_admin.get("/v1/team/members")).json()}
    assert a_me["user"]["email"] not in emails
    actions = {e["action"] for e in (await b_admin.get("/v1/audit-logs")).json()["entries"]}
    assert "interview.created" not in actions


async def test_org_settings(make_client: ClientFactory, db: Db) -> None:
    clients = await company_with_roles(make_client, db)
    r = await clients["recruiter"].get("/v1/org")
    assert r.status_code == 200 and r.json()["settings"]["reminder_channels"] == ["email"]
    r = await clients["recruiter"].patch("/v1/org", json={"name": "Renamed"})
    assert r.status_code == 403
    r = await clients["admin"].patch("/v1/org", json={"name": "Renamed Co"})
    assert r.status_code == 200 and r.json()["name"] == "Renamed Co"
    assert (await clients["viewer"].get("/v1/me")).json()["active_org"]["name"] == "Renamed Co"
