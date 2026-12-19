"use client";

import { Check, LoaderCircle } from "lucide-react";

import type { AssistantRun } from "@interviewer/ts-client";

import { cn } from "@/lib/utils";

// The stages the API reports while a run is going (assistant/runs.py).
const STAGES: Record<AssistantRun["kind"], string[]> = {
  draft: [
    "Reading the job description",
    "Choosing competencies",
    "Writing questions",
    "Picking screening questions",
    "Finishing up",
  ],
  chat: ["Reading your request", "Preparing changes"],
};

/** Progress of a running draft or chat edit. */
export function RunProgress({ run }: { run: AssistantRun }) {
  const stages = STAGES[run.kind];
  const current = Math.max(0, stages.indexOf(run.stage ?? ""));
  return (
    <div className="flex flex-col gap-3 rounded-xl border border-border bg-foreground/[0.02] p-4" aria-live="polite">
      <ol className="flex flex-col gap-2 text-sm">
        {stages.map((stage, i) => (
          <li
            key={stage}
            className={cn("flex items-center gap-2", i > current && "text-muted-foreground/60", i < current && "text-muted-foreground")}
          >
            {i < current ? (
              <Check className="size-4 text-success" />
            ) : i === current ? (
              <LoaderCircle className="size-4 animate-spin text-signal" />
            ) : (
              <span className="size-4" />
            )}
            {stage}
          </li>
        ))}
      </ol>
      <p className="text-xs text-muted-foreground">
        {run.kind === "draft"
          ? "A full draft usually takes one to two minutes. You can keep editing meanwhile."
          : "This usually takes a few seconds."}
      </p>
    </div>
  );
}
