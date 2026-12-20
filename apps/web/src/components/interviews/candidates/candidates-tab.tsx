"use client";

import { Copy, Link2, Mail, PlayCircle, Undo2 } from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { toast } from "sonner";

import type { Band, CandidateRequestRow, CandidateRow, CandidatesList, CandidateStatus, LinkRules } from "@interviewer/ts-client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { LinkButton } from "@/components/ui/link-button";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, call, errorMessage } from "@/lib/client";
import {
  BAND_LABEL,
  BAND_VARIANT,
  DECISION_LABEL,
  ACCOMMODATION_LABEL,
  CANDIDATE_STATUS_LABEL,
  REQUEST_KIND_LABEL,
  SESSION_STATUS_LABEL,
  formatDate,
} from "@/lib/labels";

const STATUS_VARIANT: Partial<Record<CandidateStatus, "success" | "warning" | "outline" | "secondary">> = {
  ready: "success",
  started: "success",
  requested_alternative: "warning",
  under_18: "warning",
  expired: "outline",
  revoked: "outline",
};

async function copy(text: string, what: string) {
  try {
    await navigator.clipboard.writeText(text);
    toast.success(`${what} copied.`);
  } catch {
    toast.message(text, { description: "Copy this link by hand." });
  }
}

/** The Candidates tab (decisions.md Q18): links, the public link, rules and requests. */
export function CandidatesTab({ interviewId, status }: { interviewId: string; status: string }) {
  const [data, setData] = useState<CandidatesList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const path = { params: { path: { interview_id: interviewId } } };

  const load = useCallback(
    () =>
      call(api.GET("/v1/interviews/{interview_id}/candidates", { params: { path: { interview_id: interviewId } } })).then(
        setData,
        (e) => setError(errorMessage(e)),
      ),
    [interviewId],
  );

  useEffect(() => {
    load();
  }, [load, status]);

  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!data) return <p className="text-sm text-muted-foreground">Loading candidates…</p>;

  const manage = data.can_manage;
  const openRequests = data.requests.filter((r) => r.status === "open").length;

  return (
    <div className="flex flex-col gap-6">
      {!data.accepting && (
        <p className="rounded-lg bg-muted px-4 py-3 text-sm text-muted-foreground">
          {status === "closed"
            ? "This interview is closed, so its links no longer work."
            : "Publish this interview to invite candidates. Links always use the live version."}
        </p>
      )}

      {manage && data.accepting && <AddCandidate interviewId={interviewId} onAdded={load} />}

      {data.requests.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>
              Requests {openRequests > 0 && <Badge variant="warning">{openRequests} open</Badge>}
            </CardTitle>
            <CardDescription>
              Candidates who asked for another format, an accommodation, or can&apos;t confirm they are 18 or older.
              Asking never counts against them. Arrange what follows with the candidate directly for now.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            {data.requests.map((r) => (
              <RequestItem key={r.id} item={r} interviewId={interviewId} manage={manage} onDecided={load} />
            ))}
          </CardContent>
        </Card>
      )}

      <section className="flex flex-col gap-3">
        <h2 className="font-medium">Candidates</h2>
        {data.candidates.length === 0 ? (
          <p className="text-sm text-muted-foreground">No candidates yet.</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Candidate</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Interview</TableHead>
                <TableHead>Added</TableHead>
                <TableHead>Link expires</TableHead>
                {manage && <TableHead />}
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.candidates.map((c) => (
                <CandidateItem key={c.invite_id} row={c} interviewId={interviewId} manage={manage && data.accepting} onChanged={load} />
              ))}
            </TableBody>
          </Table>
        )}
      </section>

      <div className="grid gap-6 lg:grid-cols-2">
        <PublicLink interviewId={interviewId} data={data} manage={manage} onChanged={load} />
        <RulesCard rules={data.rules} manage={manage} save={(rules) => call(api.PUT("/v1/interviews/{interview_id}/candidates/rules", { ...path, body: rules }))} />
      </div>
    </div>
  );
}

function AddCandidate({ interviewId, onAdded }: { interviewId: string; onAdded: () => Promise<void> }) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [sendEmail, setSendEmail] = useState(true);
  const [busy, setBusy] = useState(false);
  const [lastLink, setLastLink] = useState<{ who: string; link: string } | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      const out = await call(
        api.POST("/v1/interviews/{interview_id}/candidates", {
          params: { path: { interview_id: interviewId } },
          body: { name, email, send_email: sendEmail },
        }),
      );
      toast.success(sendEmail ? `Invite emailed to ${email}.` : `Link created for ${name}.`);
      setLastLink({ who: name, link: out.link });
      setName("");
      setEmail("");
      await onAdded();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Invite a candidate</CardTitle>
        <CardDescription>
          Each candidate gets their own link. The email gives a short notice up front: the interviewer is an AI, the audio is
          recorded, and which skills are assessed.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
          <div className="flex min-w-48 flex-1 flex-col gap-1.5">
            <Label htmlFor="cand-name">Name</Label>
            <Input id="cand-name" required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <div className="flex min-w-60 flex-1 flex-col gap-1.5">
            <Label htmlFor="cand-email">Email</Label>
            <Input id="cand-email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
          </div>
          <Button type="submit" disabled={busy}>
            {busy ? "Adding…" : sendEmail ? "Send invite" : "Create link"}
          </Button>
        </form>
        <label className="flex items-center gap-2 text-sm">
          <Checkbox checked={sendEmail} onCheckedChange={(checked) => setSendEmail(checked === true)} />
          Email the invite (in development it appears in the developer outbox)
        </label>
        {lastLink && (
          <div className="flex flex-wrap items-center gap-2 rounded-lg bg-muted px-3 py-2 text-sm">
            <span className="text-muted-foreground">Link for {lastLink.who}:</span>
            <code className="min-w-0 flex-1 truncate font-mono text-xs">{lastLink.link}</code>
            <Button size="sm" variant="outline" onClick={() => void copy(lastLink.link, "Link")}>
              <Copy /> Copy
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function CandidateItem({
  row,
  interviewId,
  manage,
  onChanged,
}: {
  row: CandidateRow;
  interviewId: string;
  manage: boolean;
  onChanged: () => Promise<void>;
}) {
  const path = { params: { path: { interview_id: interviewId, invite_id: row.invite_id } } };
  const live = row.status !== "revoked";

  async function copyLink() {
    try {
      const out = await call(api.POST("/v1/interviews/{interview_id}/candidates/{invite_id}/link", path));
      await copy(out.link, "Link");
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }

  async function resend() {
    try {
      await call(api.POST("/v1/interviews/{interview_id}/candidates/{invite_id}/resend", path));
      toast.success(`Invite emailed to ${row.email} again.`);
      await onChanged();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }

  async function revoke() {
    if (!window.confirm(`Withdraw ${row.name}'s link? It stops working straight away.`)) return;
    try {
      await call(api.POST("/v1/interviews/{interview_id}/candidates/{invite_id}/revoke", path));
      toast.success(`${row.name}'s link was withdrawn.`);
      await onChanged();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }

  return (
    <TableRow>
      <TableCell>
        <div className="font-medium">{row.name || row.email}</div>
        <div className="text-xs text-muted-foreground">
          {row.email}
          {row.source === "public" && " · signed up through the public link"}
        </div>
      </TableCell>
      <TableCell>
        <Badge variant={STATUS_VARIANT[row.status] ?? "secondary"}>{CANDIDATE_STATUS_LABEL[row.status]}</Badge>
      </TableCell>
      <TableCell>
        <LatestAttempt row={row} interviewId={interviewId} />
      </TableCell>
      <TableCell className="text-sm text-muted-foreground">{formatDate(row.created_at)}</TableCell>
      <TableCell className="text-sm text-muted-foreground">{formatDate(row.expires_at)}</TableCell>
      {manage && (
        <TableCell className="text-right whitespace-nowrap">
          {live && (
            <>
              <Button variant="ghost" size="icon-sm" title="Copy link" aria-label={`Copy ${row.name}'s link`} onClick={() => void copyLink()}>
                <Link2 />
              </Button>
              <Button variant="ghost" size="icon-sm" title="Email the invite again" aria-label={`Email ${row.name} again`} onClick={() => void resend()}>
                <Mail />
              </Button>
              <Button variant="ghost" size="icon-sm" title="Withdraw link" aria-label={`Withdraw ${row.name}'s link`} onClick={() => void revoke()}>
                <Undo2 />
              </Button>
            </>
          )}
        </TableCell>
      )}
    </TableRow>
  );
}

/** The candidate's latest attempt, with a link to its review page (decisions.md D57). */
function LatestAttempt({ row, interviewId }: { row: CandidateRow; interviewId: string }) {
  const latest = row.attempts.at(-1);
  if (!latest) return <span className="text-sm text-muted-foreground">Not taken yet</span>;
  return (
    <div className="flex flex-col items-start gap-1">
      <LinkButton
        href={`/app/interviews/${interviewId}/sessions/${latest.id}`}
        variant="outline"
        size="sm"
        aria-label={`View ${row.name || row.email}'s interview`}
      >
        <PlayCircle />
        View interview
      </LinkButton>
      <span className="text-xs text-muted-foreground">
        {SESSION_STATUS_LABEL[latest.status]}
        {row.attempts.length > 1 && ` · attempt ${latest.attempt_no} of ${row.attempts.length}`}
      </span>
      {(latest.band || (latest.flags ?? 0) > 0 || latest.decision) && (
        <div className="flex flex-wrap items-center gap-1">
          {latest.band && (
            <Badge variant={BAND_VARIANT[latest.band as Band]} title="The evaluator's recommendation">
              {BAND_LABEL[latest.band as Band]}
              {latest.overall != null && ` · ${latest.overall.toFixed(1)}`}
            </Badge>
          )}
          {(latest.flags ?? 0) > 0 && (
            <Badge variant="warning" title="Integrity notes to read">
              {latest.flags} note{latest.flags === 1 ? "" : "s"}
            </Badge>
          )}
          {latest.decision && <Badge variant="secondary">{DECISION_LABEL[latest.decision]}</Badge>}
        </div>
      )}
    </div>
  );
}

function RequestItem({
  item,
  interviewId,
  manage,
  onDecided,
}: {
  item: CandidateRequestRow;
  interviewId: string;
  manage: boolean;
  onDecided: () => Promise<void>;
}) {
  async function decide(decision: "approved" | "declined") {
    try {
      await call(
        api.POST("/v1/interviews/{interview_id}/requests/{request_id}/decide", {
          params: { path: { interview_id: interviewId, request_id: item.id } },
          body: { decision },
        }),
      );
      toast.success(decision === "approved" ? "Request approved." : "Request declined.");
      await onDecided();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }

  return (
    <div className="flex flex-col gap-2 rounded-lg border border-border px-4 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{item.candidate_name || "Candidate"}</span>
        <Badge variant="outline">{REQUEST_KIND_LABEL[item.kind]}</Badge>
        <span className="text-xs text-muted-foreground">{formatDate(item.created_at)}</span>
        <span className="ml-auto">
          {item.status === "open" ? (
            manage ? (
              <span className="flex gap-2">
                <Button size="sm" onClick={() => void decide("approved")}>
                  Approve
                </Button>
                <Button size="sm" variant="outline" onClick={() => void decide("declined")}>
                  Decline
                </Button>
              </span>
            ) : (
              <Badge variant="warning">Open</Badge>
            )
          ) : (
            <Badge variant={item.status === "approved" ? "success" : "outline"}>
              {item.status === "approved" ? "Approved" : "Declined"}
              {item.decided_by ? ` by ${item.decided_by}` : ""}
            </Badge>
          )}
        </span>
      </div>
      {item.options && item.options.length > 0 && (
        <ul className="list-inside list-disc text-sm">
          {item.options.map((o) => (
            <li key={o}>{ACCOMMODATION_LABEL[o]}</li>
          ))}
        </ul>
      )}
      {item.note && <p className="text-sm whitespace-pre-wrap text-subtle">&ldquo;{item.note}&rdquo;</p>}
      {!manage && item.kind !== "under_18" && (
        <p className="text-xs text-muted-foreground">Details are visible only to Admins and Recruiters.</p>
      )}
    </div>
  );
}

function PublicLink({
  interviewId,
  data,
  manage,
  onChanged,
}: {
  interviewId: string;
  data: CandidatesList;
  manage: boolean;
  onChanged: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);

  async function toggle(open: boolean) {
    setBusy(true);
    try {
      await call(
        api.POST("/v1/interviews/{interview_id}/candidates/public-link", {
          params: { path: { interview_id: interviewId } },
          body: { open },
        }),
      );
      toast.success(open ? "Public link is open." : "Public link is closed.");
      await onChanged();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const { url, open } = data.public_link;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Public link</CardTitle>
        <CardDescription>
          One link to share, for example on a job post. Candidates sign up with their name and email, behind a check that
          they are a person, and get their own link.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <label className="flex items-center gap-3 text-sm">
          <Switch checked={open} disabled={!manage || busy || (!open && !data.accepting)} onCheckedChange={(checked) => void toggle(checked)} />
          {open ? "Open: taking sign-ups" : "Closed"}
        </label>
        {url && (
          <div className="flex items-center gap-2 rounded-lg bg-muted px-3 py-2">
            <code className={open ? "min-w-0 flex-1 truncate font-mono text-xs" : "min-w-0 flex-1 truncate font-mono text-xs text-muted-foreground line-through"}>
              {url}
            </code>
            {open && (
              <Button size="sm" variant="outline" onClick={() => void copy(url, "Public link")}>
                <Copy /> Copy
              </Button>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function RulesCard({
  rules,
  manage,
  save,
}: {
  rules: LinkRules;
  manage: boolean;
  save: (rules: LinkRules) => Promise<LinkRules>;
}) {
  const [form, setForm] = useState({
    expiry_days: String(rules.expiry_days ?? 14),
    max_attempts: String(rules.max_attempts ?? 1),
    resume_hours: String(rules.resume_hours ?? 24),
  });
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      await save({
        expiry_days: Number(form.expiry_days),
        max_attempts: Number(form.max_attempts),
        resume_hours: Number(form.resume_hours),
      });
      toast.success("Link rules saved. They apply to links created from now on.");
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const field = (key: keyof typeof form, label: string, min: number, max: number) => (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={`rule-${key}`}>{label}</Label>
      <Input
        id={`rule-${key}`}
        type="number"
        min={min}
        max={max}
        required
        disabled={!manage}
        value={form[key]}
        onChange={(e) => setForm((f) => ({ ...f, [key]: e.target.value }))}
        className="w-28"
      />
    </div>
  );

  return (
    <Card>
      <CardHeader>
        <CardTitle>Link rules</CardTitle>
        <CardDescription>For links created from now on. Existing links keep the rules they were made with.</CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="flex flex-wrap items-end gap-4">
          {field("expiry_days", "Link works for (days)", 1, 90)}
          {field("max_attempts", "Attempts", 1, 3)}
          {field("resume_hours", "Return window (hours)", 1, 72)}
          {manage && (
            <Button type="submit" variant="outline" disabled={busy}>
              Save
            </Button>
          )}
        </form>
        <p className="mt-3 text-xs text-muted-foreground">
          Return window: after starting, a candidate whose connection drops can come back to the same interview within this time.
        </p>
      </CardContent>
    </Card>
  );
}
