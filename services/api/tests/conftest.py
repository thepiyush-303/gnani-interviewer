"""Test database: a throwaway PostgreSQL server started from the installed binaries.

Roles mirror production (ADR 0004): ``interviewer_owner`` owns the schema and
runs migrations; ``interviewer_app`` is the NOBYPASSRLS runtime role.
"""

from __future__ import annotations

import glob
import os
import re
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
import psycopg
import pytest
from alembic import command
from alembic.config import Config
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
    )


@pytest.fixture
async def client(settings: ApiSettings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await app.state.engine.dispose()
