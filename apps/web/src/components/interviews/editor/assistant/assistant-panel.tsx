"use client";

import { ChevronDown, ChevronRight, Sparkles, X } from "lucide-react";
import { useState } from "react";

import type { AssistantRun, AssistantStatus } from "@interviewer/ts-client";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatDate } from "@/lib/labels";

import { ChangeList } from "./change-list";
import { ChatBox } from "./chat-box";
import { JdAnalysisView, JdFindings } from "./jd-findings";
import { RunProgress } from "./run-progress";
import type { AssistantApi } from "./use-assistant";

/** Must match the API's minimum (assistant/runs.py MIN_JD_CHARS). */
export const MIN_JD_CHARS = 30;
const SHOWN_RUNS = 8;

export function StatusChip({ status }: { status: AssistantStatus | null }) {
  if (!status) return null;
  if (status.mode === "ai") return <Badge variant="ai" title={status.reason}>AI on</Badge>;
  if (status.mode === "fake") return <Badge variant="warning" title={status.reason}>Test mode</Badge>;
  return <Badge variant="secondary" title={status.reason}>Library only</Badge>;
}

function RunBody({
  run,
  disabled,
  onDecide,
}: {
  run: AssistantRun;
  disabled: boolean;
  onDecide: (accept: string[], reject: string[]) => void;
}) {
  if (run.status === "running") return <RunProgress run={run} />;
  return (
    <div className="flex flex-col gap-3">
      {run.reply && <p className="text-sm">{run.reply}</p>}
      {run.status !== "done" && (
        <Alert variant="destructive">
          <AlertTitle>{run.status === "refused" ? "The AI declined" : run.status === "interrupted" ? "Stopped before finishing" : "Something went wrong"}</AlertTitle>
          <AlertDescription>{run.error_message}</AlertDescription>
        </Alert>
      )}
      {run.kind === "draft" && <JdFindings findings={run.jd_findings} aiFindings={run.ai_findings} compact />}
      {run.analysis && <JdAnalysisView analysis={run.analysis} />}
      {run.notes.length > 0 && (
        <ul className="ml-4 list-disc text-sm text-muted-foreground">
          {run.notes.map((note, i) => (
            <li key={i}>{note}</li>
          ))}
        </ul>
      )}
      {run.status === "done" && <ChangeList run={run} disabled={disabled} onDecide={onDecide} />}
    </div>
  );
}

function RunEntry({
  run,
  open,
  onToggle,
  disabled,
  onDecide,
}: {
  run: AssistantRun;
  open: boolean;
  onToggle: () => void;
  disabled: boolean;
  onDecide: (accept: string[], reject: string[]) => void;
}) {
  const pending = run.changes.filter((c) => (c.decision ?? "pending") === "pending").length;
  const title = run.kind === "draft" ? (run.mode === "library_only" ? "Draft from the library" : "Draft from the job description") : run.message;
  return (
    <li className="flex flex-col gap-3 border-t border-border pt-3 first:border-t-0 first:pt-0">
      <button type="button" onClick={onToggle} className="flex items-start gap-2 text-left">
        {open ? <ChevronDown className="mt-0.5 size-4 shrink-0" /> : <ChevronRight className="mt-0.5 size-4 shrink-0" />}
        <span className="flex min-w-0 flex-1 flex-col">
          <span className={run.kind === "chat" ? "text-sm" : "text-sm font-medium"}>
            {run.kind === "chat" ? <span className="text-muted-foreground">You: </span> : null}
            {title}
          </span>
          <span className="text-xs text-muted-foreground">
            {formatDate(run.created_at)}
            {run.status === "running" ? " · working…" : pending > 0 ? ` · ${pending} to decide` : ""}
          </span>
        </span>
      </button>
      {open && <RunBody run={run} disabled={disabled} onDecide={onDecide} />}
    </li>
  );
}

/** The assistant side panel (decisions.md D25, D26). */
export function AssistantPanel({
  assistant,
  jobDescription,
  hasPlan,
  readOnly,
  onClose,
  onEditJd,
}: {
  assistant: AssistantApi;
  jobDescription: string;
  hasPlan: boolean;
  readOnly: boolean;
  onClose: () => void;
  onEditJd: () => void;
}) {
  const { status, runs, loading, busy, running } = assistant;
  // The newest run is open; the others open on click.
  const [toggled, setToggled] = useState<Record<string, boolean>>({});
  const newest = runs[0]?.id;
  const isOpen = (run: AssistantRun) => toggled[run.id] ?? run.id === newest;
  const jdReady = jobDescription.trim().length >= MIN_JD_CHARS;
  const aiReady = status?.mode === "ai" || status?.mode === "fake";
  const disabled = readOnly || busy;
  const draftsLeft = status?.mode === "ai" ? status.drafts.left : null;

  return (
    <aside className="flex flex-col gap-5 rounded-[24px] bg-card p-5 shadow-card ring-1 ring-white/10 lg:sticky lg:top-20 lg:max-h-[calc(100vh-6rem)] lg:overflow-y-auto">
      <div className="flex items-center gap-2">
        <Sparkles className="size-4 text-signal" />
        <h2 className="font-semibold tracking-[-0.16px]">Assistant</h2>
        <StatusChip status={status} />
        <Button variant="ghost" size="icon-sm" className="ml-auto" aria-label="Close the assistant" onClick={onClose}>
          <X />
        </Button>
      </div>

      {status && status.mode === "library_only" && (
        <p className="text-xs text-muted-foreground">
          AI isn&apos;t set up, so drafts come from the starter library and are marked “Made without AI”.
          Chat needs AI. {status.reason}
        </p>
      )}
      {status?.mode === "fake" && (
        <p className="text-xs text-muted-foreground">Test mode: replies are samples built from the library, not real AI.</p>
      )}

      {!readOnly && (
        <section className="flex flex-col gap-2">
          <p className="text-sm text-muted-foreground">
            {hasPlan
              ? "Redraft the plan from the job description. You'll see every difference as a suggestion before anything changes."
              : "Draft competencies, questions and screening from the job description. Each part arrives as a suggestion to accept or reject."}
          </p>
          <div className="flex flex-wrap items-center gap-3">
            <Button onClick={() => void assistant.startDraft()} disabled={disabled || !jdReady || Boolean(running) || draftsLeft === 0}>
              <Sparkles /> {hasPlan ? "Redraft from job description" : "Draft from job description"}
            </Button>
            {draftsLeft !== null && status && (
              <span className="text-xs text-muted-foreground">
                {draftsLeft} of {status.drafts.limit} AI drafts left today
              </span>
            )}
          </div>
          {!jdReady && (
            <p className="text-xs text-muted-foreground">
              Add the job description first (at least {MIN_JD_CHARS} characters).{" "}
              <button type="button" className="link" onClick={onEditJd}>
                Go to the Role tab
              </button>
            </p>
          )}
        </section>
      )}

      {loading ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : runs.length === 0 ? (
        <p className="text-sm text-muted-foreground">Nothing asked yet.</p>
      ) : (
        <ul className="flex flex-col gap-3">
          {runs.slice(0, SHOWN_RUNS).map((run) => (
            <RunEntry
              key={run.id}
              run={run}
              open={isOpen(run)}
              onToggle={() => setToggled((t) => ({ ...t, [run.id]: !isOpen(run) }))}
              disabled={disabled}
              onDecide={(accept, reject) => void assistant.decide(run, accept, reject)}
            />
          ))}
        </ul>
      )}

      {!readOnly && (
        <section className="flex flex-col gap-2 border-t border-border pt-4">
          <h3 className="text-sm font-medium">Ask for a change</h3>
          <ChatBox
            disabled={disabled || !aiReady || Boolean(running) || (status?.mode === "ai" && status.chat_edits.left === 0)}
            disabledReason={
              status && !aiReady
                ? "Chat needs AI, which isn't set up."
                : status?.mode === "ai" && status.chat_edits.left === 0
                  ? "Today's AI chat edits are used up."
                  : running
                    ? "Wait for the assistant to finish…"
                    : undefined
            }
            onSend={assistant.sendChat}
          />
        </section>
      )}
    </aside>
  );
}
