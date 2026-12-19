"""Alembic environment: runs migrations as the owner role (sync psycopg driver).

After migrating, grants the runtime role its privileges so they always match
the current schema (see interviewer_api.dbadmin).
"""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from interviewer_api.dbadmin import grant_runtime_privileges, role_exists
from interviewer_api.models import Base
from interviewer_api.settings import ApiSettings

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
settings = ApiSettings()


def _url() -> str:
    return config.get_main_option("sqlalchemy.url") or settings.database_url_owner


def _app_role() -> str:
    return str(config.attributes.get("app_role", settings.app_db_role))


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
            role = _app_role()
            if role_exists(connection, role):
                grant_runtime_privileges(connection, role)
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
