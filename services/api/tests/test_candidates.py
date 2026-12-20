"""Candidate entry (decisions.md Q7, Q18): links, notice, consent gate, requests, public link."""

from __future__ import annotations

import re
from typing import Any

import httpx
from fastapi import FastAPI
from tests.conftest import (
    ClientFactory,
    Db,
    company_with_roles,
    owner_conn,
    sign_up_company,
    unique_email,
)
from tests.test_interviews import new_interview, save

REQUIRED = {
    "ai_interaction": True,
    "recording_transcription": True,
    "ai_assisted_evaluation": True,
    "age_18_plus": True,
}
GOOD_PREFLIGHT = {
    "browser_ok": True,
    "mic_ok": True,
    "speaker_ok": True,
    "network": {"rtt_ms": 42.5, "jitter_ms": 3.1, "failed": 0, "samples": 10},
    "headphones": True,
    "prefs": {"captions": True, "slower_speech": True, "extra_thinking_time": False},
    # Plans are proctored by default (decisions.md D71).
    "proctoring": {
        "camera_ok": True,
        "screen_ok": True,
        "display_surface": "monitor",
        "extended_display": False,
        "calibrated": True,
        "agreed": True,
    },
}


async def published_interview(client: httpx.AsyncClient) -> dict[str, Any]:
    d = await new_interview(client)
    r = await client.post(f"/v1/interviews/{d['id']}/publish", json={"revision": 0})
    assert r.status_code == 200, r.text
    published: dict[str, Any] = r.json()
    return published


async def add_candidate(
    client: httpx.AsyncClient, interview_id: str, *, email: str | None = None
) -> tuple[dict[str, Any], str]:
    r = await client.post(
        f"/v1/interviews/{interview_id}/candidates",
        json={"name": "Asha Rao", "email": email or unique_email("cand")},
    )
    assert r.status_code == 201, r.text
    out = r.json()
    token = out["link"].rsplit("/i/", 1)[1]
    return out["candidate"], token


def last_email(db: Db, to: str, kind: str) -> str:
    with owner_conn(db) as conn:
        row = conn.execute(
            "SELECT body_text FROM email_outbox WHERE to_email = %s AND kind = %s "
            "ORDER BY created_at DESC LIMIT 1",
            (to, kind),
        ).fetchone()
    assert row is not None, f"no {kind} email for {to}"
    return str(row[0])


def audit_actions(db: Db, invite_id: str) -> list[str]:
    with owner_conn(db) as conn:
        rows = conn.execute(
            "SELECT action FROM audit_logs WHERE target_id = %s ORDER BY id", (invite_id,)
        ).fetchall()
    return [r[0] for r in rows]


async def consent(
    client: httpx.AsyncClient, token: str, items: dict[str, bool] | None = None
) -> httpx.Response:
    view = (await client.post("/v1/candidate/open", json={"token": token})).json()
    return await client.post(
        "/v1/candidate/consent",
        json={"token": token, "notice_id": view["notice"]["id"], "items": items or REQUIRED},
    )


async def test_full_candidate_journey(make_client: ClientFactory, db: Db) -> None:
    admin = make_client()
    me = await sign_up_company(admin, db, company="Journey Co")
    d = await new_interview(admin)

    # Links need a published interview.
    r = await admin.post(
        f"/v1/interviews/{d['id']}/candidates", json={"name": "A", "email": unique_email()}
    )
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_published"

    await admin.post(f"/v1/interviews/{d['id']}/publish", json={"revision": 0})
    email = unique_email("asha")
    row, token = await add_candidate(admin, d["id"], email=email)
    assert row["status"] == "invited" and row["email"] == email and row["name"] == "Asha Rao"
    assert row["email_sent_at"] is not None

    # The invite email: short notice, the link, and the other-format path (D40, Q7).
    body = last_email(db, email, "candidate_invite")
    assert f"/i/{token}" in body and "AI, not a person" in body and "another format" in body

    # One working link per person per interview.
    r = await admin.post(
        f"/v1/interviews/{d['id']}/candidates", json={"name": "Asha", "email": email}
    )
    assert r.status_code == 409 and r.json()["detail"]["code"] == "already_invited"

    # The recruiter can copy the same link again.
    r = await admin.post(f"/v1/interviews/{d['id']}/candidates/{row['invite_id']}/link")
    assert r.json()["link"].endswith(f"/i/{token}")

    cand = make_client()
    view = (await cand.post("/v1/candidate/open", json={"token": token})).json()
    assert view["step"] == "notice" and view["company"] == "Journey Co"
    assert view["candidate_name"] == "Asha Rao" and view["attempts_left"] == 1
    notice = view["notice"]
    assert notice["draft"] is True and notice["version"] == 1
    assert "{{" not in notice["body_md"] and "Journey Co" in notice["body_md"]
    assert all(skill in notice["body_md"] for skill in view["skills"])
    keys = {i["key"]: i["required"] for i in notice["items"]}
    assert keys == {**dict.fromkeys(REQUIRED, True), "service_improvement": False}

    # The microphone comes after consent: pre-flight and start are refused before it.
    r = await cand.post("/v1/candidate/preflight", json={"token": token, **GOOD_PREFLIGHT})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "consent_required"
    r = await cand.post("/v1/candidate/start", json={"token": token})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "consent_required"

    # Every required item, and the notice the candidate actually read.
    r = await consent(cand, token, {**REQUIRED, "recording_transcription": False})
    assert r.status_code == 422 and r.json()["detail"]["missing"] == ["recording_transcription"]
    r = await cand.post(
        "/v1/candidate/consent",
        json={"token": token, "notice_id": d["id"], "items": REQUIRED},
    )
    assert r.status_code == 409 and r.json()["detail"]["code"] == "notice_changed"

    r = await consent(cand, token, {**REQUIRED, "service_improvement": True})
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["step"] == "preflight" and view["optional_choices"] == {"service_improvement": True}

    r = await cand.post(
        "/v1/candidate/preflight", json={"token": token, **GOOD_PREFLIGHT, "mic_ok": False}
    )
    assert r.status_code == 422
    r = await cand.post("/v1/candidate/preflight", json={"token": token, **GOOD_PREFLIGHT})
    assert r.status_code == 200 and r.json()["step"] == "ready"
    assert r.json()["prefs"]["slower_speech"] is True

    listed = (await admin.get(f"/v1/interviews/{d['id']}/candidates")).json()
    assert listed["candidates"][0]["status"] == "ready"

    # The consent gate opens: one attempt, and a retry returns the same one.
    r = await cand.post("/v1/candidate/start", json={"token": token})
    assert r.status_code == 200 and r.json()["resumed"] is False
    session_id = r.json()["session"]["id"]
    r = await cand.post("/v1/candidate/start", json={"token": token})
    assert r.json()["resumed"] is True and r.json()["session"]["id"] == session_id
    assert (await cand.post("/v1/candidate/open", json={"token": token})).json()[
        "step"
    ] == "started"

    # The consent ledger holds exactly what was shown and given.
    with owner_conn(db) as conn:
        ledger = conn.execute(
            "SELECT c.kind, c.method, c.items, n.sha256 FROM consents c "
            "JOIN notice_versions n ON n.id = c.notice_version_id WHERE c.invite_id = %s",
            (row["invite_id"],),
        ).fetchall()
    assert len(ledger) == 1 and ledger[0][0] == "grant" and ledger[0][1] == "checkbox"
    assert {i["key"]: i["value"] for i in ledger[0][2]}["service_improvement"] is True
    assert re.fullmatch(r"[0-9a-f]{64}", ledger[0][3])

    assert audit_actions(db, row["invite_id"]) == [
        "candidates.invited",
        "candidates.link_copied",
        "candidate.link_opened",
        "candidate.consented",
        "candidate.preflight_passed",
        "candidate.session_started",
    ]
    assert me["active_org"]["name"] == "Journey Co"


async def test_attempts_and_return_window(make_client: ClientFactory, db: Db) -> None:
    """D41: 1 attempt by default; after the return window the link is used up."""
    admin = make_client()
    await sign_up_company(admin, db)
    d = await published_interview(admin)
    row, token = await add_candidate(admin, d["id"])
    cand = make_client()
    await consent(cand, token)
    await cand.post("/v1/candidate/preflight", json={"token": token, **GOOD_PREFLIGHT})
    assert (await cand.post("/v1/candidate/start", json={"token": token})).status_code == 200
    with owner_conn(db) as conn:
        conn.execute(
            "UPDATE interview_sessions SET created_at = now() - interval '25 hours' "
            "WHERE invite_id = %s",
            (row["invite_id"],),
        )
    view = (await cand.post("/v1/candidate/open", json={"token": token})).json()
    assert view == {**view, "step": "blocked", "blocked": "used"}
    r = await cand.post("/v1/candidate/start", json={"token": token})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "link_used"


async def test_link_rules_apply_to_new_links(make_client: ClientFactory, db: Db) -> None:
    admin = make_client()
    await sign_up_company(admin, db)
    d = await published_interview(admin)
    rules = (await admin.get(f"/v1/interviews/{d['id']}/candidates")).json()["rules"]
    assert rules == {"expiry_days": 14, "max_attempts": 1, "resume_hours": 24}
    r = await admin.put(
        f"/v1/interviews/{d['id']}/candidates/rules",
        json={"expiry_days": 3, "max_attempts": 2, "resume_hours": 12},
    )
    assert r.status_code == 200
    r = await admin.put(
        f"/v1/interviews/{d['id']}/candidates/rules",
        json={"expiry_days": 0, "max_attempts": 2, "resume_hours": 12},
    )
    assert r.status_code == 422
    _, token = await add_candidate(admin, d["id"])
    view = (await make_client().post("/v1/candidate/open", json={"token": token})).json()
    assert view["attempts_left"] == 2


async def test_under_18_is_routed_to_a_person(make_client: ClientFactory, db: Db) -> None:
    """D44: no consent is recorded; a referral appears and the owner is emailed."""
    admin = make_client()
    me = await sign_up_company(admin, db)
    d = await published_interview(admin)
    row, token = await add_candidate(admin, d["id"])
    cand = make_client()
    r = await consent(cand, token, {**REQUIRED, "age_18_plus": False})
    assert r.status_code == 200
    assert r.json()["step"] == "blocked" and r.json()["blocked"] == "under_18"
    r = await cand.post("/v1/candidate/start", json={"token": token})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "link_under_18"
    with owner_conn(db) as conn:
        count = conn.execute(
            "SELECT count(*) FROM consents WHERE invite_id = %s", (row["invite_id"],)
        ).fetchone()
    assert count is not None and count[0] == 0
    listed = (await admin.get(f"/v1/interviews/{d['id']}/candidates")).json()
    assert listed["candidates"][0]["status"] == "under_18"
    assert [q["kind"] for q in listed["requests"]] == ["under_18"]
    assert "18 or older" in last_email(db, me["user"]["email"], "candidate_notice")


async def test_requests_and_who_sees_details(make_client: ClientFactory, db: Db) -> None:
    """D43 and Q7: details only for people who manage candidates; never in the audit log."""
    clients = await company_with_roles(make_client, db)
    admin = clients["admin"]
    d = await published_interview(admin)
    row, token = await add_candidate(admin, d["id"])
    cand = make_client()
    await cand.post("/v1/candidate/open", json={"token": token})
    r = await cand.post(
        "/v1/candidate/request",
        json={
            "token": token,
            "kind": "accommodation",
            "options": ["extra_time", "text_interview"],
            "note": "I have a hearing impairment.",
        },
    )
    assert r.status_code == 200 and r.json()["requests"][0]["kind"] == "accommodation"
    r = await cand.post(
        "/v1/candidate/request", json={"token": token, "kind": "other_format", "note": "Phone?"}
    )
    assert r.status_code == 200

    url = f"/v1/interviews/{d['id']}/candidates"
    by_admin = (await admin.get(url)).json()
    assert by_admin["candidates"][0]["status"] == "requested_alternative"
    acc = next(q for q in by_admin["requests"] if q["kind"] == "accommodation")
    assert acc["note"] == "I have a hearing impairment."
    assert acc["options"] == ["extra_time", "text_interview"]
    for role in ("hiring_manager", "viewer"):
        seen = (await clients[role].get(url)).json()
        assert seen["can_manage"] is False
        assert all(q["note"] is None and q["options"] is None for q in seen["requests"])
        r = await clients[role].post(url, json={"name": "X", "email": unique_email()})
        assert r.status_code == 403
    # Recruiters manage candidates too.
    assert (await clients["recruiter"].get(url)).json()["can_manage"] is True

    with owner_conn(db) as conn:
        meta = conn.execute(
            "SELECT metadata::text FROM audit_logs WHERE action = 'candidate.requested' "
            "AND target_id = %s",
            (row["invite_id"],),
        ).fetchall()
    assert meta and all("hearing" not in m[0] for m in meta)

    other = next(q for q in by_admin["requests"] if q["kind"] == "other_format")
    r = await admin.post(
        f"/v1/interviews/{d['id']}/requests/{other['id']}/decide", json={"decision": "declined"}
    )
    assert r.status_code == 200 and r.json()["status"] == "declined"
    assert (await admin.get(url)).json()["candidates"][0]["status"] == "opened"

    for _ in range(3):
        await cand.post("/v1/candidate/request", json={"token": token, "kind": "other_format"})
    r = await cand.post("/v1/candidate/request", json={"token": token, "kind": "other_format"})
    assert r.status_code == 429


async def test_withdraw_consent(make_client: ClientFactory, db: Db) -> None:
    admin = make_client()
    me = await sign_up_company(admin, db)
    d = await published_interview(admin)
    row, token = await add_candidate(admin, d["id"])
    cand = make_client()
    await consent(cand, token)
    await cand.post("/v1/candidate/preflight", json={"token": token, **GOOD_PREFLIGHT})
    r = await cand.post("/v1/candidate/withdraw", json={"token": token})
    assert r.status_code == 200 and r.json()["step"] == "notice"
    r = await cand.post("/v1/candidate/start", json={"token": token})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "consent_required"
    with owner_conn(db) as conn:
        kinds = conn.execute(
            "SELECT kind FROM consents WHERE invite_id = %s ORDER BY created_at",
            (row["invite_id"],),
        ).fetchall()
    assert [k[0] for k in kinds] == ["grant", "withdraw"]
    assert "withdrew their consent" in last_email(db, me["user"]["email"], "candidate_notice")


async def test_republishing_asks_for_consent_again(make_client: ClientFactory, db: Db) -> None:
    """The skills listed may change, so consent is tied to the version shown (Q18)."""
    admin = make_client()
    await sign_up_company(admin, db)
    d = await published_interview(admin)
    _, token = await add_candidate(admin, d["id"])
    cand = make_client()
    await consent(cand, token)
    plan = d["draft_plan"]
    plan["questions"][0]["text"] = "Which database do you know best, and how does it store data?"
    await save(admin, d, plan, revision=0)
    r = await admin.post(f"/v1/interviews/{d['id']}/publish", json={"revision": 1})
    assert r.status_code == 200
    view = (await cand.post("/v1/candidate/open", json={"token": token})).json()
    assert view["step"] == "notice"


async def test_revoked_expired_and_closed_links(make_client: ClientFactory, db: Db) -> None:
    admin = make_client()
    await sign_up_company(admin, db)
    d = await published_interview(admin)
    cand = make_client()

    row, token = await add_candidate(admin, d["id"])
    r = await admin.post(f"/v1/interviews/{d['id']}/candidates/{row['invite_id']}/revoke")
    assert r.json()["status"] == "revoked"
    view = (await cand.post("/v1/candidate/open", json={"token": token})).json()
    assert view["step"] == "blocked" and view["blocked"] == "revoked"
    assert view["company"] is None  # nothing about the interview behind a withdrawn link
    r = await cand.post(
        "/v1/candidate/consent", json={"token": token, "notice_id": d["id"], "items": REQUIRED}
    )
    assert r.status_code == 409 and r.json()["detail"]["code"] == "link_revoked"

    row, token = await add_candidate(admin, d["id"])
    with owner_conn(db) as conn:
        conn.execute(
            "UPDATE candidate_invites SET expires_at = now() - interval '1 minute' WHERE id = %s",
            (row["invite_id"],),
        )
    view = (await cand.post("/v1/candidate/open", json={"token": token})).json()
    assert view["blocked"] == "expired"

    _, token = await add_candidate(admin, d["id"])
    await admin.post(f"/v1/interviews/{d['id']}/close")
    view = (await cand.post("/v1/candidate/open", json={"token": token})).json()
    assert view["blocked"] == "closed"

    r = await cand.post("/v1/candidate/open", json={"token": "x" * 43})
    assert r.status_code == 404 and r.json()["detail"]["code"] == "link_unknown"


async def test_public_link(make_client: ClientFactory, app: FastAPI, db: Db) -> None:
    """D37, D39: self-registration behind a bot check and a per-IP limit."""
    admin = make_client()
    await sign_up_company(admin, db, company="Public Co")
    d = await published_interview(admin)
    base = f"/v1/interviews/{d['id']}/candidates"
    assert (await admin.get(base)).json()["public_link"] == {"url": None, "open": False}
    r = await admin.post(f"{base}/public-link", json={"open": True})
    assert r.status_code == 200 and r.json()["open"] is True
    slug = r.json()["url"].rsplit("/apply/", 1)[1]

    visitor = make_client()
    info = (await visitor.post("/v1/public/interview", json={"slug": slug})).json()
    assert info["open"] is True and info["company"] == "Public Co"

    passes = {"ok": False}

    async def fake_turnstile(token: str, ip: str | None) -> bool:
        return passes["ok"] and token == "cf-ok"

    app.state.turnstile = fake_turnstile
    email = unique_email("walkin")
    form = {"slug": slug, "name": "Walk In", "email": email, "turnstile_token": "cf-ok"}
    r = await visitor.post("/v1/public/register", json=form)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "bot_check_failed"
    passes["ok"] = True
    r = await visitor.post("/v1/public/register", json=form)
    assert r.status_code == 201 and r.json()["status"] == "created"
    token = r.json()["token"]
    view = (await visitor.post("/v1/candidate/open", json={"token": token})).json()
    assert view["step"] == "notice" and view["candidate_name"] == "Walk In"

    # The same email again: the link goes to that inbox, not to whoever typed it.
    r = await make_client().post("/v1/public/register", json=form)
    assert r.status_code == 201 and r.json() == {"status": "emailed", "token": None}
    assert f"/i/{token}" in last_email(db, email, "candidate_invite")

    listed = (await admin.get(base)).json()["candidates"]
    assert [c["source"] for c in listed] == ["public"]

    # Per-IP limit (D39): one network, many sign-ups.
    crowd = make_client()
    codes = []
    for _ in range(11):
        r = await crowd.post("/v1/public/register", json={**form, "email": unique_email()})
        codes.append(r.status_code)
    assert codes[:10] == [201] * 10 and codes[10] == 429

    await admin.post(f"{base}/public-link", json={"open": False})
    assert (await visitor.post("/v1/public/interview", json={"slug": slug})).json() == {
        "open": False,
        "company": None,
        "role": None,
        "duration_min": None,
    }
    r = await visitor.post("/v1/public/register", json={**form, "email": unique_email()})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "link_closed"


async def test_candidates_are_private_to_their_company(make_client: ClientFactory, db: Db) -> None:
    a = make_client()
    await sign_up_company(a, db)
    d = await published_interview(a)
    await add_candidate(a, d["id"])
    b = make_client()
    await sign_up_company(b, db)
    assert (await b.get(f"/v1/interviews/{d['id']}/candidates")).status_code == 404


async def test_ping(make_client: ClientFactory) -> None:
    assert (await make_client().get("/v1/candidate/ping")).json() == {"ok": True}
