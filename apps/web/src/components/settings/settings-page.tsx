"use client";

import { useEffect, useState, type FormEvent } from "react";
import { toast } from "sonner";

import type { AssistantStatus } from "@interviewer/ts-client";

import { useMe } from "@/components/app/me-context";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, call, errorMessage } from "@/lib/client";
import { ROLE_LABEL } from "@/lib/labels";

export function SettingsPage() {
  const { me, setMe } = useMe();
  const [name, setName] = useState(me.user.name ?? "");
  const [busy, setBusy] = useState(false);

  async function saveName(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      setMe(await call(api.PATCH("/v1/me", { body: { name } })));
      toast.success("Your name was saved.");
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex max-w-2xl flex-col gap-6">
      <h1 className="text-title">Settings</h1>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">You</CardTitle>
          <CardDescription>
            {me.user.email} · {me.active_org ? ROLE_LABEL[me.active_org.role] : ""} in {me.active_org?.name}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={saveName} className="flex items-end gap-3">
            <div className="flex flex-1 flex-col gap-1.5">
              <Label htmlFor="my-name">Your name</Label>
              <Input id="my-name" required maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <Button type="submit" disabled={busy}>
              Save
            </Button>
          </form>
        </CardContent>
      </Card>
      <CompanyCard key={me.active_org?.id} />
      <AiCard key={`ai-${me.active_org?.id}`} />
    </div>
  );
}

const MODE_TEXT: Record<AssistantStatus["mode"], string> = {
  ai: "On",
  fake: "Test mode (sample replies, no AI)",
  library_only: "Not set up: drafts come from the starter library",
};

function tokens(n: number): string {
  return n >= 1_000_000 ? `${(n / 1_000_000).toFixed(1)}M` : n >= 1_000 ? `${(n / 1_000).toFixed(1)}k` : String(n);
}

/** The AI assistant: on or off, today's allowance and token use (decisions.md D21-D23). */
function AiCard() {
  const [status, setStatus] = useState<AssistantStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    call(api.GET("/v1/assistant/status")).then(setStatus, (e) => setError(errorMessage(e)));
  }, []);
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">AI assistant</CardTitle>
        <CardDescription>Drafts interview plans from job descriptions and makes changes you ask for.</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3 text-sm">
        {error && <p className="text-destructive">{error}</p>}
        {status && (
          <>
            <dl className="grid grid-cols-[10rem_1fr] gap-x-4 gap-y-1.5">
              <dt className="text-muted-foreground">Status</dt>
              <dd>{MODE_TEXT[status.mode]}</dd>
              {status.model && (
                <>
                  <dt className="text-muted-foreground">Model</dt>
                  <dd>
                    <code className="text-micro">{status.model}</code>
                  </dd>
                </>
              )}
              <dt className="text-muted-foreground">Drafts, last 24 hours</dt>
              <dd>
                {status.drafts.used} of {status.drafts.limit}
              </dd>
              <dt className="text-muted-foreground">Chat edits, last 24 hours</dt>
              <dd>
                {status.chat_edits.used} of {status.chat_edits.limit}
              </dd>
              <dt className="text-muted-foreground">Tokens, last 24 hours</dt>
              <dd>
                {tokens(status.usage_24h.input_tokens)} in · {tokens(status.usage_24h.output_tokens)} out ·{" "}
                {tokens(status.usage_24h.cache_read_tokens)} from cache
              </dd>
              <dt className="text-muted-foreground">Tokens, last 30 days</dt>
              <dd>
                {tokens(status.usage_30d.input_tokens)} in · {tokens(status.usage_30d.output_tokens)} out ·{" "}
                {status.usage_30d.runs} AI requests
              </dd>
            </dl>
            <p className="text-xs text-muted-foreground">{status.reason}</p>
            <p className="text-xs text-muted-foreground">
              The limits are per company and roll over continuously. Drafts made without AI don&apos;t count.
            </p>
          </>
        )}
      </CardContent>
    </Card>
  );
}

function CompanyCard() {
  const { me, can, refresh } = useMe();
  const [company, setCompany] = useState(me.active_org?.name ?? "");
  const [busy, setBusy] = useState(false);

  async function saveCompany(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      await call(api.PATCH("/v1/org", { body: { name: company } }));
      await refresh();
      toast.success("Company name was saved.");
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Company</CardTitle>
        <CardDescription>{can("org.manage") ? "Only Admins can change this." : "Ask an Admin to change this."}</CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={saveCompany} className="flex items-end gap-3">
          <div className="flex flex-1 flex-col gap-1.5">
            <Label htmlFor="company-name">Company name</Label>
            <Input
              id="company-name"
              required
              minLength={2}
              maxLength={80}
              value={company}
              disabled={!can("org.manage")}
              onChange={(e) => setCompany(e.target.value)}
            />
          </div>
          {can("org.manage") && (
            <Button type="submit" disabled={busy}>
              Save
            </Button>
          )}
        </form>
      </CardContent>
    </Card>
  );
}
