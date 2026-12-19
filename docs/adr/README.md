# Architecture decision records

Short records of decisions that are expensive to reverse. One file per decision,
numbered, never rewritten: a changed decision gets a new ADR that supersedes the old one.

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-use-adrs.md) | Record architecture decisions as ADRs | Accepted |
| [0002](0002-monorepo-uv-pnpm.md) | One monorepo: uv workspace for Python, pnpm workspace for TypeScript | Accepted |
| [0003](0003-pydantic-plan-schema-source-of-truth.md) | The Pydantic Interview Plan model is the single source of truth | Accepted |
| [0004](0004-tenant-isolation-rls-two-roles.md) | Tenant isolation with Postgres row-level security and two roles | Accepted |
| [0005](0005-envelope-encryption-blind-index.md) | Envelope encryption per organisation, blind index for lookups | Accepted |
| [0006](0006-append-only-audit-and-consent.md) | Audit log, consent ledger and published plans are append-only | Accepted |
