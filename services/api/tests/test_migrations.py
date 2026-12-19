from __future__ import annotations

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from pytest_postgresql.executors.proc import PostgreSQLExecutor
from sqlalchemy import create_engine
from tests.conftest import OWNER, OWNER_PW, Db, alembic_config, new_database, owner_conn

from interviewer_api.models import Base


def _tables(db: Db) -> set[str]:
    with owner_conn(db) as conn:
        rows = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
        ).fetchall()
    return {r[0] for r in rows}


def test_upgrade_downgrade_upgrade(pg: PostgreSQLExecutor) -> None:
    db = new_database(pg, "interviewer_migrations")
    cfg = alembic_config(db)
    command.upgrade(cfg, "head")
    assert "consents" in _tables(db)
    command.downgrade(cfg, "base")
    assert _tables(db) == {"alembic_version"}
    command.upgrade(cfg, "head")
    assert {"organizations", "audit_logs", "interview_versions"} <= _tables(db)


def test_orm_models_match_the_migrated_schema(db: Db) -> None:
    engine = create_engine(db.url("psycopg", OWNER, OWNER_PW))
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    engine.dispose()
    assert diff == [], f"ORM and migrations disagree: {diff}"
