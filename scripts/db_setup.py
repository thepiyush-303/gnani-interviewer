"""Create the runtime role and the database for local development (ADR 0004).

Run as the owner role (``DATABASE_URL_OWNER``), which needs CREATEDB and
CREATEROLE. On a fresh Ubuntu Postgres, once:

    sudo -u postgres createuser --createdb --createrole $USER

The runtime role's name, password and database all come from
``DATABASE_URL_APP``, so this script, Alembic and the API never disagree.
Safe to run repeatedly: it re-applies the password and changes nothing else.
"""

from __future__ import annotations

import sys

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from interviewer_api.dbadmin import ensure_database, ensure_runtime_role
from interviewer_api.settings import ApiSettings


def main() -> int:
    settings = ApiSettings()
    owner_url = make_url(settings.database_url_owner)
    app_url = settings.app_url
    if owner_url.database != app_url.database:
        print(
            f"DATABASE_URL_OWNER uses database {owner_url.database!r} but DATABASE_URL_APP "
            f"uses {app_url.database!r}; they must match.",
            file=sys.stderr,
        )
        return 2
    if not app_url.password:
        print("DATABASE_URL_APP has no password for the runtime role.", file=sys.stderr)
        return 2
    if settings.environment == "dev" and app_url.password == "change-me-dev-only":
        print("note: using the placeholder runtime password; `make env` generates a real one.")

    admin = create_engine(owner_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            ensure_runtime_role(conn, settings.app_db_role, app_url.password)
            created = ensure_database(conn, str(app_url.database))
    except OperationalError as exc:
        print(
            "Could not connect as the owner role. If your OS user has no Postgres role yet, run\n"
            "    sudo -u postgres createuser --createdb --createrole $USER\n"
            f"({exc.orig})",
            file=sys.stderr,
        )
        return 1
    finally:
        admin.dispose()

    state = "created" if created else "already exists"
    print(f"role {settings.app_db_role}: ready; database {app_url.database}: {state}")
    print("next: make migrate")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
