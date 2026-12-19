# 0006. Audit log, consent ledger and published plans are append-only

- Status: Accepted
- Date: 2026-12-18

## Context

When a candidate or regulator asks "what did they consent to, under which notice, and
which plan scored them?", the answer must come from records nobody could have edited.

## Decision

- `audit_logs` and `consents` are **append-only**; `interview_versions` and
  `notice_versions` are **immutable** once written. A consent withdrawal is a new row with
  `kind = 'withdraw'`; an edited plan is a new version.
- Enforcement has two independent layers:
  1. Triggers that call `forbid_mutation()` on `UPDATE`, `DELETE` (per row) and
     `TRUNCATE` (per statement). Triggers fire for **every** role, the owner included.
  2. The runtime role has no `UPDATE`, `DELETE` or `TRUNCATE` privilege on these tables.

## Consequences

- Legally required erasure (for example a DPDP deletion request) is done by
  crypto-shredding (ADR 0005), not by deleting rows, where possible. Where rows must go,
  an owner-role maintenance job disables the trigger inside a reviewed, audited
  transaction. That procedure will get its own ADR before it is first needed.
- Deleting an organisation cascades into these tables and is therefore blocked by the
  triggers. Organisation deletion will be designed with that erasure procedure.
- Mistakes are corrected by adding rows, never by editing them.
