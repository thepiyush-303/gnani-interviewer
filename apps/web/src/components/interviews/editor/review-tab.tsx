"use client";

import Link from "next/link";

import type { Issue, VersionSummary } from "@interviewer/ts-client";

import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDate } from "@/lib/labels";
import { formatSeconds } from "@/lib/plan-draft";
import { cn } from "@/lib/utils";

import { SectionIntro } from "./bits";
import { useEditor, type TabId } from "./context";
import { IssueCounts } from "./field-issues";

const TAB_LABEL: Record<TabId, string> = {
  role: "Role",
  competencies: "Competencies",
  questions: "Questions",
  screening: "Screening",
  settings: "Settings",
  review: "Overall",
  candidates: "Candidates",
};

export function tabForPath(path: string): TabId {
  if (path.startsWith("role")) return "role";
  if (path.startsWith("competencies")) return "competencies";
  if (path.startsWith("questions")) return "questions";
  if (path.startsWith("screening")) return "screening";
  if (path.startsWith("settings")) return "settings";
  return "review";
}

/** Describe a path like questions[2].probes[0].text as "Question 3". */
function where(path: string, names: { competencies: string[]; questions: string[] }): string {
  const c = path.match(/^competencies\[(\d+)\]/);
  if (c) return `Competency “${names.competencies[Number(c[1])] || Number(c[1]) + 1}”`;
  const q = path.match(/^questions\[(\d+)\]/);
  if (q) return `Question ${Number(q[1]) + 1}`;
  const s = path.match(/^screening\[(\d+)\]/);
  if (s) return `Screening question ${Number(s[1]) + 1}`;
  return TAB_LABEL[tabForPath(path)];
}

export function ReviewTab({ interviewId, versions }: { interviewId?: string; versions?: VersionSummary[] }) {
  const { draft, issues, meta, goTo } = useEditor();
  const names = { competencies: draft.competencies.map((c) => c.name), questions: draft.questions.map((q) => q.text) };
  const errors = issues.filter((i) => i.severity === "error");
  const warnings = issues.filter((i) => i.severity === "warning");

  // Time budget, using the same fixed segments as the checker.
  const seg = meta.fixed_segments;
  const fixed = seg.intro_s + seg.close_s + (draft.settings.warmup ? seg.warmup_s : 0) + (draft.settings.candidate_qa ? seg.candidate_qa_s : 0);
  const mustCover = draft.questions.filter((q) => q.must_cover).reduce((t, q) => t + (Number(q.time_alloc_s) || 0), 0);
  const optional = draft.questions.filter((q) => !q.must_cover).reduce((t, q) => t + (Number(q.time_alloc_s) || 0), 0);
  const resume = ((draft.resume_slots ?? []) as { time_alloc_s?: number }[]).reduce((t, s) => t + (s.time_alloc_s ?? 0), 0);
  const total = (draft.role.duration_min ?? 0) * 60;
  const required = fixed + mustCover + resume;
  const pct = (n: number) => `${Math.min(100, total ? (n / total) * 100 : 0)}%`;

  return (
    <div className="flex flex-col gap-8">
      <section className="flex flex-col gap-3">
        <h3 className="font-medium">Checks</h3>
        <SectionIntro>
          Errors must be fixed before publishing. Each warning needs a deliberate tick in the publish
          dialog; ticks are saved with the version and in the audit log.
        </SectionIntro>
        <IssueCounts issues={issues} />
        {issues.length === 0 && <p className="text-sm">No problems found.</p>}
        {[...errors, ...warnings].length > 0 && (
          <ul className="flex flex-col gap-1.5">
            {[...errors, ...warnings].map((issue: Issue, i) => (
              <li key={i} className="flex flex-wrap items-baseline gap-2 text-sm">
                <span className={cn("w-16 shrink-0 text-xs font-medium uppercase", issue.severity === "error" ? "text-destructive" : "text-warning")}>
                  {issue.severity}
                </span>
                <span className="flex-1">
                  <span className="text-muted-foreground">{where(issue.path, names)}: </span>
                  {issue.message}
                </span>
                {tabForPath(issue.path) !== "review" && (
                  <Button variant="link" size="xs" onClick={() => goTo(tabForPath(issue.path))}>
                    Go to {TAB_LABEL[tabForPath(issue.path)]}
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="flex flex-col gap-3">
        <h3 className="font-medium">Time budget</h3>
        <div className="flex h-4 w-full max-w-3xl overflow-hidden rounded-full bg-muted" aria-hidden>
          <div className="bg-muted-foreground/40" style={{ width: pct(fixed) }} />
          <div className="bg-primary" style={{ width: pct(mustCover) }} />
          <div className="bg-primary/60" style={{ width: pct(resume) }} />
          <div className="bg-primary/25" style={{ width: pct(optional) }} />
        </div>
        <ul className="grid max-w-3xl gap-1 text-sm sm:grid-cols-2">
          <li>Intro, warm-up, candidate questions, close: {formatSeconds(fixed)}</li>
          <li>Must-cover questions: {formatSeconds(mustCover)}</li>
          {resume > 0 && <li>Résumé questions: {formatSeconds(resume)}</li>}
          <li>If time allows: {formatSeconds(optional)}</li>
          <li className={cn("font-medium", required > total && "text-destructive")}>
            Needed {formatSeconds(required)} of {formatSeconds(total)}
          </li>
        </ul>
      </section>

      <section className="flex flex-col gap-3">
        <h3 className="font-medium">Coverage</h3>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Competency</TableHead>
              <TableHead>Weight</TableHead>
              <TableHead>Must-cover questions</TableHead>
              <TableHead>If time allows</TableHead>
              <TableHead>Question time</TableHead>
              <TableHead>Good signs asked for</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {draft.competencies.map((c) => {
              const qs = draft.questions.filter((q) => q.competency_ids.includes(c.id));
              const positives = c.signals.filter((s) => s.id.includes("+")).map((s) => s.id);
              const asked = new Set(qs.flatMap((q) => q.expected_signals ?? []));
              const covered = positives.filter((id) => asked.has(id)).length;
              const must = qs.filter((q) => q.must_cover).length;
              return (
                <TableRow key={c.id}>
                  <TableCell className="font-medium">
                    {c.name || c.id}
                    {c.must_pass && <span className="ml-2 text-xs text-destructive">must pass</span>}
                  </TableCell>
                  <TableCell>{c.weight}</TableCell>
                  <TableCell className={must === 0 ? "font-medium text-destructive" : undefined}>{must}</TableCell>
                  <TableCell>{qs.length - must}</TableCell>
                  <TableCell>{formatSeconds(qs.reduce((t, q) => t + (Number(q.time_alloc_s) || 0), 0))}</TableCell>
                  <TableCell>
                    {covered} of {positives.length}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </section>

      {versions && interviewId && (
        <section className="flex flex-col gap-3">
          <h3 className="font-medium">Published versions</h3>
          {versions.length === 0 && <p className="text-sm text-muted-foreground">Not published yet.</p>}
          {versions.length > 0 && (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Version</TableHead>
                  <TableHead>Published</TableHead>
                  <TableHead>By</TableHead>
                  <TableHead>Warnings acknowledged</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {[...versions].reverse().map((v) => (
                  <TableRow key={v.version_no}>
                    <TableCell>
                      <Link className="font-medium hover:underline" href={`/app/interviews/${interviewId}/versions/${v.version_no}`}>
                        v{v.version_no}
                      </Link>
                    </TableCell>
                    <TableCell>{formatDate(v.published_at)}</TableCell>
                    <TableCell>{v.published_by ?? "—"}</TableCell>
                    <TableCell>{v.acknowledged_warnings.length}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </section>
      )}
    </div>
  );
}
