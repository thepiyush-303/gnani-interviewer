/**
 * Typed client for the interviewer API.
 *
 * `schema.ts` is generated from `openapi.json` (`make gen`), which is generated from
 * the FastAPI app, whose plan types come from the Pydantic models in
 * `interviewer_common` (ADR 0003). Never edit `schema.ts` by hand: `make check-gen`
 * fails when it drifts from the Python source.
 */
import createClient from "openapi-fetch";

import type { components, paths } from "./schema";

export type { components, paths } from "./schema";

type Schemas = components["schemas"];

export type InterviewPlan = Schemas["InterviewPlan"];
export type ValidationReport = Schemas["ValidationReport"];
export type Issue = Schemas["Issue"];
export type LibraryTemplate = Schemas["LibraryTemplate"];
export type LibraryCompetency = Schemas["LibraryCompetency"];
export type LibraryQuestion = Schemas["LibraryQuestion"];

export type ApiClient = ReturnType<typeof createApiClient>;

export function createApiClient(baseUrl: string, init?: { fetch?: typeof fetch }) {
  return createClient<paths>({ baseUrl, ...init });
}
