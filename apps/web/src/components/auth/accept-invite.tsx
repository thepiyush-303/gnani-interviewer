"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import type { InviteInfo, Me } from "@interviewer/ts-client";

import { Button } from "@/components/ui/button";
import { LinkButton } from "@/components/ui/link-button";
import { ApiError, api, call, errorMessage } from "@/lib/client";
import { ROLE_LABEL } from "@/lib/labels";

import { Centered } from "./centered";

export function AcceptInvite() {
  const token = useSearchParams().get("token") ?? "";
  const router = useRouter();
  const malformed = token.length < 20;
  const [fetched, setInfo] = useState<InviteInfo | null>(null);
  const info: InviteInfo | null = malformed ? { status: "unknown" } : fetched;
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (malformed) {
      return;
    }
    call(api.POST("/v1/team/invites/inspect", { body: { token } })).then(setInfo, (e) =>
      setError(errorMessage(e)),
    );
    call(api.GET("/v1/me")).then(setMe, (e) => {
      if (e instanceof ApiError && e.status === 401) setMe(null);
      else setError(errorMessage(e));
    });
  }, [token, malformed]);

  async function accept() {
    setBusy(true);
    setError(null);
    try {
      await call(api.POST("/v1/team/invites/accept", { body: { token } }));
      router.replace("/app");
    } catch (e) {
      setError(errorMessage(e));
      setBusy(false);
    }
  }

  async function switchAccount() {
    await call(api.POST("/v1/auth/logout")).catch(() => undefined);
    setMe(null);
  }

  if (!info || me === undefined) {
    return <Centered title="Loading invitation…">{error && <p className="text-sm text-destructive">{error}</p>}</Centered>;
  }
  if (info.status !== "valid") {
    const why = {
      accepted: "This invitation was already accepted.",
      revoked: "This invitation was withdrawn. Ask the Admin for a new one.",
      expired: "This invitation has expired (invitations last 7 days). Ask the Admin for a new one.",
      unknown: "This invitation link isn't valid.",
    }[info.status];
    return (
      <Centered title="Invitation can't be used" description={why}>
        <LinkButton href="/app" variant="outline">Go to the app</LinkButton>
      </Centered>
    );
  }

  const here = `/invite?token=${encodeURIComponent(token)}`;
  return (
    <Centered
      title={`Join ${info.org_name}`}
      description={<>You&apos;re invited as <strong>{ROLE_LABEL[info.role!]}</strong>, for <strong>{info.email}</strong>.</>}
    >
      {me === null ? (
        <LinkButton href={`/login?next=${encodeURIComponent(here)}&email=${encodeURIComponent(info.email ?? "")}`}>
          Sign in as {info.email} to accept
        </LinkButton>
      ) : me.user.email !== info.email ? (
        <>
          <p className="text-sm">
            You&apos;re signed in as <strong>{me.user.email}</strong>, but this invitation is for{" "}
            <strong>{info.email}</strong>.
          </p>
          <Button variant="outline" onClick={switchAccount}>
            Sign out and use {info.email}
          </Button>
        </>
      ) : (
        <Button onClick={accept} disabled={busy}>
          {busy ? "Joining…" : "Accept invitation"}
        </Button>
      )}
      {error && <p className="text-sm text-destructive">{error}</p>}
    </Centered>
  );
}
