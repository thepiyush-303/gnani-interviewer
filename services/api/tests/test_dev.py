"""Development-only demo buttons and outbox (decisions.md Q15: D4, T3)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest
from alembic import command
from fastapi import FastAPI
from pytest_postgresql.executors.proc import PostgreSQLExecutor
from tests.conftest import (
    APP,
    APP_PW,
    ORIGIN,
    ClientFactory,
    Db,
    alembic_config,
    new_database,
    owner_conn,
    random_ip,
    unique_email,
)

from interviewer_api.demo import DEMO_ORG_ID
from interviewer_api.main import create_app
from interviewer_api.settings import ApiSettings

ROLES = ("admin", "recruiter", "hiring_manager", "viewer")


@pytest.fixture(scope="module")
def demo_db(pg: PostgreSQLExecutor) -> Db:
    """A database of its own, so the demo company is created from scratch here."""
    database = new_database(pg, "interviewer_demo_test")
    command.upgrade(alembic_config(database), "head")
    return database


@pytest.fixture
async def demo_app(settings: ApiSettings, demo_db: Db) -> AsyncIterator[FastAPI]:
    app = create_app(
        settings.model_copy(
            update={"environment": "dev", "database_url_app": demo_db.url("asyncpg", APP, APP_PW)}
        )
    )
    yield app
    await app.state.engine.dispose()


def browser(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"origin": ORIGIN, "x-forwarded-for": random_ip()},
    )


async def test_demo_company_is_created_once_even_with_parallel_clicks(
    demo_app: FastAPI, demo_db: Db
) -> None:
    clients = [browser(demo_app) for _ in ROLES]
    try:
        responses = await asyncio.gather(
            *(
                c.post("/v1/dev/demo-login", json={"role": role})
                for c, role in zip(clients, ROLES, strict=True)
            )
        )
        for role, r in zip(ROLES, responses, strict=True):
            assert r.status_code == 200, r.text
            me = r.json()
            assert me["is_demo"] is True
            assert me["active_org"]["id"] == str(DEMO_ORG_ID)
            assert me["active_org"]["name"] == "Demo Company"
            assert me["active_org"]["role"] == role

        interviews = (await clients[1].get("/v1/interviews")).json()
        assert sorted(i["status"] for i in interviews) == ["closed", "draft", "published"]
        members = (await clients[0].get("/v1/team/members")).json()
        assert sorted(m["role"] for m in members) == sorted(ROLES)

        # Role limits are real: the viewer can't edit, the hiring manager can't read the log.
        draft = next(i for i in interviews if i["status"] == "draft")
        detail = (await clients[3].get(f"/v1/interviews/{draft['id']}")).json()
        assert detail["can_edit"] is False
        assert (await clients[2].get("/v1/audit-logs")).status_code == 403
    finally:
        for c in clients:
            await c.aclose()

    with owner_conn(demo_db) as conn:
        orgs = conn.execute("SELECT count(*) FROM organizations").fetchone()
        versions = conn.execute("SELECT count(*) FROM interview_versions").fetchone()
    assert orgs is not None and orgs[0] == 1
    assert versions is not None and versions[0] == 2  # published + closed


async def test_demo_roles_are_restored(demo_app: FastAPI, demo_db: Db) -> None:
    """Changing a demo user's role while testing doesn't break that demo button."""
    admin = browser(demo_app)
    try:
        await admin.post("/v1/dev/demo-login", json={"role": "admin"})
        members = (await admin.get("/v1/team/members")).json()
        viewer = next(m for m in members if m["role"] == "viewer")
        r = await admin.patch(f"/v1/team/members/{viewer['user_id']}", json={"role": "recruiter"})
        assert r.status_code == 200
        r = await admin.post("/v1/dev/demo-login", json={"role": "viewer"})
        assert r.json()["active_org"]["role"] == "viewer"
    finally:
        await admin.aclose()


async def test_dev_endpoints_do_not_exist_outside_dev(make_client: ClientFactory) -> None:
    client = make_client()  # ENVIRONMENT=test
    assert (await client.post("/v1/dev/demo-login", json={"role": "admin"})).status_code == 404
    assert (await client.get("/v1/dev/outbox")).status_code == 404


async def test_dev_endpoints_do_not_exist_in_prod(settings: ApiSettings) -> None:
    app = create_app(settings.model_copy(update={"environment": "prod"}))
    try:
        async with browser(app) as client:
            r = await client.post("/v1/dev/demo-login", json={"role": "admin"})
            assert r.status_code == 404
            config = (await client.get("/v1/auth/config")).json()
            assert config["demo_login"] is False
    finally:
        await app.state.engine.dispose()


async def test_outbox_in_dev(make_dev_client: ClientFactory) -> None:
    client = make_dev_client()
    email = unique_email()
    await client.post("/v1/auth/magic-link", json={"email": email})
    mails = (await client.get("/v1/dev/outbox")).json()
    newest = mails[0]
    assert newest["to_email"] == email and newest["kind"] == "magic_link"
    assert "/auth/verify?token=" in newest["body_text"]
    config = (await client.get("/v1/auth/config")).json()
    assert config == {"demo_login": True, "dev_outbox": True, "demo_roles": list(ROLES)}


async def test_demo_login_checks_origin(make_dev_client: ClientFactory) -> None:
    client = make_dev_client()
    r = await client.post(
        "/v1/dev/demo-login", json={"role": "admin"}, headers={"origin": "https://evil.example"}
    )
    assert r.status_code == 403
