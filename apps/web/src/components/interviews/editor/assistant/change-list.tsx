"use client";

import { Check, Minus, Pencil, Plus, X } from "lucide-react";
import { useState } from "react";

import type { AssistantRun, RunChange } from "@interviewer/ts-client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { LEVEL_LABEL } from "@/lib/labels";
import { formatSeconds } from "@/lib/plan-draft";
import { cn } from "@/lib/utils";

type Row = { label: string; before?: string; after?: string };

const FIELD_LABEL: Record<string, string> = {
  name: "Name",
  definition: "Definition",
  weight: "Weight",
  must_pass: "Must pass",
  job_relatedness: "Why it matters for this job",
  signals: "Signals",
  anchors: "Rating guide",
  insufficient_evidence: "Not enough evidence",
  text: "Wording",
  competency_ids: "Competencies",
  time_alloc_s: "Time",
  must_cover: "Must cover",
  type: "Type",
  difficulty: "Difficulty",
  expected_signals: "Signals asked for",
  probes: "Follow-ups",
  variants: "Other wordings",
  answer_type: "Answer type",
  options: "Choices",
  flag_if: "Flag if",
  title: "Job title",
  level: "Level",
  duration_min: "Length",
  max_probes: "Follow-ups per question",
  warmup: "Warm-up question",
  proctoring: "Proctoring",
  practice_question: "Practice question",
  candidate_qa: "Time for the candidate's questions",
};

// Fields worth showing for each section, in order. Others (ids, provenance) are left out.
const SHOWN: Record<RunChange["section"], string[]> = {
  role: ["title", "level", "duration_min"],
  settings: ["max_probes", "warmup", "practice_question", "candidate_qa", "proctoring"],
  competencies: ["name", "definition", "weight", "must_pass", "job_relatedness", "signals", "anchors"],
  questions: ["text", "competency_ids", "time_alloc_s", "must_cover", "type", "expected_signals", "probes", "variants"],
  screening: ["text", "answer_type", "options", "flag_if"],
};

const LONG = 240;

function show(field: string, value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (field === "time_alloc_s" && typeof value === "number") return formatSeconds(value);
  if (field === "duration_min" && typeof value === "number") return `${value} min`;
  if (field === "level" && typeof value === "string") return LEVEL_LABEL[value as keyof typeof LEVEL_LABEL] ?? value;
  if (field === "signals" && Array.isArray(value)) return value.map((s) => (s as { text?: string }).text ?? "").join(" · ");
  if (field === "probes" && Array.isArray(value)) return value.map((p) => (p as { text?: string }).text ?? "").join(" · ");
  if (field === "anchors" && value && typeof value === "object") {
    const a = value as Record<string, string>;
    return `Meets: ${a.meets ?? "—"}`;
  }
  if (Array.isArray(value)) return value.length ? value.map(String).join(", ") : "—";
  if (typeof value === "object") return JSON.stringify(value);
  const text = String(value);
  return text.length > LONG ? `${text.slice(0, LONG)}…` : text;
}

function same(a: unknown, b: unknown): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
}

function rows(change: RunChange): Row[] {
  const before = change.before ?? {};
  const after = change.after ?? {};
  const fields =
    change.section === "role" || change.section === "settings" ? Object.keys(after) : SHOWN[change.section];
  if (change.op === "add") {
    return fields.filter((f) => f in after && after[f] !== "" && after[f] !== null).map((f) => ({ label: FIELD_LABEL[f] ?? f, after: show(f, after[f]) }));
  }
  if (change.op === "remove") {
    const main = change.section === "competencies" ? "name" : "text";
    return [{ label: FIELD_LABEL[main] ?? main, before: show(main, before[main]) }];
  }
  return fields
    .filter((f) => !same(before[f], after[f]))
    .map((f) => ({ label: FIELD_LABEL[f] ?? f, before: show(f, before[f]), after: show(f, after[f]) }));
}

const OP: Record<RunChange["op"], { label: string; icon: typeof Plus }> = {
  add: { label: "Add", icon: Plus },
  replace: { label: "Change", icon: Pencil },
  remove: { label: "Remove", icon: Minus },
};

const DECISION_LABEL: Record<Exclude<RunChange["decision"], "pending" | undefined>, string> = {
  applied: "Accepted",
  rejected: "Rejected",
  stale: "Not applied: that part changed since",
};

function ChangeCard({
  change,
  disabled,
  onDecide,
}: {
  change: RunChange;
  disabled: boolean;
  onDecide: (accept: boolean) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const decision = change.decision ?? "pending";
  const op = OP[change.op];
  const all = rows(change);
  const visible = expanded ? all : all.slice(0, 3);
  const aiWritten = Boolean((change.after as { ai?: unknown } | null | undefined)?.ai);

  return (
    <li
      className={cn(
        "flex flex-col gap-2 rounded-xl border border-border bg-foreground/[0.02] p-3",
        decision !== "pending" && "opacity-70",
      )}
    >
      <div className="flex items-start gap-2">
        <op.icon className="mt-0.5 size-4 shrink-0 text-signal" aria-label={op.label} />
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <p className="text-sm font-medium">{change.summary}</p>
          {change.reason && <p className="text-xs text-muted-foreground">{change.reason}</p>}
        </div>
        {aiWritten && <Badge variant="ai">AI-written</Badge>}
      </div>
      {visible.length > 0 && (
        <dl className="flex flex-col gap-1.5 pl-6 text-xs">
          {visible.map((row, i) => (
            <div key={i}>
              <dt className="text-muted-foreground">{row.label}</dt>
              <dd className="flex flex-col">
                {row.before !== undefined && (
                  <span className={cn(row.after !== undefined && "text-muted-foreground line-through decoration-foreground/30")}>
                    {row.before}
                  </span>
                )}
                {row.after !== undefined && <span>{row.after}</span>}
              </dd>
            </div>
          ))}
          {all.length > 3 && (
            <button type="button" className="self-start text-signal hover:text-foreground" onClick={() => setExpanded((e) => !e)}>
              {expanded ? "Show less" : `Show ${all.length - 3} more`}
            </button>
          )}
        </dl>
      )}
      <div className="flex items-center gap-2 pl-6">
        {decision === "pending" ? (
          <>
            <Button size="xs" onClick={() => onDecide(true)} disabled={disabled}>
              <Check /> Accept
            </Button>
            <Button size="xs" variant="outline" onClick={() => onDecide(false)} disabled={disabled}>
              <X /> Reject
            </Button>
          </>
        ) : (
          <span className={cn("text-xs", decision === "applied" ? "text-success" : decision === "stale" ? "text-warning" : "text-muted-foreground")}>
            {DECISION_LABEL[decision]}
          </span>
        )}
      </div>
    </li>
  );
}

/** A run's proposed changes: accept or reject each, or all at once (D26). */
export function ChangeList({
  run,
  disabled,
  onDecide,
}: {
  run: AssistantRun;
  disabled: boolean;
  onDecide: (accept: string[], reject: string[]) => void;
}) {
  const pending = run.changes.filter((c) => (c.decision ?? "pending") === "pending").map((c) => c.id);
  if (run.changes.length === 0) {
    return <p className="text-sm text-muted-foreground">No changes suggested.</p>;
  }
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <p className="text-sm font-medium">
          {run.changes.length === 1 ? "1 suggestion" : `${run.changes.length} suggestions`}
          {pending.length > 0 && pending.length < run.changes.length && (
            <span className="font-normal text-muted-foreground"> · {pending.length} left to decide</span>
          )}
        </p>
        {run.mode === "library_only" && <Badge variant="secondary">Made without AI</Badge>}
        {run.mode === "fake" && <Badge variant="warning">Sample reply (test mode)</Badge>}
        {pending.length > 1 && (
          <span className="ml-auto flex gap-2">
            <Button size="xs" onClick={() => onDecide(pending, [])} disabled={disabled}>
              Accept all
            </Button>
            <Button size="xs" variant="outline" onClick={() => onDecide([], pending)} disabled={disabled}>
              Reject all
            </Button>
          </span>
        )}
      </div>
      <ul className="flex flex-col gap-2">
        {run.changes.map((change) => (
          <ChangeCard
            key={change.id}
            change={change}
            disabled={disabled}
            onDecide={(accept) => onDecide(accept ? [change.id] : [], accept ? [] : [change.id])}
          />
        ))}
      </ul>
    </div>
  );
}
