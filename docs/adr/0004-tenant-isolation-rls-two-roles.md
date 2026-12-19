# 0004. Tenant isolation with Postgres row-level security and two roles

- Status: Accepted
- Date: 2026-12-18

## Context

Every customer organisation's candidates, recordings and scores must be invisible to
every other organisation. A forgotten `WHERE org_id = ...` in application code must not
become a data leak.

## Decision

- Every tenant table has an `org_id` column and a row-level security policy comparing
  it with `app_current_org()`, which reads the transaction-local setting `app.org_id`.
  Policies have both `USING` and `WITH CHECK`, so a tenant can neither read nor write
  another tenant's rows.
- The API sets the context with `tenant_session(sessions, org_id)`, which runs
  `set_config('app.org_id', ..., true)` inside the transaction. The setting ends with the
  transaction, so a pooled connection never carries one organisation's context into the
  next request. With no context, tenant tables appear empty.
- **Two database roles.** The owner role owns the schema and runs migrations; it bypasses
  RLS because RLS is enabled but not forced. The runtime role `interviewer_app` is
  `NOBYPASSRLS`, not a superuser, and has data rights only.
- Privileges for the runtime role are re-applied after every migration
  (`grant_runtime_privileges`, called from `alembic/env.py`), so new tables are covered
  without anyone remembering to grant them.
- Exceptions, both deliberate: platform consent notices (`notice_versions.org_id IS NULL`)
  are readable by every tenant but writable by none; platform audit events
  (`audit_logs.org_id IS NULL`) may be written from any context but read by none.

## Consequences

- Isolation is tested at the database (`services/api/tests/test_db_security.py`), connecting
  as the runtime role.
- Cross-tenant work (platform admin, analytics) needs the owner role or a dedicated
  role, which is a visible, reviewable choice.
- `INSERT ... RETURNING` is checked against the read policy. Audit writes use a plain
  `INSERT` (see `record_audit`), because tenants may write platform events they can't read.
