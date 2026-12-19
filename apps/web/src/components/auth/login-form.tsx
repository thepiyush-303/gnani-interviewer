"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import type { AuthConfig, MemberRole } from "@interviewer/ts-client";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { api, call, errorMessage } from "@/lib/client";
import { ROLE_LABEL } from "@/lib/labels";

import { Centered } from "./centered";

export function LoginForm() {
  const params = useSearchParams();
  const router = useRouter();
  const next = params.get("next") ?? undefined;
  const [email, setEmail] = useState(params.get("email") ?? "");
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [config, setConfig] = useState<AuthConfig | null>(null);

  useEffect(() => {
    call(api.GET("/v1/auth/config")).then(setConfig, () => setConfig(null));
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await call(api.POST("/v1/auth/magic-link", { body: { email, next } }));
      setSent(true);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  async function demo(role: MemberRole) {
    setBusy(true);
    setError(null);
    try {
      await call(api.POST("/v1/dev/demo-login", { body: { role } }));
      router.push(next && next.startsWith("/") && !next.startsWith("//") ? next : "/app");
    } catch (e) {
      setError(errorMessage(e));
      setBusy(false);
    }
  }

  return (
    <Centered
      title="Sign in or sign up"
      description="We'll email you a one-time sign-in link. No password needed. New here? The same link creates your account."
    >
      {sent ? (
        <Alert>
          <AlertDescription>
            Check your inbox: a sign-in link for <strong>{email}</strong> is on its way. It works once and
            expires in 15 minutes.
            {config?.dev_outbox && (
              <>
                {" "}
                In development, emails arrive in the{" "}
                <Link href="/dev/outbox" className="underline underline-offset-4">
                  developer outbox
                </Link>
                .
              </>
            )}
          </AlertDescription>
        </Alert>
      ) : (
        <form onSubmit={submit} className="flex flex-col gap-3">
          <Label htmlFor="email">Work email</Label>
          <Input
            id="email"
            type="email"
            required
            autoComplete="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="you@company.com"
          />
          <Button type="submit" disabled={busy}>
            {busy ? "Sending…" : "Email me a sign-in link"}
          </Button>
        </form>
      )}
      {error && <p className="text-sm text-destructive">{error}</p>}

      {config?.demo_login && (
        <>
          <Separator />
          <div className="flex flex-col gap-2">
            <p className="text-sm font-medium">Development only: demo sign-in</p>
            <p className="text-xs text-muted-foreground">
              Opens the pre-filled Demo Company as one of its four users, so you can try every role
              without email. Removed before launch.
            </p>
            <div className="grid grid-cols-2 gap-2">
              {config.demo_roles.map((role) => (
                <Button key={role} variant="outline" disabled={busy} onClick={() => demo(role)}>
                  {ROLE_LABEL[role]}
                </Button>
              ))}
            </div>
          </div>
        </>
      )}
    </Centered>
  );
}
