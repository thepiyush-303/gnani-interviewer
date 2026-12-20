"use client";

import { CheckCircle2, Clock, Mic, ShieldCheck, Sparkles } from "lucide-react";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState, type ReactNode } from "react";

import type { CandidateSession, CandidateView } from "@interviewer/ts-client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { ApiError, api, call, errorMessage } from "@/lib/client";
import { REQUEST_KIND_LABEL, formatDate } from "@/lib/labels";

import { CandidateShell, NoticeText } from "./candidate-shell";
import { InterviewRoom } from "./interview-room";
import { Preflight } from "./preflight";
import { RequestDialog } from "./request-dialog";

const BLOCKED: Record<NonNullable<CandidateView["blocked"]>, { title: string; body: string }> = {
  unknown: { title: "This link isn't valid", body: "Check that you opened the whole link from your email." },
  revoked: { title: "This link was withdrawn", body: "The company withdrew this link. Contact them if you think it's a mistake." },
  expired: { title: "This link has expired", body: "Ask the company for a new link." },
  closed: { title: "This interview is closed", body: "The company is no longer running this interview." },
  used: { title: "This link has been used", body: "The interview for this link has already taken place." },
  under_18: {
    title: "The company will contact you about another format",
    body: "The AI interview is only for people aged 18 or older. Your request has been sent; nothing about it counts against you.",
  },
};

/** /i/[token]: the candidate's whole journey up to "ready to start" (decisions.md Q7, Q18). */
export function CandidateFlow() {
  const { token } = useParams<{ token: string }>();
  const [view, setView] = useState<CandidateView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const [sent, setSent] = useState(false);
  const [lost, setLost] = useState(false);

  useEffect(() => {
    call(api.POST("/v1/candidate/open", { body: { token } })).then(setView, (e) =>
      setError(e instanceof ApiError && (e.code === "link_unknown" || e.status === 422) ? BLOCKED.unknown.title : errorMessage(e)),
    );
  }, [token]);

  // The room closed. The worker records the outcome a moment later, so ask a few times.
  const afterRoom = useCallback(async () => {
    for (let i = 0; i < 12; i++) {
      await new Promise((resolve) => setTimeout(resolve, i === 0 ? 1000 : 2500));
      try {
        const next = await call(api.POST("/v1/candidate/open", { body: { token } }));
        if (next.step !== "started" || next.session?.status !== "live") {
          setView(next);
          setLost(false);
          return;
        }
      } catch {
        // keep trying
      }
    }
    setLost(true);
  }, [token]);

  if (error) {
    return (
      <CandidateShell>
        <Card>
          <CardHeader>
            <CardTitle className="text-heading">{error}</CardTitle>
            <CardDescription>{error === BLOCKED.unknown.title ? BLOCKED.unknown.body : "Please try again in a moment."}</CardDescription>
          </CardHeader>
        </Card>
      </CandidateShell>
    );
  }
  if (!view) {
    return (
      <CandidateShell>
        <p className="text-muted-foreground">Loading your interview…</p>
      </CandidateShell>
    );
  }

  const company = view.company ?? "The company";
  const update = (next: CandidateView) => {
    setView(next);
    window.scrollTo({ top: 0 });
  };
  const askLink = view.step !== "blocked" && view.step !== "started" && view.step !== "finished" && (
    <p className="text-sm text-muted-foreground">
      Prefer another format, or need changes such as extra time?{" "}
      <button type="button" className="font-medium text-signal underline-offset-4 hover:underline" onClick={() => setAsking(true)}>
        Ask for another format
      </button>
    </p>
  );

  return (
    <CandidateShell company={view.company}>
      {view.step === "blocked" && view.blocked && (
        <Card>
          <CardHeader>
            <CardTitle className="text-heading">{BLOCKED[view.blocked].title}</CardTitle>
            <CardDescription>{BLOCKED[view.blocked].body}</CardDescription>
          </CardHeader>
        </Card>
      )}

      {view.step !== "blocked" && (
        <section className="flex flex-col gap-3 pt-4">
          <p className="text-sm text-muted-foreground">{view.candidate_name ? `Hello ${view.candidate_name},` : "Hello,"}</p>
          <h1 className="text-title">
            Interview for {view.role} at {company}
          </h1>
          <div className="flex flex-wrap gap-x-5 gap-y-2 text-sm text-subtle">
            <span className="flex items-center gap-1.5">
              <Sparkles className="size-4 text-signal" /> With an AI interviewer
            </span>
            <span className="flex items-center gap-1.5">
              <Clock className="size-4" /> About {view.duration_min} minutes
            </span>
            <span className="flex items-center gap-1.5">
              <Mic className="size-4" /> By voice, in your browser
            </span>
          </div>
          {view.expires_at && view.step !== "started" && view.step !== "finished" && (
            <p className="text-xs text-muted-foreground">This link works until {formatDate(view.expires_at)}.</p>
          )}
        </section>
      )}

      {sent && (
        <p className="rounded-lg bg-success/10 px-4 py-3 text-sm text-success">
          Your request was sent to {company}. They will contact you. You can still continue below if you wish.
        </p>
      )}
      {view.requests.length > 0 && !sent && view.step !== "blocked" && (
        <p className="rounded-lg bg-muted px-4 py-3 text-sm text-muted-foreground">
          You asked for: {view.requests.map((r) => REQUEST_KIND_LABEL[r.kind].toLowerCase()).join(", ")}.{" "}
          {company} will contact you.
        </p>
      )}

      {view.step === "notice" && view.notice && <NoticeStep token={token} view={view} onDone={update} askLink={askLink} />}
      {view.step === "preflight" && (
        <>
          <ConsentSummary token={token} view={view} onWithdrawn={update} />
          <Preflight token={token} view={view} onDone={update} />
          {askLink}
        </>
      )}
      {view.step === "ready" && <ReadyStep token={token} view={view} onChange={update} askLink={askLink} />}
      {view.step === "started" && !lost && <InterviewRoom token={token} view={view} onLeft={() => void afterRoom()} />}
      {view.step === "started" && lost && (
        <Card>
          <CardHeader>
            <CardTitle className="text-heading">The connection to the interview was lost</CardTitle>
            <CardDescription>
              We&apos;re still waiting to hear how the interview ended. Reload this page in a minute to see where things
              stand.
            </CardDescription>
          </CardHeader>
        </Card>
      )}
      {view.step === "finished" && view.session && <FinishedStep session={view.session} company={company} />}

      {view.company && (
        <RequestDialog
          token={token}
          company={company}
          open={asking}
          onOpenChange={setAsking}
          onSent={(next) => {
            setSent(true);
            update(next);
          }}
        />
      )}
    </CandidateShell>
  );
}

function NoticeStep({
  token,
  view,
  onDone,
  askLink,
}: {
  token: string;
  view: CandidateView;
  onDone: (view: CandidateView) => void;
  askLink: ReactNode;
}) {
  const notice = view.notice!;
  const [ticks, setTicks] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const required = notice.items.filter((i) => i.required);
  const allRequired = required.every((i) => ticks[i.key]);
  const ageUnticked = !ticks.age_18_plus && required.filter((i) => i.key !== "age_18_plus").every((i) => ticks[i.key]);

  async function submit(items: Record<string, boolean>) {
    setBusy(true);
    setError(null);
    try {
      onDone(await call(api.POST("/v1/candidate/consent", { body: { token, notice_id: notice.id, items } })));
    } catch (e) {
      setError(errorMessage(e));
      setBusy(false);
    }
  }

  const items = Object.fromEntries(notice.items.map((i) => [i.key, ticks[i.key] === true]));

  return (
    <>
      <Card>
        <CardHeader>
          <CardTitle className="text-heading">Before you start</CardTitle>
          <CardDescription>Please read how this interview works and what happens to your data.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {notice.draft && (
            <p className="rounded-lg border border-warning/40 bg-warning/10 px-3 py-2 text-xs text-warning">
              Draft wording, not yet legally reviewed.
            </p>
          )}
          <NoticeText markdown={notice.body_md} />
          <p className="text-xs text-muted-foreground">Notice version {notice.version}</p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ShieldCheck className="size-5 text-signal" /> Your consent
          </CardTitle>
          <CardDescription>Each item is separate. Nothing is ticked for you.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {notice.items.map((item) => (
            <label key={item.key} className="flex items-start gap-3 text-sm">
              <Checkbox
                className="mt-0.5"
                checked={ticks[item.key] === true}
                onCheckedChange={(on) => setTicks((t) => ({ ...t, [item.key]: on === true }))}
              />
              <span>
                {item.label}
                {item.required && <span className="ml-1 text-xs text-muted-foreground">(required)</span>}
              </span>
            </label>
          ))}
          {error && <p className="text-sm text-destructive">{error}</p>}
          <div className="flex flex-wrap items-center gap-3 pt-2">
            <Button size="lg" disabled={!allRequired || busy} onClick={() => void submit(items)}>
              {busy ? "Saving…" : "I agree, continue"}
            </Button>
            {ageUnticked && (
              <Button variant="outline" disabled={busy} onClick={() => void submit(items)}>
                I&apos;m under 18
              </Button>
            )}
          </div>
          <p className="text-xs text-muted-foreground">
            Next, a quick check of your microphone, speaker and connection. The browser asks for your microphone only then.
          </p>
        </CardContent>
      </Card>
      {askLink}
    </>
  );
}

function ConsentSummary({
  token,
  view,
  onWithdrawn,
}: {
  token: string;
  view: CandidateView;
  onWithdrawn: (view: CandidateView) => void;
}) {
  const [busy, setBusy] = useState(false);
  async function withdraw() {
    if (!window.confirm("Withdraw your consent? You won't be able to take the interview unless you give it again.")) return;
    setBusy(true);
    try {
      onWithdrawn(await call(api.POST("/v1/candidate/withdraw", { body: { token } })));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
      <Badge variant="success">Consent given</Badge>
      {view.consented_at && <span>{formatDate(view.consented_at)}</span>}
      <button
        type="button"
        disabled={busy}
        className="ml-auto text-sm underline-offset-4 hover:text-foreground hover:underline"
        onClick={() => void withdraw()}
      >
        Withdraw my consent
      </button>
    </div>
  );
}

function ReadyStep({
  token,
  view,
  onChange,
  askLink,
}: {
  token: string;
  view: CandidateView;
  onChange: (view: CandidateView) => void;
  askLink: ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function start() {
    setBusy(true);
    setError(null);
    // Full screen needs the click itself, so it comes before anything is awaited (D71).
    if (view.proctoring && !document.fullscreenElement) {
      void document.documentElement.requestFullscreen().catch(() => undefined);
    }
    try {
      await call(api.POST("/v1/candidate/start", { body: { token } }));
      onChange(await call(api.POST("/v1/candidate/open", { body: { token } })));
    } catch (e) {
      setError(errorMessage(e));
      setBusy(false);
    }
  }

  return (
    <>
      <ConsentSummary token={token} view={view} onWithdrawn={onChange} />
      <Card>
        <CardHeader>
          <CardTitle className="text-heading">You&apos;re ready</CardTitle>
          <CardDescription>
            Your device checks passed. When you start, the AI interviewer introduces itself and explains how your answers are
            used.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <ul className="list-inside list-disc text-sm text-subtle">
            <li>About {view.duration_min} minutes. Give yourself a few more, without interruptions.</li>
            <li>Skills assessed: {view.skills.join(", ")}.</li>
            <li>
              {view.attempts_left === 1 ? "You have one attempt." : `You have ${view.attempts_left} attempts.`} Leaving
              the page or losing the connection ends the attempt you&apos;re on.
            </li>
            {view.proctoring && (
              <li>
                The interview runs in full screen, with your camera on and your entire screen shared. Leaving the window
                pauses the interview and is noted for the reviewer.
              </li>
            )}
          </ul>
          {error && <p className="text-sm text-destructive">{error}</p>}
          <div>
            <Button size="lg" disabled={busy} onClick={() => void start()}>
              {busy ? "Starting…" : "Start interview"}
            </Button>
          </div>
        </CardContent>
      </Card>
      {askLink}
    </>
  );
}

const FINISHED: Record<CandidateSession["status"], { title: string; body: string }> = {
  completed: { title: "Thank you, the interview is finished", body: "Your answers have been saved." },
  ended_by_candidate: { title: "You ended the interview", body: "Your answers up to that point have been saved." },
  interrupted: {
    title: "The interview was interrupted",
    body: "The connection ended before the interview was finished. Your answers up to that point have been saved.",
  },
  failed: {
    title: "Something went wrong on our side",
    body: "The interview stopped because of a problem with our service. This isn't your fault.",
  },
  created: { title: "Your interview is finished", body: "Your answers have been saved." },
  live: { title: "Your interview is finished", body: "Your answers have been saved." },
};

function FinishedStep({ session, company }: { session: CandidateSession; company: string }) {
  const text = FINISHED[session.status];
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-heading">
          <CheckCircle2 className="size-6 text-success" /> {text.title}
        </CardTitle>
        <CardDescription>{text.body}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-2 text-sm text-subtle">
        <p>{company} will contact you about the next steps. You can close this page.</p>
        {session.ended_at && <p className="text-xs text-muted-foreground">Ended {formatDate(session.ended_at)}.</p>}
      </CardContent>
    </Card>
  );
}
