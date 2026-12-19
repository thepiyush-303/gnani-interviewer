"use client";

import { useEffect, useState } from "react";

import type { OutboxEmail } from "@interviewer/ts-client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { api, call, errorMessage } from "@/lib/client";
import { formatDate } from "@/lib/labels";

/** T3: in development, emails "arrive" here instead of a real inbox. */
export function Outbox() {
  const [mails, setMails] = useState<OutboxEmail[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    setError(null);
    try {
      setMails(await call(api.GET("/v1/dev/outbox")));
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  useEffect(() => {
    call(api.GET("/v1/dev/outbox")).then(setMails, (e) => setError(errorMessage(e)));
  }, []);

  return (
    <main className="mx-auto flex w-full max-w-3xl flex-col gap-4 px-6 py-10">
      <div className="flex items-center gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">Developer outbox</h1>
        <Button variant="outline" size="sm" className="ml-auto" onClick={load}>
          Refresh
        </Button>
      </div>
      <p className="text-sm text-muted-foreground">
        Development only. Until an email provider is chosen, every email the platform sends lands
        here (newest first). Links open on this website.
      </p>
      {error && <p className="text-sm text-destructive">{error}</p>}
      {mails?.length === 0 && <p className="text-sm text-muted-foreground">No emails yet.</p>}
      {mails?.map((mail) => (
        <Card key={mail.id}>
          <CardHeader>
            <CardTitle className="flex flex-wrap items-center gap-2 text-base">
              {mail.subject}
              <Badge variant="secondary">{mail.kind.replace("_", " ")}</Badge>
            </CardTitle>
            <p className="text-xs text-muted-foreground">
              To {mail.to_email} · {formatDate(mail.created_at)}
            </p>
          </CardHeader>
          <CardContent>
            <Body text={mail.body_text} />
          </CardContent>
        </Card>
      ))}
    </main>
  );
}

/** Show the body with our own links clickable (only links to this website). */
function Body({ text }: { text: string }) {
  const parts = text.split(/(https?:\/\/\S+)/g);
  return (
    <p className="text-sm break-all whitespace-pre-wrap">
      {parts.map((part, i) => {
        if (!/^https?:\/\//.test(part)) return part;
        let url: URL | null = null;
        try {
          url = new URL(part);
        } catch {
          return part;
        }
        if (typeof window !== "undefined" && url.origin === window.location.origin) {
          return (
            <a key={i} href={url.pathname + url.search} className="font-medium underline underline-offset-4">
              {part}
            </a>
          );
        }
        return part;
      })}
    </p>
  );
}
