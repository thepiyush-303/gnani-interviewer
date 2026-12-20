"use client";

import { CheckCircle2, ChevronRight, Pencil, RefreshCw, ShieldAlert } from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { toast } from "sonner";

import type {
  CompetencyScore,
  Evidence,
  IntegrityFlag,
  ScorePoint,
  SessionDetail,
  SessionReviewData,
} from "@interviewer/ts-client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, call, errorMessage } from "@/lib/client";
import {
  BAND_LABEL,
  BAND_VARIANT,
  DECISION_LABEL,
  SCORE_LEVEL_LABEL,
  formatClock,
  formatDate,
} from "@/lib/labels";
import { cn } from "@/lib/utils";

type Decision = "advance" | "hold" | "reject";

const TAG_LABEL: Record<string, string> = {
  example: "example",
  ownership: "own part",
  outcome: "result",
  reasoning: "reasoning",
  trade_off: "trade-off",
  follow_through: "learned",
};

const STATUS_LABEL: Record<string, string> = {
  insufficient_evidence: "Not enough evidence",
  not_assessed: "Not asked",
};

const SEVERITY_VARIANT: Record<string, "warning" | "outline" | "destructive"> = {
  low: "outline",
  medium: "warning",
  high: "destructive",
};

/**
 * The evaluation of one attempt (DEMO_PLAN.md D4–D5): the scorecard with its quotes, the
 * integrity notes, and the person's decision. The evaluator recommends; a person decides.
 */
export function ReviewPanels({
  detail,
  canSeek,
  onSeek,
}: {
  detail: SessionDetail;
  canSeek: boolean;
  onSeek: (ms: number) => void;
}) {
  const [data, setData] = useState<SessionReviewData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState<number | null>(null);
  const path = { interview_id: detail.interview_id, session_id: detail.id };

  const load = useCallback(
    (v: number | null) =>
      call(
        api.GET("/v1/interviews/{interview_id}/sessions/{session_id}/review", {
          params: { path: { interview_id: detail.interview_id, session_id: detail.id }, query: { version: v ?? undefined } },
        }),
      ).then(setData, (e) => setError(errorMessage(e))),
    [detail.interview_id, detail.id],
  );

  useEffect(() => {
    void load(version);
  }, [load, version]);

  async function act(run: () => Promise<SessionReviewData>, done: string) {
    try {
      setData(await run());
      toast.success(done);
      return true;
    } catch (e) {
      toast.error(errorMessage(e));
      return false;
    }
  }

  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!data) return <p className="text-sm text-muted-foreground">Loading the scorecard…</p>;

  const reEvaluate = () =>
    act(async () => {
      const r = await call(api.POST("/v1/interviews/{interview_id}/sessions/{session_id}/evaluate", { params: { path } }));
      setVersion(null);
      return r;
    }, "Evaluated again. The earlier version is kept.");

  return (
    <>
      <ScorecardCard
        data={data}
        canSeek={canSeek}
        onSeek={onSeek}
        onVersion={(v) => setVersion(v)}
        onReEvaluate={reEvaluate}
        onOverride={(competency_id, score, reason) =>
          act(
            () =>
              call(
                api.POST("/v1/interviews/{interview_id}/sessions/{session_id}/overrides", {
                  params: { path },
                  body: { competency_id, score, reason },
                }),
              ),
            "Score changed. The evaluator's score is kept alongside.",
          )
        }
      />
      <IntegrityCard
        data={data}
        canSeek={canSeek}
        onSeek={onSeek}
        onAck={() =>
          act(
            () => call(api.POST("/v1/interviews/{interview_id}/sessions/{session_id}/integrity-ack", { params: { path } })),
            "Marked as reviewed.",
          )
        }
      />
      <DecisionCard
        data={data}
        onDecide={(decision, reason) =>
          act(
            () =>
              call(
                api.POST("/v1/interviews/{interview_id}/sessions/{session_id}/decision", {
                  params: { path },
                  body: { decision, reason },
                }),
              ),
            "Decision saved.",
          )
        }
      />
    </>
  );
}

function ScorecardCard({
  data,
  canSeek,
  onSeek,
  onVersion,
  onReEvaluate,
  onOverride,
}: {
  data: SessionReviewData;
  canSeek: boolean;
  onSeek: (ms: number) => void;
  onVersion: (v: number) => void;
  onReEvaluate: () => Promise<boolean>;
  onOverride: (competencyId: string, score: number, reason: string) => Promise<boolean>;
}) {
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<CompetencyScore | null>(null);
  const ev = data.evaluation;

  if (!ev) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Scorecard</CardTitle>
          <CardDescription>
            {data.finished ? "No evaluation yet." : "The scorecard appears when the interview has ended."}
          </CardDescription>
        </CardHeader>
      </Card>
    );
  }
  const card = ev.result;
  const quotes = new Map(card.competencies.flatMap((c) => c.evidence.map((e) => [e.id, e] as const)));
  const changed = new Map(data.overrides.map((o) => [o.competency_id, o]));
  const overridden = data.overall !== card.overall;

  return (
    <Card>
      <CardHeader className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <CardTitle>Scorecard</CardTitle>
          {data.band && <Badge variant={BAND_VARIANT[data.band]}>{BAND_LABEL[data.band]}</Badge>}
          <span className="font-mono text-sm tabular-nums">
            {data.overall != null ? `${data.overall.toFixed(2)} / 4` : "–"}
          </span>
          {overridden && (
            <span className="text-xs text-muted-foreground">
              evaluator said {card.overall != null ? card.overall.toFixed(2) : "–"} · {BAND_LABEL[card.band]}
            </span>
          )}
          <div className="ml-auto flex items-center gap-2">
            {data.versions.length > 1 && (
              <NativeSelect
                size="sm"
                aria-label="Evaluation version"
                value={String(ev.version)}
                onChange={(e) => onVersion(Number(e.target.value))}
              >
                {data.versions.map((v) => (
                  <NativeSelectOption key={v} value={String(v)}>
                    Version {v}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
            )}
            <Button
              variant="outline"
              size="sm"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                await onReEvaluate();
                setBusy(false);
              }}
            >
              <RefreshCw />
              Evaluate again
            </Button>
          </div>
        </div>
        <CardDescription>
          Every score is backed by the candidate&apos;s own words, quoted exactly and checked against the transcript.
          The name was hidden from the evaluator. Coverage {Math.round(card.coverage * 100)}% · evaluator{" "}
          <span className="font-mono">{ev.evaluator}</span> · {formatDate(ev.created_at)}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <ol className="flex flex-col gap-3">
          {card.competencies.map((c) => (
            <Competency
              key={c.competency_id}
              score={c}
              override={changed.get(c.competency_id)?.score}
              canSeek={canSeek}
              onSeek={onSeek}
              onEdit={() => setEditing(c)}
            />
          ))}
        </ol>

        <div className="grid gap-4 md:grid-cols-2">
          <Points title="Strengths" points={card.strengths} quotes={quotes} canSeek={canSeek} onSeek={onSeek} />
          <Points title="Concerns" points={card.concerns} quotes={quotes} canSeek={canSeek} onSeek={onSeek} />
        </div>

        {card.next_round.length > 0 && (
          <div className="flex flex-col gap-1">
            <p className="text-sm font-medium">Ask in the next round</p>
            <ul className="list-disc pl-5 text-sm text-muted-foreground">
              {card.next_round.map((q) => (
                <li key={q}>{q}</li>
              ))}
            </ul>
          </div>
        )}

        <details className="group rounded-xl border border-border px-4 py-3 text-sm">
          <summary className="flex cursor-pointer list-none items-center gap-2 font-medium">
            <ChevronRight className="size-4 transition-transform group-open:rotate-90" />
            How the AI interviewer did
            <Badge variant={card.qa.passed ? "success" : "warning"} className="ml-1">
              {card.qa.passed ? "No problems" : "Check"}
            </Badge>
          </summary>
          <ul className="mt-2 list-disc pl-5 text-muted-foreground">
            <li>{card.qa.follow_ups} follow-up question(s) asked</li>
            {card.qa.time_ratio != null && <li>Used {Math.round(card.qa.time_ratio * 100)}% of the planned time</li>}
            {card.qa.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </details>

        {card.notes.length > 0 && (
          <ul className="flex flex-col gap-1 text-xs text-muted-foreground">
            {card.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        )}
      </CardContent>

      {editing && (
        <OverrideDialog
          key={editing.competency_id}
          score={editing}
          current={changed.get(editing.competency_id)?.score ?? editing.score}
          onClose={() => setEditing(null)}
          onSave={async (score, reason) => {
            if (await onOverride(editing.competency_id, score, reason)) setEditing(null);
          }}
        />
      )}
    </Card>
  );
}

function Competency({
  score: c,
  override,
  canSeek,
  onSeek,
  onEdit,
}: {
  score: CompetencyScore;
  override: number | undefined;
  canSeek: boolean;
  onSeek: (ms: number) => void;
  onEdit: () => void;
}) {
  const shown = override ?? c.score;
  return (
    <li className="flex flex-col gap-2 rounded-xl border border-border px-4 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{c.name}</span>
        {c.must_pass && <Badge variant="outline">Must pass</Badge>}
        <span className="text-xs text-muted-foreground">weight {c.weight}</span>
        <div className="ml-auto flex items-center gap-2">
          {c.status === "rated" || override != null ? (
            <ScoreDots value={shown ?? 0} />
          ) : (
            <Badge variant="outline">{STATUS_LABEL[c.status] ?? c.status}</Badge>
          )}
          {override != null && (
            <span className="text-xs text-muted-foreground">changed from {c.score ?? "–"}</span>
          )}
          <Button variant="ghost" size="icon-sm" aria-label={`Change the ${c.name} score`} onClick={onEdit}>
            <Pencil />
          </Button>
        </div>
      </div>
      {c.anchor && <p className="text-sm text-muted-foreground">Matches level {c.score}: “{c.anchor}”</p>}
      <p className="text-sm">{c.rationale}</p>
      {(c.why_not_higher || c.why_not_lower) && (
        <dl className="grid gap-1 text-xs text-muted-foreground sm:grid-cols-2">
          {c.why_not_higher && (
            <div>
              <dt className="inline font-medium text-foreground">Why not higher: </dt>
              <dd className="inline">{c.why_not_higher}</dd>
            </div>
          )}
          {c.why_not_lower && (
            <div>
              <dt className="inline font-medium text-foreground">Why not lower: </dt>
              <dd className="inline">{c.why_not_lower}</dd>
            </div>
          )}
        </dl>
      )}
      {c.evidence.length > 0 && (
        <ul className="flex flex-col gap-1.5">
          {c.evidence.map((e) => (
            <Quote key={e.id} evidence={e} canSeek={canSeek} onSeek={onSeek} />
          ))}
        </ul>
      )}
      {c.needs_human_review && (
        <p className="text-xs text-warning">Low confidence: read the answers before relying on this score.</p>
      )}
    </li>
  );
}

function ScoreDots({ value }: { value: number }) {
  return (
    <span className="flex items-center gap-1" aria-label={SCORE_LEVEL_LABEL[value] ?? String(value)} title={SCORE_LEVEL_LABEL[value]}>
      {[1, 2, 3, 4].map((n) => (
        <span key={n} className={cn("size-2.5 rounded-full", n <= value ? "bg-foreground" : "bg-muted")} />
      ))}
      <span className="ml-1 font-mono text-sm tabular-nums">{value}</span>
    </span>
  );
}

function Quote({ evidence: e, canSeek, onSeek }: { evidence: Evidence; canSeek: boolean; onSeek: (ms: number) => void }) {
  return (
    <li className="flex items-start gap-2 rounded-lg bg-muted/60 px-3 py-2 text-sm">
      {e.verified && <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" aria-label="Quote found in the transcript" />}
      <div className="flex flex-col gap-1">
        <p>“{e.quote}”</p>
        <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
          {e.started_ms != null &&
            (canSeek ? (
              <button type="button" className="font-mono text-signal hover:underline" onClick={() => onSeek(e.started_ms ?? 0)}>
                {formatClock(e.started_ms)}
              </button>
            ) : (
              <span className="font-mono">{formatClock(e.started_ms)}</span>
            ))}
          {e.after_follow_up && <span>after a follow-up</span>}
          {e.tags.map((t) => (
            <Badge key={t} variant="outline">
              {TAG_LABEL[t] ?? t}
            </Badge>
          ))}
        </div>
      </div>
    </li>
  );
}

function Points({
  title,
  points,
  quotes,
  canSeek,
  onSeek,
}: {
  title: string;
  points: ScorePoint[];
  quotes: Map<string, Evidence>;
  canSeek: boolean;
  onSeek: (ms: number) => void;
}) {
  return (
    <div className="flex flex-col gap-1">
      <p className="text-sm font-medium">{title}</p>
      {points.length === 0 ? (
        <p className="text-sm text-muted-foreground">None found.</p>
      ) : (
        <ul className="flex flex-col gap-1 text-sm">
          {points.map((p) => {
            const at = (p.evidence_ids ?? []).map((id) => quotes.get(id)?.started_ms).find((ms) => ms != null);
            return (
              <li key={p.text} className="flex gap-2">
                <span className="text-muted-foreground">·</span>
                <span>
                  {p.text}
                  {at != null && canSeek && (
                    <button type="button" className="ml-2 font-mono text-xs text-signal hover:underline" onClick={() => onSeek(at)}>
                      {formatClock(at)}
                    </button>
                  )}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function OverrideDialog({
  score,
  current,
  onClose,
  onSave,
}: {
  score: CompetencyScore;
  current: number | null;
  onClose: () => void;
  onSave: (score: number, reason: string) => Promise<void>;
}) {
  const [value, setValue] = useState(String(current ?? 2));
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    await onSave(Number(value), reason.trim());
    setBusy(false);
  }
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <form onSubmit={(e) => void submit(e)} className="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle>Change the {score.name} score</DialogTitle>
            <DialogDescription>
              The evaluator gave {score.score ?? "no score"}. Its score stays on record next to yours, and the change is
              logged. Disagreements are used to check the evaluator.
            </DialogDescription>
          </DialogHeader>
          <NativeSelect aria-label="New score" value={value} onChange={(e) => setValue(e.target.value)}>
            {[1, 2, 3, 4].map((n) => (
              <NativeSelectOption key={n} value={String(n)}>
                {SCORE_LEVEL_LABEL[n]}
              </NativeSelectOption>
            ))}
          </NativeSelect>
          <Textarea
            aria-label="Reason"
            placeholder="Why, based on what the candidate said (at least 5 characters)"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            required
            minLength={5}
          />
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy || reason.trim().length < 5}>
              Save score
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function IntegrityCard({
  data,
  canSeek,
  onSeek,
  onAck,
}: {
  data: SessionReviewData;
  canSeek: boolean;
  onSeek: (ms: number) => void;
  onAck: () => Promise<boolean>;
}) {
  const { flags, acknowledged_at, acknowledged_by, note } = data.integrity;
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center gap-3">
          <CardTitle className="flex items-center gap-2">
            <ShieldAlert className="size-5" />
            Integrity notes
          </CardTitle>
          <Badge variant={flags.length ? "warning" : "success"}>{flags.length || "None"}</Badge>
          {flags.length > 0 &&
            (acknowledged_at ? (
              <span className="ml-auto text-xs text-muted-foreground">
                Reviewed by {acknowledged_by} · {formatDate(acknowledged_at)}
              </span>
            ) : (
              <Button variant="outline" size="sm" className="ml-auto" onClick={() => void onAck()}>
                Mark as reviewed
              </Button>
            ))}
        </div>
        <CardDescription>{note}</CardDescription>
      </CardHeader>
      {flags.length > 0 && (
        <CardContent>
          <ol className="flex flex-col gap-2">
            {flags.map((f, i) => (
              <FlagRow key={i} flag={f} canSeek={canSeek} onSeek={onSeek} />
            ))}
          </ol>
        </CardContent>
      )}
    </Card>
  );
}

function FlagRow({ flag: f, canSeek, onSeek }: { flag: IntegrityFlag; canSeek: boolean; onSeek: (ms: number) => void }) {
  return (
    <li className="grid grid-cols-[4.5rem_1fr] gap-3 rounded-xl border border-border px-3 py-2 text-sm">
      <div className="pt-0.5 font-mono text-xs tabular-nums">
        {f.clock_ms == null ? (
          <span className="text-muted-foreground">–</span>
        ) : canSeek ? (
          <button type="button" className="text-signal hover:underline" onClick={() => onSeek(Math.max(0, (f.clock_ms ?? 0) - 3000))}>
            {formatClock(f.clock_ms)}
          </button>
        ) : (
          <span className="text-muted-foreground">{formatClock(f.clock_ms)}</span>
        )}
      </div>
      <div className="flex flex-col gap-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{f.label}</span>
          <Badge variant={SEVERITY_VARIANT[f.severity] ?? "outline"}>{f.severity}</Badge>
          {f.duration_ms != null && <span className="text-xs text-muted-foreground">for {Math.round(f.duration_ms / 1000)} s</span>}
        </div>
        <p className="text-muted-foreground">{f.explanation}</p>
        <p className="text-xs text-muted-foreground">Could also be: {f.innocent_causes}</p>
      </div>
    </li>
  );
}

function DecisionCard({
  data,
  onDecide,
}: {
  data: SessionReviewData;
  onDecide: (decision: Decision, reason: string) => Promise<boolean>;
}) {
  const [decision, setDecision] = useState<Decision>(data.decision?.decision ?? "advance");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const unread = data.integrity.flags.length > 0 && !data.integrity.acknowledged_at;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    if (await onDecide(decision, reason.trim())) setReason("");
    setBusy(false);
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Your decision</CardTitle>
        <CardDescription>
          The scorecard is a recommendation. A person makes the decision and writes down why.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {data.decision && (
          <p className="text-sm">
            <Badge variant="secondary" className="mr-2">
              {DECISION_LABEL[data.decision.decision]}
            </Badge>
            by {data.decision.by} · {formatDate(data.decision.at)} — “{data.decision.reason}”
          </p>
        )}
        <form onSubmit={(e) => void submit(e)} className="flex flex-col gap-3">
          <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Decision">
            {(["advance", "hold", "reject"] as const).map((d) => (
              <Button
                key={d}
                type="button"
                role="radio"
                aria-checked={decision === d}
                variant={decision === d ? "default" : "outline"}
                size="sm"
                onClick={() => setDecision(d)}
              >
                {{ advance: "Advance", hold: "Hold", reject: "Reject" }[d]}
              </Button>
            ))}
          </div>
          <Textarea
            aria-label="Reason"
            placeholder="Your reason, based on the evidence (required)"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
          {unread && <p className="text-xs text-warning">There are integrity notes you haven&apos;t marked as reviewed.</p>}
          <Button type="submit" className="self-start" disabled={busy || reason.trim().length < 5}>
            {data.decision ? "Change decision" : "Save decision"}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}
