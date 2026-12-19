# Interviewer

An AI voice interviewer for hiring teams: set up a role, share a link, review evidence-backed
results. [idea.md](idea.md) has the research and the phase plan, [decisions.md](decisions.md)
the product decisions, and [docs/adr/](docs/adr/README.md) the engineering ones.

**Status: Stage 0 foundations.** Built so far:
- the Interview Plan schema and its validators;
- a starter competency and question library for software engineering, customer support and
  campus freshers;
- consent profiles;
- a database with tenant isolation, an append-only audit log and consent ledger, and encrypted
  candidate data;
- an API that serves the library and validates plans, a web app shell, and generated TypeScript types.

There is no recruiter login, interview editor or voice yet.

## Layout

```
packages/py-common/   interviewer_common: plan schema + validation, library, consent, crypto
services/api/         interviewer_api: FastAPI app, SQLAlchemy models, Alembic migrations
packages/ts-client/   TypeScript types + client generated from the API's OpenAPI document
apps/web/             Next.js app (App Router, Tailwind)
scripts/              local setup helpers (db_setup.py, init_env.py)
infra/                docker-compose.yml for later phases (untested)
docs/adr/             architecture decision records
```

## Prerequisites

- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- Node.js 22 or later; pnpm runs through corepack, so you don't install it
- PostgreSQL 16, with the server binaries in `/usr/lib/postgresql/*/bin` (Ubuntu's `postgresql`
  package). Tests start their own throwaway server from these binaries; set `PG_CTL` if yours
  are elsewhere.

## Quickstart

```bash
# One time: give your OS user a Postgres role that can create the database and the
# app's restricted runtime role.
sudo -u postgres createuser --createdb --createrole $USER

make setup      # uv sync + pnpm install
make env        # writes .env with fresh local keys and a random runtime DB password
make db-setup   # creates the runtime role `interviewer_app` and the `interviewer` database
make migrate    # applies migrations as your (owner) role

make dev-api    # http://127.0.0.1:8000/docs
make dev-web    # http://localhost:3000/dev/status (second terminal)
```

Build a plan from a starter template (the response includes its validation report):

```bash
curl -s localhost:8000/v1/interview-plans/from-template \
  -H 'content-type: application/json' -d '{"template_id": "backend_engineer_sde2"}'
```

## Everyday commands

| Command | What it does |
|---|---|
| `make test` | All Python tests. Database tests start a throwaway Postgres server |
| `make lint` | ruff, mypy (strict), ESLint, TypeScript |
| `make gen` | Regenerate the JSON Schema, OpenAPI document and TypeScript types after changing a Pydantic model |
| `make check-gen` | Fail if those generated files are stale (CI runs this) |
| `make check` | lint + test + check-gen |

## How the pieces fit

- **One plan schema** ([ADR 0003](docs/adr/0003-pydantic-plan-schema-source-of-truth.md)).
  Pydantic models in `interviewer_common.plan` generate the JSON Schema, which feeds the OpenAPI
  document, which feeds the TypeScript types. Change the Python, run `make gen`, and commit
  all of them.
- **Two database roles** ([ADR 0004](docs/adr/0004-tenant-isolation-rls-two-roles.md)).
  Migrations run as the owner (`DATABASE_URL_OWNER`). The API connects as `interviewer_app`
  (`DATABASE_URL_APP`), which can't bypass row-level security. Query tenant data only inside
  `tenant_session(sessions, org_id)`.
- **Encrypted personal data** ([ADR 0005](docs/adr/0005-envelope-encryption-blind-index.md)).
  `KEK_B64` in `.env` protects every organisation's data key. Losing it makes stored
  candidate data unreadable, so don't regenerate `.env` on a database you want to keep.
- **Append-only records** ([ADR 0006](docs/adr/0006-append-only-audit-and-consent.md)).
  Database triggers reject `UPDATE`, `DELETE` and `TRUNCATE` on `audit_logs`, `consents`,
  `interview_versions` and `notice_versions`, even for the owner.

## Library content status

Every competency, question and template in `packages/py-common/src/interviewer_common/library/data/`
is `status: draft`: written from published structured-interview practice, but not yet reviewed
by an industrial-organisational psychologist or piloted ([decisions.md](decisions.md), question 10).
Don't use scores from it for real hiring decisions until it is.
