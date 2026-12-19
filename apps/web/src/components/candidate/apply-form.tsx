"use client";

import { useParams, useRouter } from "next/navigation";
import Script from "next/script";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import type { PublicInterview } from "@interviewer/ts-client";

import { useTheme } from "@/components/theme/theme";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, call, errorMessage } from "@/lib/client";

import { CandidateShell } from "./candidate-shell";

/**
 * Cloudflare Turnstile (D39). Without NEXT_PUBLIC_TURNSTILE_SITE_KEY this is
 * Cloudflare's public test key, which always passes: fine on a developer's machine,
 * and the API refuses to start in production without the matching real secret.
 */
const SITE_KEY = process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY ?? "1x00000000000000000000AA";

type TurnstileApi = {
  render: (el: HTMLElement, options: Record<string, unknown>) => string;
  reset: (id: string) => void;
  remove: (id: string) => void;
};
declare global {
  interface Window {
    turnstile?: TurnstileApi;
  }
}

function Turnstile({ onToken }: { onToken: (token: string) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const [loaded, setLoaded] = useState(() => typeof window !== "undefined" && !!window.turnstile);
  const theme = useTheme();

  useEffect(() => {
    if (!loaded || !box.current || !window.turnstile) return;
    const id = window.turnstile.render(box.current, {
      sitekey: SITE_KEY,
      theme,
      callback: onToken,
      "expired-callback": () => onToken(""),
      "error-callback": () => onToken(""),
    });
    return () => window.turnstile?.remove(id);
  }, [loaded, onToken, theme]);

  return (
    <>
      <Script src="https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit" onReady={() => setLoaded(true)} />
      <div ref={box} className="min-h-[65px]" />
    </>
  );
}

/** /apply/[slug]: the public link (D37). Candidates sign up and get their own link. */
export function ApplyForm() {
  const { slug } = useParams<{ slug: string }>();
  const router = useRouter();
  const [info, setInfo] = useState<PublicInterview | null>(null);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [check, setCheck] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [emailed, setEmailed] = useState(false);
  const onToken = useCallback((token: string) => setCheck(token), []);

  useEffect(() => {
    call(api.POST("/v1/public/interview", { body: { slug } })).then(setInfo, () => setInfo({ open: false }));
  }, [slug]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const out = await call(api.POST("/v1/public/register", { body: { slug, name, email, turnstile_token: check } }));
      if (out.status === "created" && out.token) {
        router.push(`/i/${out.token}`);
        return;
      }
      setEmailed(true);
    } catch (e) {
      setError(errorMessage(e));
      setCheck("");
    }
    setBusy(false);
  }

  if (!info) {
    return (
      <CandidateShell>
        <p className="text-muted-foreground">Loading…</p>
      </CandidateShell>
    );
  }
  if (!info.open) {
    return (
      <CandidateShell>
        <Card>
          <CardHeader>
            <CardTitle className="text-heading">This interview isn&apos;t taking sign-ups</CardTitle>
            <CardDescription>The link may be closed or mistyped. Contact the company that shared it.</CardDescription>
          </CardHeader>
        </Card>
      </CandidateShell>
    );
  }

  return (
    <CandidateShell company={info.company}>
      <section className="flex flex-col gap-2 pt-4">
        <h1 className="text-title">
          Interview for {info.role} at {info.company}
        </h1>
        <p className="text-subtle">
          An interview with an AI interviewer, by voice in your browser, about {info.duration_min} minutes. Sign up to get
          your own link; the next page explains everything before anything starts.
        </p>
      </section>
      <Card>
        <CardHeader>
          <CardTitle>{emailed ? "Check your email" : "Sign up"}</CardTitle>
          <CardDescription>
            {emailed
              ? `${email} already has a link for this interview, so we've emailed it there.`
              : `${info.company} receives your name and email.`}
          </CardDescription>
        </CardHeader>
        {!emailed && (
          <CardContent>
            <form onSubmit={submit} className="flex max-w-md flex-col gap-4">
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="apply-name">Full name</Label>
                <Input id="apply-name" required maxLength={120} autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} />
              </div>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="apply-email">Email</Label>
                <Input id="apply-email" type="email" required autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} />
              </div>
              <Turnstile onToken={onToken} />
              {error && <p className="text-sm text-destructive">{error}</p>}
              <div>
                <Button type="submit" disabled={busy || !check}>
                  {busy ? "Signing up…" : "Continue"}
                </Button>
              </div>
            </form>
          </CardContent>
        )}
      </Card>
    </CandidateShell>
  );
}
