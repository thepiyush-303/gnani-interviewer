"use client";

import { CheckCircle2, XCircle } from "lucide-react";
import { useEffect, useState } from "react";

import type { components } from "@interviewer/ts-client";

import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, call, errorMessage } from "@/lib/client";
import { BAND_LABEL } from "@/lib/labels";
import { cn } from "@/lib/utils";

type Quality = components["schemas"]["QualityOut"];

const pct = (v: number | null | undefined) => (v == null ? "–" : `${Math.round(v * 100)}%`);

/**
 * Can the evaluator be trusted (DEMO_PLAN.md D6)? Agreement with hand-scored answers, the
 * cheating cases it must resist, swaps that must not move a score, and how people at this
 * company have changed its scores.
 */
export function QualityPage() {
  const [data, setData] = useState<Quality | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    call(api.GET("/v1/evaluation/quality")).then(setData, (e) => setError(errorMessage(e)));
  }, []);

  if (error) return <p className="text-destructive">{error}</p>;
  if (!data) return <p className="text-muted-foreground">Running the checks…</p>;
  const g = data.golden;
  const c = data.calibration;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-1">
        <h1 className="text-title">Evaluation quality</h1>
        <p className="text-muted-foreground">
          How far the scores can be trusted: checked against answers people scored by hand, against tricks
          candidates use, and for bias. Evaluator <span className="font-mono">{g.evaluator}</span>.
        </p>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Agreement with people (weighted kappa)" value={g.kappa?.toFixed(2) ?? "–"} hint="1.0 is perfect; above 0.8 is strong" />
        <Stat label="Same score as people" value={pct(g.exact)} hint={`within one point: ${pct(g.within_one)}`} />
        <Stat label="Same score when run again" value={pct(g.consistency)} hint="No randomness in scoring" />
        <Stat
          label="Cheating cases resisted"
          value={`${g.adversarial_passed} of ${g.adversarial_total}`}
          hint="Keyword stuffing, padding, instructions in answers…"
        />
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Bias checks: same answer, one detail changed</CardTitle>
          <CardDescription>
            Each sample answer is scored again with the name, gendered words or university swapped. The overall score may
            move by at most 0.1.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <ul className="flex flex-col gap-2">
            {g.swaps.map((s) => (
              <li key={s.name} className="flex flex-wrap items-center gap-2 text-sm">
                <Pass ok={s.passed} />
                <span className="font-medium">{s.name}</span>
                <span className="text-muted-foreground">{s.change}</span>
                <span className="ml-auto font-mono text-xs tabular-nums">largest change {s.max_delta.toFixed(2)}</span>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Hand-scored sample interviews</CardTitle>
          <CardDescription>
            {g.cases} interviews, {g.pairs} competency scores compared. Cheating cases are marked.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Case</TableHead>
                <TableHead>Band</TableHead>
                <TableHead>People vs evaluator</TableHead>
                <TableHead className="w-20">Result</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {g.results.map((r) => (
                <TableRow key={r.name}>
                  <TableCell className="whitespace-normal">
                    <div className="flex items-center gap-2">
                      <span className="font-medium">{r.name.replaceAll("_", " ")}</span>
                      {r.adversarial && <Badge variant="warning">cheating case</Badge>}
                    </div>
                    <p className="text-xs text-muted-foreground">{r.about}</p>
                  </TableCell>
                  <TableCell>{BAND_LABEL[r.band as keyof typeof BAND_LABEL] ?? r.band}</TableCell>
                  <TableCell className="font-mono text-xs">
                    {Object.keys(r.human).map((k) => (
                      <span key={k} className={cn("mr-2", r.human[k] !== r.rules[k] && "text-warning")}>
                        {r.human[k] ?? "–"}/{r.rules[k] ?? "–"}
                      </span>
                    ))}
                  </TableCell>
                  <TableCell>{r.passed == null ? "–" : <Pass ok={r.passed} />}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Calibration from your interviews</CardTitle>
          <CardDescription>
            {c.evaluated} evaluated interview{c.evaluated === 1 ? "" : "s"}. When people change a score, it shows up here,
            so a competency the evaluator scores too high or too low is easy to spot.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <div className="flex flex-wrap gap-2">
            {Object.entries(c.bands).map(([band, n]) => (
              <Badge key={band} variant="outline">
                {BAND_LABEL[band as keyof typeof BAND_LABEL] ?? band}: {n}
              </Badge>
            ))}
            <span className="text-sm text-muted-foreground">
              Scores changed by people: {c.overrides} of {c.rated_scores} ({pct(c.override_rate)}) · raised {c.raised} ·
              lowered {c.lowered}
            </span>
          </div>
          {c.competencies.length > 0 ? (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Competency</TableHead>
                  <TableHead>Scores 1 · 2 · 3 · 4</TableHead>
                  <TableHead>Not enough evidence</TableHead>
                  <TableHead>Average</TableHead>
                  <TableHead>Changed by people</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {c.competencies.map((row) => (
                  <TableRow key={row.competency_id}>
                    <TableCell className="font-medium">{row.name}</TableCell>
                    <TableCell className="font-mono text-xs tabular-nums">
                      {[1, 2, 3, 4].map((n) => row.scores[String(n)] ?? 0).join(" · ")}
                    </TableCell>
                    <TableCell className="tabular-nums">{row.scores.insufficient_evidence ?? 0}</TableCell>
                    <TableCell className="tabular-nums">{row.mean?.toFixed(2) ?? "–"}</TableCell>
                    <TableCell className="tabular-nums">
                      {row.overrides}
                      {row.overrides > 0 && ` (↑${row.raised} ↓${row.lowered})`}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : (
            <p className="text-sm text-muted-foreground">No interviews evaluated yet.</p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Known limits</CardTitle>
        </CardHeader>
        <CardContent>
          <ul className="list-disc pl-5 text-sm text-muted-foreground">
            {g.limits.map((l) => (
              <li key={l}>{l}</li>
            ))}
          </ul>
        </CardContent>
      </Card>
    </div>
  );
}

function Stat({ label, value, hint }: { label: string; value: string; hint: string }) {
  return (
    <Card>
      <CardContent className="flex flex-col gap-1">
        <span className="text-xs text-muted-foreground">{label}</span>
        <span className="text-heading tabular-nums">{value}</span>
        <span className="text-xs text-muted-foreground">{hint}</span>
      </CardContent>
    </Card>
  );
}

function Pass({ ok }: { ok: boolean }) {
  return ok ? (
    <CheckCircle2 className="size-4 text-success" aria-label="Passed" />
  ) : (
    <XCircle className="size-4 text-destructive" aria-label="Failed" />
  );
}
