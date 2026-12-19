"use client";

import { TriangleAlert } from "lucide-react";
import { useEffect, useState } from "react";

import type { AiJdFinding, JdAnalysis, JdFinding, JdTermCategory } from "@interviewer/ts-client";

import { Badge } from "@/components/ui/badge";
import { api, call } from "@/lib/client";

const CATEGORY_LABEL: Record<JdTermCategory, string> = {
  age: "Age",
  gender: "Gender-coded",
  language_origin: "Language or origin",
  disability_health: "Health or disability",
  family_status: "Family status",
  appearance: "Appearance",
  personality: "Vague personality",
};

const CHECK_DELAY_MS = 400;

/** The word-list check, run as the recruiter types (D28). No AI and no allowance used. */
export function useJdCheck(text: string): JdFinding[] {
  const [findings, setFindings] = useState<JdFinding[]>([]);
  useEffect(() => {
    if (text.trim().length < 3) {
      const clear = setTimeout(() => setFindings([]), 0);
      return () => clearTimeout(clear);
    }
    let cancelled = false;
    const timer = setTimeout(() => {
      call(api.POST("/v1/assistant/jd-check", { body: { text } })).then(
        (out) => !cancelled && setFindings(out.findings),
        () => undefined,
      );
    }, CHECK_DELAY_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [text]);
  return findings;
}

type Shown = { text: string; why: string; suggestion: string; label: string; ai: boolean };

/** Wording in the job description worth a second look. Warnings only; nothing is blocked. */
export function JdFindings({
  findings,
  aiFindings = [],
  compact = false,
}: {
  findings: JdFinding[];
  aiFindings?: AiJdFinding[];
  compact?: boolean;
}) {
  const shown: Shown[] = [
    ...findings.map((f) => ({ text: f.text, why: f.why, suggestion: f.suggestion, label: CATEGORY_LABEL[f.category], ai: false })),
    ...aiFindings.map((f) => ({ text: f.text, why: f.why, suggestion: f.suggestion, label: "Found by AI", ai: true })),
  ];
  if (shown.length === 0) return null;
  return (
    <div className="flex flex-col gap-2 rounded-xl border border-warning/25 bg-warning/[0.06] p-3">
      <p className="flex items-center gap-2 text-sm font-medium text-warning">
        <TriangleAlert className="size-4" />
        {shown.length === 1 ? "1 phrase in the job description" : `${shown.length} phrases in the job description`} could
        put off qualified people
      </p>
      <ul className="flex flex-col gap-2">
        {shown.map((f, i) => (
          <li key={i} className="text-sm">
            <span className="font-medium">“{f.text}”</span>{" "}
            <Badge variant={f.ai ? "ai" : "outline"} className="ml-1 align-middle">
              {f.label}
            </Badge>
            {!compact && <p className="text-muted-foreground">{f.why}</p>}
            <p className="text-muted-foreground">
              <span className="text-foreground/80">Try:</span> {f.suggestion}
            </p>
          </li>
        ))}
      </ul>
      <p className="text-xs text-muted-foreground">
        These are suggestions. Change the job description where you agree; nothing is blocked.
      </p>
    </div>
  );
}

/** What the AI read in the job description (drafts only). */
export function JdAnalysisView({ analysis }: { analysis: JdAnalysis }) {
  const lists: [string, string[]][] = [
    ["Main responsibilities", analysis.responsibilities],
    ["Must-have skills", analysis.must_have_skills],
    ["Nice to have", analysis.nice_to_have_skills],
    ["What points to the level", analysis.level_signals],
  ];
  return (
    <details className="group rounded-xl border border-border bg-foreground/[0.02] p-3 text-sm">
      <summary className="cursor-pointer list-none font-medium marker:hidden">
        What the AI read in the job description
        <span className="ml-1 text-muted-foreground group-open:hidden">(show)</span>
      </summary>
      <div className="mt-2 flex flex-col gap-3">
        <p className="text-muted-foreground">{analysis.summary}</p>
        {lists
          .filter(([, items]) => items.length > 0)
          .map(([title, items]) => (
            <div key={title}>
              <p className="text-xs font-medium tracking-[0.14px] text-muted-foreground">{title}</p>
              <ul className="ml-4 list-disc">
                {items.map((item, i) => (
                  <li key={i}>{item}</li>
                ))}
              </ul>
            </div>
          ))}
      </div>
    </details>
  );
}
