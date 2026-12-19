import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

import { SESSION_COOKIES } from "@/lib/session-cookie";

/**
 * Send visitors without a session cookie to the sign-in page before rendering /app.
 * This is only a shortcut: the API checks the session on every request anyway.
 */
export function proxy(request: NextRequest) {
  if (SESSION_COOKIES.some((name) => request.cookies.has(name))) {
    return NextResponse.next();
  }
  const login = new URL("/login", request.url);
  login.searchParams.set("next", request.nextUrl.pathname + request.nextUrl.search);
  return NextResponse.redirect(login);
}

export const config = {
  matcher: "/app/:path*",
};
