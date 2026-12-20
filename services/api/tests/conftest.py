"""Test database: a throwaway PostgreSQL server started from the installed binaries.

Roles mirror production (ADR 0004): ``interviewer_owner`` owns the schema and
runs migrations; ``interviewer_app`` is the NOBYPASSRLS runtime role.
"""

from __future__ import annotations

import glob
import os
import re
import secrets
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from pytest_postgresql import factories
from pytest_postgresql.executors.proc import PostgreSQLExecutor

from interviewer_api.main import create_app
from interviewer_api.settings import ApiSettings
from interviewer_common.crypto import encode_key, generate_key

API_DIR = Path(__file__).resolve().parents[1]
OWNER, OWNER_PW = "interviewer_owner", "owner-test"
APP, APP_PW = "interviewer_app", "app-test"


def _pg_ctl() -> str:
    if env := os.environ.get("PG_CTL"):
        return env
    found = glob.glob("/usr/lib/postgresql/*/bin/pg_ctl")
    if not found:
        raise RuntimeError("PostgreSQL server binaries not found: install postgresql or set PG_CTL")

    def major(path: str) -> int:
        match = re.search(r"/(\d+)/bin/", path)
        return int(match.group(1)) if match else 0

    return max(found, key=major)


postgresql_proc = factories.postgresql_proc(executable=_pg_ctl())


@dataclass(frozen=True)
class Db:
    host: str
    port: int
    name: str

    def dsn(self, user: str, password: str) -> str:
        return (
            f"host={self.host} port={self.port} dbname={self.name} user={user} password={password}"
        )

    def url(self, driver: str, user: str, password: str) -> str:
        return f"postgresql+{driver}://{user}:{password}@{self.host}:{self.port}/{self.name}"

    @property
    def owner_dsn(self) -> str:
        return self.dsn(OWNER, OWNER_PW)

    @property
    def app_dsn(self) -> str:
        return self.dsn(APP, APP_PW)


def _superuser(proc: PostgreSQLExecutor) -> psycopg.Connection:
    return psycopg.connect(
        host=proc.host, port=proc.port, user=proc.user, dbname="postgres", autocommit=True
    )


def alembic_config(db: Db) -> Config:
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", db.url("psycopg", OWNER, OWNER_PW))
    cfg.attributes["app_role"] = APP
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session")
def pg(postgresql_proc: PostgreSQLExecutor) -> PostgreSQLExecutor:
    with _superuser(postgresql_proc) as conn:
        conn.execute(f"CREATE ROLE {OWNER} LOGIN PASSWORD '{OWNER_PW}'")
        conn.execute(f"CREATE ROLE {APP} LOGIN NOBYPASSRLS PASSWORD '{APP_PW}'")
    return postgresql_proc


def new_database(pg: PostgreSQLExecutor, name: str) -> Db:
    with _superuser(pg) as conn:
        conn.execute(f'CREATE DATABASE "{name}" OWNER {OWNER}')
    return Db(host=pg.host, port=int(pg.port), name=name)


@pytest.fixture(scope="session")
def db(pg: PostgreSQLExecutor) -> Db:
    database = new_database(pg, "interviewer_test")
    command.upgrade(alembic_config(database), "head")
    return database


@contextmanager
def owner_conn(db: Db) -> Iterator[psycopg.Connection]:
    with psycopg.connect(db.owner_dsn, autocommit=True) as conn:
        yield conn


@contextmanager
def app_tx(db: Db, org_id: uuid.UUID | None) -> Iterator[psycopg.Connection]:
    """One runtime-role transaction, scoped to ``org_id`` (or none), always rolled back."""
    with psycopg.connect(db.app_dsn) as conn:
        if org_id is not None:
            conn.execute("SELECT set_config('app.org_id', %s, true)", (str(org_id),))
        try:
            yield conn
        finally:
            conn.rollback()


@pytest.fixture
def settings(db: Db) -> ApiSettings:
    return ApiSettings(
        environment="test",
        database_url_app=db.url("asyncpg", APP, APP_PW),
        database_url_owner=db.url("psycopg", OWNER, OWNER_PW),
        kek_b64=encode_key(generate_key()),
        blind_index_key_b64=encode_key(generate_key()),
        housekeeping=False,  # tests call the clean-up directly
    )


@pytest.fixture
async def client(settings: ApiSettings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await app.state.engine.dispose()


# ---------------------------------------------------------------- Phase 1a helpers

ORIGIN = "http://localhost:3000"


def random_ip() -> str:
    """Each test client looks like a different browser, so per-IP rate limits don't collide."""
    return "10.{}.{}.{}".format(*(secrets.randbelow(254) + 1 for _ in range(3)))


def unique_email(label: str = "user") -> str:
    return f"{label}-{uuid.uuid4().hex[:10]}@example.com"


ClientFactory = Callable[[], httpx.AsyncClient]


async def _client_factory(app: FastAPI) -> AsyncIterator[ClientFactory]:
    clients: list[httpx.AsyncClient] = []

    def make() -> httpx.AsyncClient:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"origin": ORIGIN, "x-forwarded-for": random_ip()},
        )
        clients.append(client)
        return client

    yield make
    for client in clients:
        await client.aclose()


@pytest.fixture
async def app(settings: ApiSettings) -> AsyncIterator[FastAPI]:
    application = create_app(settings)
    yield application
    await application.state.engine.dispose()


@pytest.fixture
async def make_client(app: FastAPI) -> AsyncIterator[ClientFactory]:
    """New browser-like clients (own cookie jar, our Origin) for one app."""
    async for factory in _client_factory(app):
        yield factory


@pytest.fixture
async def dev_app(settings: ApiSettings) -> AsyncIterator[FastAPI]:
    application = create_app(settings.model_copy(update={"environment": "dev"}))
    yield application
    await application.state.engine.dispose()


@pytest.fixture
async def make_dev_client(dev_app: FastAPI) -> AsyncIterator[ClientFactory]:
    async for factory in _client_factory(dev_app):
        yield factory


def latest_token(db: Db, email: str, kind: str = "magic_link") -> str:
    """The token in the newest email of ``kind`` sent to ``email`` (the dev outbox)."""
    with owner_conn(db) as conn:
        row = conn.execute(
            "SELECT body_text FROM email_outbox WHERE to_email = %s AND kind = %s "
            "ORDER BY created_at DESC LIMIT 1",
            (email, kind),
        ).fetchone()
    assert row is not None, f"no {kind} email for {email}"
    match = re.search(r"token=([A-Za-z0-9_\-]+)", row[0])
    assert match is not None
    return match.group(1)


async def sign_in(client: httpx.AsyncClient, db: Db, email: str) -> dict[str, Any]:
    r = await client.post("/v1/auth/magic-link", json={"email": email})
    assert r.status_code == 202, r.text
    r = await client.post("/v1/auth/verify", json={"token": latest_token(db, email)})
    assert r.status_code == 200, r.text
    me: dict[str, Any] = r.json()["me"]
    return me


async def sign_up_company(
    client: httpx.AsyncClient, db: Db, *, email: str | None = None, company: str = "Acme Hiring"
) -> dict[str, Any]:
    """Self-serve sign-up: sign in, then create a company (becoming its Admin)."""
    await sign_in(client, db, email or unique_email("admin"))
    r = await client.post("/v1/orgs", json={"name": company, "your_name": "Ada Admin"})
    assert r.status_code == 201, r.text
    me: dict[str, Any] = r.json()
    return me


async def join_as(
    admin: httpx.AsyncClient, client: httpx.AsyncClient, db: Db, role: str
) -> dict[str, Any]:
    """The admin invites a new person with ``role``; they sign in and accept."""
    email = unique_email(role)
    r = await admin.post("/v1/team/invites", json={"email": email, "role": role})
    assert r.status_code == 201, r.text
    invite_token = latest_token(db, email, kind="team_invite")
    await sign_in(client, db, email)
    r = await client.post("/v1/team/invites/accept", json={"token": invite_token})
    assert r.status_code == 200, r.text
    me: dict[str, Any] = r.json()
    return me


async def company_with_roles(make: ClientFactory, db: Db) -> dict[str, httpx.AsyncClient]:
    """A fresh company with one signed-in client per role."""
    admin = make()
    await sign_up_company(admin, db)
    clients = {"admin": admin}
    for role in ("recruiter", "hiring_manager", "viewer"):
        clients[role] = make()
        await join_as(admin, clients[role], db, role)
    return clients
