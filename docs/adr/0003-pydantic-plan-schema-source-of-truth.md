# 0003. The Pydantic Interview Plan model is the single source of truth

- Status: Accepted
- Date: 2026-12-18

## Context

The Interview Plan (decisions.md Q1) is read by the recruiter UI, validated by the API,
executed by the voice agent and used by scoring. If each layer defined its own copy, the
copies would drift and an interview could run on a plan the editor never showed.

## Decision

- The plan is defined once, as Pydantic v2 models in `interviewer_common.plan`
  (`extra="forbid"`, `schema_version: 1`).
- Everything else is **generated**: JSON Schema
  (`packages/py-common/schema/interview-plan.v1.schema.json`), the API's OpenAPI document,
  and TypeScript types (`packages/ts-client/src/schema.ts`). Never edit them by hand.
- `make check-gen` (and CI) regenerates them and fails on any difference.
- Rules that span fields (weights sum to 100, the time budget fits, protected-topic
  questions) live in `validate_plan`, which returns `Issue` objects with a code, severity
  and path. Errors block publishing; warnings need acknowledgement.
- A breaking change to the plan is a new `schema_version` with a migration, because
  published plans are immutable (ADR 0006).

## Consequences

- The TypeScript UI gets exact types for free, but only for what JSON Schema can express.
  Cross-field rules are enforced by calling `POST /v1/interview-plans/validate`, not in
  TypeScript.
- The API is generated with `separate_input_output_schemas=False` so each model appears
  once in OpenAPI.
