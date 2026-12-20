import type { NextRequest } from "next/server";

import { apiBaseUrl } from "@/lib/api";
import { visitorForwardedFor } from "@/lib/forwarded-for";
import { SESSION_COOKIES } from "@/lib/session-cookie";

/**
 * Browser -> Next.js -> API (decisions.md Q15, T2).
 *
 * The browser only ever talks to this website, so the session cookie is a
 * first-party cookie and the API is never exposed to browsers directly. Only
 * `/api/v1/...` is forwarded, with only the headers the API needs: the session
 * cookie (not every cookie), Origin (checked by the API against cross-site
 * request forgery), the content type and the browser's address.
 */

const REQUEST_HEADERS = ["accept", "content-type", "origin", "user-agent", "x-candidate-token"];
const RESPONSE_HEADERS = ["content-type", "cache-control", "retry-after", "x-recording-failed-pieces"];
const SEGMENT = /^[A-Za-z0-9._~-]+$/;

async function forward(
  request: NextRequest,
  ctx: RouteContext<"/api/[...path]">,
): Promise<Response> {
  const { path } = await ctx.params;
  if (path[0] !== "v1" || !path.every((s) => SEGMENT.test(s) && s !== "..")) {
    return Response.json({ detail: { code: "not_found", message: "Not found." } }, { status: 404 });
  }
  const target = new URL(`/${path.join("/")}${request.nextUrl.search}`, apiBaseUrl());

  const headers = new Headers();
  for (const name of REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  const session = SESSION_COOKIES.map((name) => request.cookies.get(name))
    .filter((c) => c !== undefined)
    .map((c) => `${c.name}=${c.value}`)
    .join("; ");
  if (session) headers.set("cookie", session);
  // The visitor's address, as added by our own proxy (D16). The API trusts this
  // header only when it comes from this server.
  const forwardedFor = visitorForwardedFor(request.headers.get("x-forwarded-for"));
  if (forwardedFor) headers.set("x-forwarded-for", forwardedFor);

  const hasBody = !["GET", "HEAD"].includes(request.method);
  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method: request.method,
      headers,
      body: hasBody ? await request.arrayBuffer() : undefined,
      redirect: "manual",
      cache: "no-store",
      signal: AbortSignal.timeout(30_000),
    });
  } catch {
    return Response.json(
      { detail: { code: "api_unreachable", message: "The server can't be reached. Try again." } },
      { status: 502 },
    );
  }

  const out = new Headers();
  for (const name of RESPONSE_HEADERS) {
    const value = upstream.headers.get(name);
    if (value) out.set(name, value);
  }
  for (const cookie of upstream.headers.getSetCookie()) out.append("set-cookie", cookie);
  const empty = upstream.status === 204 || upstream.status === 304;
  return new Response(empty ? null : upstream.body, { status: upstream.status, headers: out });
}

export { forward as DELETE, forward as GET, forward as PATCH, forward as POST, forward as PUT };
