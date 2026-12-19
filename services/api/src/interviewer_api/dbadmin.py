"""Role and privilege management (ADR 0004).

* The **owner** role owns the schema and runs migrations.
* The **runtime** role (``interviewer_app``) is ``NOBYPASSRLS`` and gets data
  access only. ``grant_runtime_privileges`` runs after every migration (from
  ``alembic/env.py``), so privileges always converge on what's below,
  including for tables added later.
"""

from __future__ import annotations

import re

from sqlalchemy import Connection, text

from interviewer_api.models import (
    APPEND_ONLY_TABLES,
    IMMUTABLE_TABLES,
    SECURITY_DEFINER_FUNCTIONS,
)

_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def ident(name: str) -> str:
    """Quote a role or database name after checking it is a plain identifier."""
    if not _NAME.match(name):
        raise ValueError(f"unsafe identifier: {name!r}")
    return f'"{name}"'


def literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def role_exists(conn: Connection, role: str) -> bool:
    found = conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).first()
    return found is not None


def database_exists(conn: Connection, name: str) -> bool:
    found = conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}).first()
    return found is not None


def ensure_runtime_role(conn: Connection, role: str, password: str) -> None:
    """Create the runtime login role, or reset its password. Needs CREATEROLE.

    Only superusers may name SUPERUSER or BYPASSRLS in ALTER ROLE (even to keep the
    value), so an existing role is updated with LOGIN/PASSWORD and then checked.
    """
    if not role_exists(conn, role):
        conn.execute(
            text(
                f"CREATE ROLE {ident(role)} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB "
                f"NOCREATEROLE PASSWORD {literal(password)}"
            )
        )
        return
    conn.execute(text(f"ALTER ROLE {ident(role)} LOGIN PASSWORD {literal(password)}"))
    row = conn.execute(
        text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = :r"), {"r": role}
    ).one()
    if row.rolsuper or row.rolbypassrls:
        raise RuntimeError(
            f"role {role} can bypass row-level security; recreate it without SUPERUSER/BYPASSRLS"
        )


def ensure_database(conn: Connection, name: str) -> bool:
    """Create the database owned by the current role. Needs an AUTOCOMMIT connection."""
    if database_exists(conn, name):
        return False
    conn.execute(text(f"CREATE DATABASE {ident(name)}"))
    return True


def grant_runtime_privileges(conn: Connection, role: str) -> None:
    r = ident(role)
    conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {r}"))
    conn.execute(
        text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {r}")
    )
    conn.execute(text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {r}"))
    for table in (*APPEND_ONLY_TABLES, *IMMUTABLE_TABLES):
        # Triggers already block these; revoking is a second, independent layer.
        if _table_exists(conn, table):
            conn.execute(text(f"REVOKE UPDATE, DELETE, TRUNCATE ON {ident(table)} FROM {r}"))
    if _table_exists(conn, "alembic_version"):
        conn.execute(text(f"REVOKE ALL ON alembic_version FROM {r}"))
    for signature in SECURITY_DEFINER_FUNCTIONS:
        # Revoked from PUBLIC in the migration; only the runtime role may call them.
        if _function_exists(conn, signature):
            conn.execute(text(f"GRANT EXECUTE ON FUNCTION {signature} TO {r}"))


def _table_exists(conn: Connection, table: str) -> bool:
    """False after a downgrade has dropped it (grants run after every migration)."""
    found = conn.execute(text("SELECT to_regclass(:name)"), {"name": f"public.{table}"})
    return found.scalar() is not None


def _function_exists(conn: Connection, signature: str) -> bool:
    found = conn.execute(text("SELECT to_regprocedure(:sig)"), {"sig": f"public.{signature}"})
    return found.scalar() is not None
