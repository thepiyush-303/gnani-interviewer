import { createApiClient, type ApiErrorDetail } from "@interviewer/ts-client";

/** Browser-side API client. Calls go to this website's /api bridge (T2). */
export const api = createApiClient("/api");

/** A failed API call, with the API's `{code, message}` when it sent one. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly detail: Partial<ApiErrorDetail> = {},
  ) {
    super(message);
  }
}

type Result<T> = { data?: T; error?: unknown; response: Response };

function describe(status: number, error: unknown): ApiError {
  const detail = (error as { detail?: unknown } | undefined)?.detail;
  if (detail && typeof detail === "object" && !Array.isArray(detail) && "message" in detail) {
    const d = detail as ApiErrorDetail;
    return new ApiError(status, d.code ?? "error", d.message, d);
  }
  if (Array.isArray(detail)) {
    // FastAPI request validation: [{loc, msg}, ...]
    const first = detail[0] as { loc?: unknown[]; msg?: string } | undefined;
    const field = first?.loc?.filter((p) => p !== "body").join(".");
    return new ApiError(status, "invalid_request", field ? `${field}: ${first?.msg}` : (first?.msg ?? "Invalid request."));
  }
  if (typeof detail === "string") return new ApiError(status, "error", detail);
  return new ApiError(status, "error", `Request failed (${status}).`);
}

/** Await an openapi-fetch call and return its data, or throw an ApiError. */
export async function call<T>(request: Promise<Result<T>>): Promise<T> {
  let result: Result<T>;
  try {
    result = await request;
  } catch {
    throw new ApiError(0, "network", "Can't reach the server. Check your connection.");
  }
  if (!result.response.ok) throw describe(result.response.status, result.error);
  return result.data as T;
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}
