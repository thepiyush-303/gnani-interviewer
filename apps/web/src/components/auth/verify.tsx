"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import type { MagicLinkInfo } from "@interviewer/ts-client";

import { Button } from "@/components/ui/button";
import { LinkButton } from "@/components/ui/link-button";
import { api, call, errorMessage } from "@/lib/client";

import { Centered } from "./centered";

/** D14: the link opens this page; signing in needs one click, so email scanners can't use it up. */
export function Verify() {
  const token = useSearchParams().get("token") ?? "";
  const router = useRouter();
  const malformed = token.length < 20;
  const [fetched, setInfo] = useState<MagicLinkInfo | null>(null);
  const info: MagicLinkInfo | null = malformed ? { status: "unknown", email: null } : fetched;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (malformed) return;
    call(api.POST("/v1/auth/magic-link/inspect", { body: { token } })).then(setInfo, (e) =>
      setError(errorMessage(e)),
    );
  }, [token, malformed]);

  async function continueSignIn() {
    setBusy(true);
    setError(null);
    try {
      const { me, next_path } = await call(api.POST("/v1/auth/verify", { body: { token } }));
      router.replace(next_path ?? (me.active_org ? "/app" : "/onboarding"));
    } catch (e) {
      setError(errorMessage(e));
      setBusy(false);
    }
  }

  if (!info) {
    return <Centered title="Checking your link…">{error && <p className="text-sm text-destructive">{error}</p>}</Centered>;
  }
  if (info.status !== "valid") {
    const why = {
      used: "This link was already used.",
      expired: "This link has expired (links last 15 minutes).",
      unknown: "This link isn't valid.",
    }[info.status];
    return (
      <Centered title="Link can't be used" description={why}>
        <LinkButton href="/login">Get a new link</LinkButton>
      </Centered>
    );
  }
  return (
    <Centered title="Sign in" description={<>Continue as <strong>{info.email}</strong>?</>}>
      <Button onClick={continueSignIn} disabled={busy}>
        {busy ? "Signing in…" : "Continue"}
      </Button>
      {error && <p className="text-sm text-destructive">{error}</p>}
    </Centered>
  );
}
