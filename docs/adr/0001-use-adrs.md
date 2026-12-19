# 0001. Record architecture decisions as ADRs

- Status: Accepted
- Date: 2026-12-18

## Context

`decisions.md` records product decisions as questions and answers. Engineering choices
(how tenants are isolated, how personal data is encrypted) need a home that code can
point at and that survives the product discussion moving on.

## Decision

Keep architecture decision records in `docs/adr/`, numbered, in the format Status,
Context, Decision, Consequences. Code comments cite them (`ADR 0004`). A reversed decision
gets a new ADR marked "Supersedes 000N"; the old one is marked "Superseded by".

## Consequences

Reviewers can ask "which ADR covers this?" for anything structural. ADRs stay short;
the detail lives in code and tests.
