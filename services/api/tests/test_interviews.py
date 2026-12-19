"""Interviews: create, autosave, publish, close (decisions.md Q15: D5, D6, D8-D10, D15)."""

from __future__ import annotations

from typing import Any

import httpx
from tests.conftest import ClientFactory, Db, company_with_roles, owner_conn, sign_up_company

LONG_QUESTION = (
    "Tell me about a technology you know really well and have used a lot in production at "
    "work, such as a database or a framework or a queue, and explain in detail how it works "
    "inside."
)


async def new_interview(client: httpx.AsyncClient, **overrides: Any) -> dict[str, Any]:
    body = {"title": "Backend Engineer", "template_id": "backend_engineer_sde2", **overrides}
    r = await client.post("/v1/interviews", json=body)
    assert r.status_code == 201, r.text
    detail: dict[str, Any] = r.json()
    return detail


async def save(
    client: httpx.AsyncClient, detail: dict[str, Any], plan: dict[str, Any], revision: int
) -> httpx.Response:
    return await client.put(
        f"/v1/interviews/{detail['id']}/draft",
        json={
            "revision": revision,
            "plan": plan,
            "department": detail["department"],
            "job_description": detail["job_description"],
        },
    )


async def test_create_from_template(make_client: ClientFactory, db: Db) -> None:
    admin = make_client()
    await sign_up_company(admin, db)
    d = await new_interview(
        admin,
        title="Senior Backend (Payments)",
        department="Engineering",
        location="Bengaluru",
        job_description="Own the payments services.",
        duration_min=30,
    )
    assert d["status"] == "draft" and d["draft_revision"] == 0
    assert d["title"] == "Senior Backend (Payments)"
    assert d["role_family"] == "software_engineering" and d["level"] == "sde2"
    assert d["draft_plan"]["role"]["title"] == "Senior Backend (Payments)"
    assert d["draft_plan"]["role"]["location"] == "Bengaluru"
    assert d["draft_plan"]["role"]["duration_min"] == 30
    assert d["report"]["ok"] is True
    assert d["current_version_no"] is None and d["has_unpublished_changes"] is True
    assert d["can_edit"] is True and d["versions"] == []
    listed = (await admin.get("/v1/interviews")).json()
    assert [i["id"] for i in listed] == [d["id"]]


async def test_create_blank_and_bad_requests(make_client: ClientFactory, db: Db) -> None:
    admin = make_client()
    await sign_up_company(admin, db)
    d = await new_interview(
        admin, title="Support Lead", template_id=None, family="customer_support", level="support_l2"
    )
    assert d["draft_plan"]["competencies"] == [] and d["draft_plan"]["questions"] == []
    assert d["report"]["ok"] is False
    assert {i["path"] for i in d["report"]["issues"]} == {"competencies", "questions"}

    r = await admin.post(
        "/v1/interviews", json={"title": "Mixed", "family": "customer_support", "level": "sde2"}
    )
    assert r.status_code == 422
    r = await admin.post("/v1/interviews", json={"title": "No role"})
    assert r.status_code == 422
    r = await admin.post("/v1/interviews", json={"title": "Nope", "template_id": "made_up"})
    assert r.status_code == 404 and r.json()["detail"]["code"] == "unknown_template"


async def test_autosave_and_conflicts(make_client: ClientFactory, db: Db) -> None:
    clients = await company_with_roles(make_client, db)
    admin, recruiter = clients["admin"], clients["recruiter"]
    d = await new_interview(recruiter)
    plan = d["draft_plan"]
    plan["role"]["title"] = "Backend Engineer II"

    r = await save(admin, d, plan, revision=0)
    assert r.status_code == 200
    assert r.json()["revision"] == 1 and r.json()["report"]["ok"] is True

    # D10: a save based on an old revision is refused instead of overwriting.
    plan["role"]["duration_min"] = 30
    r = await save(recruiter, d, plan, revision=0)
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "stale_revision" and detail["revision"] == 1
    assert "Reload" in detail["message"]

    fresh = (await recruiter.get(f"/v1/interviews/{d['id']}")).json()
    assert fresh["title"] == "Backend Engineer II"  # list column follows the plan
    assert fresh["updated_by"] == (await admin.get("/v1/me")).json()["user"]["email"]


async def test_broken_drafts_save_but_cannot_publish(make_client: ClientFactory, db: Db) -> None:
    admin = make_client()
    await sign_up_company(admin, db)
    d = await new_interview(admin)
    plan = d["draft_plan"]
    plan["questions"][0]["text"] = "Hi"
    plan["competencies"][0]["weigth"] = 3
    r = await save(admin, d, plan, revision=0)
    assert r.status_code == 200
    issues = {(i["code"], i["path"]) for i in r.json()["report"]["issues"]}
    assert issues == {
        ("invalid_value", "questions[0].text"),
        ("unknown_field", "competencies[0].weigth"),
    }
    r = await admin.post(f"/v1/interviews/{d['id']}/publish", json={"revision": 1})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "plan_has_errors"
    assert r.json()["detail"]["report"]["ok"] is False


async def test_publish_versions(make_client: ClientFactory, db: Db) -> None:
    """D9: re-publishing makes version 2; version 1 stays frozen. D15 b: no empty versions."""
    admin = make_client()
    await sign_up_company(admin, db)
    d = await new_interview(admin, job_description="JD v1")
    original_text = d["draft_plan"]["questions"][0]["text"]

    r = await admin.post(f"/v1/interviews/{d['id']}/publish", json={"revision": 0})
    assert r.status_code == 200
    p = r.json()
    assert p["status"] == "published" and p["current_version_no"] == 1
    assert p["has_unpublished_changes"] is False
    assert [v["version_no"] for v in p["versions"]] == [1]

    r = await admin.post(f"/v1/interviews/{d['id']}/publish", json={"revision": 0})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "no_changes"

    plan = p["draft_plan"]
    plan["questions"][0]["text"] = "Which database do you know best, and how does it store data?"
    r = await save(admin, {**p, "job_description": "JD v2"}, plan, revision=0)
    assert r.json()["has_unpublished_changes"] is True
    r = await admin.post(f"/v1/interviews/{d['id']}/publish", json={"revision": 1})
    assert r.status_code == 200 and r.json()["current_version_no"] == 2

    v1 = (await admin.get(f"/v1/interviews/{d['id']}/versions/1")).json()
    v2 = (await admin.get(f"/v1/interviews/{d['id']}/versions/2")).json()
    assert v1["plan"]["questions"][0]["text"] == original_text
    assert v1["job_description"] == "JD v1" and v2["job_description"] == "JD v2"
    assert v1["plan_sha256"] != v2["plan_sha256"]
    assert (await admin.get(f"/v1/interviews/{d['id']}/versions/9")).status_code == 404

    with owner_conn(db) as conn:
        audit = conn.execute(
            "SELECT metadata FROM audit_logs WHERE action = 'interview.published' "
            "AND target_id = %s ORDER BY id",
            (d["id"],),
        ).fetchall()
    assert [row[0]["version_no"] for row in audit] == [1, 2]


async def test_publish_requires_each_warning_ticked(make_client: ClientFactory, db: Db) -> None:
    """D8."""
    admin = make_client()
    await sign_up_company(admin, db)
    d = await new_interview(admin)
    plan = d["draft_plan"]
    plan["questions"][0]["text"] = LONG_QUESTION
    r = await save(admin, d, plan, revision=0)
    assert [i["code"] for i in r.json()["report"]["issues"]] == ["too_long"]

    url = f"/v1/interviews/{d['id']}/publish"
    r = await admin.post(url, json={"revision": 1})
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "warnings_not_acknowledged"
    assert r.json()["detail"]["missing"] == ["too_long@questions[0].text"]

    r = await admin.post(
        url, json={"revision": 0, "acknowledged_warnings": ["too_long@questions[0].text"]}
    )
    assert r.status_code == 409 and r.json()["detail"]["code"] == "stale_revision"

    r = await admin.post(
        url,
        json={
            "revision": 1,
            "acknowledged_warnings": ["too_long@questions[0].text", "made_up@nowhere"],
        },
    )
    assert r.status_code == 200
    assert r.json()["versions"][0]["acknowledged_warnings"] == ["too_long@questions[0].text"]


async def test_close(make_client: ClientFactory, db: Db) -> None:
    """T7, D15 c."""
    admin = make_client()
    await sign_up_company(admin, db)
    draft = await new_interview(admin)
    r = await admin.post(f"/v1/interviews/{draft['id']}/close")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_published"

    await admin.post(f"/v1/interviews/{draft['id']}/publish", json={"revision": 0})
    r = await admin.post(f"/v1/interviews/{draft['id']}/close")
    assert r.status_code == 200
    closed = r.json()
    assert closed["status"] == "closed" and closed["can_edit"] is False
    assert closed["closed_at"] is not None

    r = await save(admin, closed, closed["draft_plan"], revision=0)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "closed"
    r = await admin.post(f"/v1/interviews/{draft['id']}/publish", json={"revision": 0})
    assert r.status_code == 409


async def test_role_permissions(make_client: ClientFactory, db: Db) -> None:
    """D5: Admin and Recruiter edit; Hiring Manager and Viewer only read."""
    clients = await company_with_roles(make_client, db)
    d = await new_interview(clients["recruiter"])
    for role in ("hiring_manager", "viewer"):
        c = clients[role]
        got = await c.get(f"/v1/interviews/{d['id']}")
        assert got.status_code == 200 and got.json()["can_edit"] is False, role
        assert (await save(c, d, d["draft_plan"], revision=0)).status_code == 403
        assert (
            await c.post(
                "/v1/interviews", json={"title": "X role", "template_id": "backend_engineer_sde2"}
            )
        ).status_code == 403
        assert (
            await c.post(f"/v1/interviews/{d['id']}/publish", json={"revision": 0})
        ).status_code == 403
    r = await clients["recruiter"].post(f"/v1/interviews/{d['id']}/publish", json={"revision": 0})
    assert r.status_code == 200
    assert (await clients["admin"].post(f"/v1/interviews/{d['id']}/close")).status_code == 200


async def test_draft_edits_are_audited_once_per_window(make_client: ClientFactory, db: Db) -> None:
    """D10: one 'draft edited' entry per person per 15 minutes."""
    admin = make_client()
    await sign_up_company(admin, db)
    d = await new_interview(admin)
    plan = d["draft_plan"]
    for revision in range(3):
        plan["role"]["duration_min"] = 25 + revision
        assert (await save(admin, d, plan, revision=revision)).status_code == 200
    with owner_conn(db) as conn:
        count = conn.execute(
            "SELECT count(*) FROM audit_logs WHERE action = 'interview.draft_edited' "
            "AND target_id = %s",
            (d["id"],),
        ).fetchone()
    assert count is not None and count[0] == 1


async def test_draft_size_limit(make_client: ClientFactory, db: Db) -> None:
    admin = make_client()
    await sign_up_company(admin, db)
    d = await new_interview(admin)
    plan = {**d["draft_plan"], "padding": "x" * 300_000}
    r = await save(admin, d, plan, revision=0)
    assert r.status_code == 413
