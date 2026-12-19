# 0002. One monorepo: uv workspace for Python, pnpm workspace for TypeScript

- Status: Accepted
- Date: 2026-12-18

## Context

The platform has Python services (FastAPI API, later the voice agent and scoring
workers) and TypeScript apps (Next.js). The interview plan schema is shared by all of
them, so a change to it must land in every consumer in one review.

## Decision

- One repository. Python packages are members of a **uv workspace** (`packages/py-common`,
  `services/api`), with one lock file (`uv.lock`) and Python pinned to 3.12.
- TypeScript packages are members of a **pnpm workspace** (`apps/web`,
  `packages/ts-client`). pnpm is run through **corepack** at the version pinned in the
  root `package.json`, so contributors install nothing globally.
- A root `Makefile` is the one entry point (`make setup`, `make check`).

## Consequences

- Shared code is imported, not copied or published. A schema change and its consumers
  change in the same pull request.
- Two package managers to learn; the Makefile hides most of that.
- CI runs both toolchains on every change. When the repository grows, CI should run
  only the jobs affected by a change.
