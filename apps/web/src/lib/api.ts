import "server-only";

import { createApiClient } from "@interviewer/ts-client";

/** Base URL of the FastAPI service, read at request time on the server. */
export function apiBaseUrl(): string {
  return process.env.API_BASE_URL ?? "http://127.0.0.1:8000";
}

export function serverApi() {
  return createApiClient(apiBaseUrl());
}
