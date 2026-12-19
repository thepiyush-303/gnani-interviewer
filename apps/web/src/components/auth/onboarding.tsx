"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import type { Me } from "@interviewer/ts-client";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError, api, call, errorMessage } from "@/lib/client";

import { Centered } from "./centered";

/** Self-serve sign-up (D3): create the company; you become its Admin. */
export function Onboarding() {
  const router = useRouter();
  const another = useSearchParams().get("another") === "1";
  const [me, setMe] = useState<Me | null>(null);
  const [yourName, setYourName] = useState("");
  const [company, setCompany] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    call(api.GET("/v1/me")).then(
      (m) => {
        if (m.active_org && !another) {
          router.replace("/app");
          return;
        }
        setMe(m);
        setYourName(m.user.name ?? "");
      },
      (e) => {
        if (e instanceof ApiError && e.status === 401) router.replace("/login?next=/onboarding");
        else setError(errorMessage(e));
      },
    );
  }, [router, another]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await call(
        api.POST("/v1/orgs", { body: { name: company, your_name: yourName.trim() || undefined } }),
      );
      router.replace("/app");
    } catch (e) {
      setError(errorMessage(e));
      setBusy(false);
    }
  }

  if (!me) return <Centered title="Loading…">{error && <p className="text-sm text-destructive">{error}</p>}</Centered>;
  return (
    <Centered
      title={another ? "Create another company" : "Create your company"}
      description={`Signed in as ${me.user.email}. You'll be the company's Admin and can invite your team next. Joining an existing company instead? Ask its Admin for an invitation.`}
    >
      <form onSubmit={submit} className="flex flex-col gap-3">
        <Label htmlFor="your-name">Your name</Label>
        <Input id="your-name" value={yourName} onChange={(e) => setYourName(e.target.value)} maxLength={80} />
        <Label htmlFor="company">Company name</Label>
        <Input id="company" required minLength={2} maxLength={80} value={company} onChange={(e) => setCompany(e.target.value)} />
        <Button type="submit" disabled={busy}>
          {busy ? "Creating…" : "Create company"}
        </Button>
      </form>
      {error && <p className="text-sm text-destructive">{error}</p>}
    </Centered>
  );
}
