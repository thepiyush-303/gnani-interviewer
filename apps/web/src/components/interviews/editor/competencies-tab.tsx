"use client";

import { ChevronDown, ChevronRight, Plus, Trash2 } from "lucide-react";
import { useState } from "react";

import type { Competency, DoNotConsider } from "@interviewer/ts-client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { ANCHOR_LEVELS, DO_NOT_CONSIDER_LABEL, FAMILY_LABEL } from "@/lib/labels";
import {
  blankCompetency,
  dropAi,
  competencyFromLibrary,
  issuesAt,
  nextSignalId,
  uniqueId,
  type Draft,
} from "@/lib/plan-draft";

import { AiBadge } from "./assistant/ai-badge";
import { Field, SectionIntro } from "./bits";
import { useBand, useEditor } from "./context";
import { FieldIssues, IssueCounts } from "./field-issues";
import { LibraryPicker } from "./library-picker";

const AUTO_ID = /^new_competency(_\d+)?$/;

/** Rename a competency id everywhere the plan refers to it. */
function renameCompetency(draft: Draft, from: string, to: string) {
  for (const c of draft.competencies) if (c.id === from) c.id = to;
  for (const q of draft.questions) q.competency_ids = q.competency_ids.map((id) => (id === from ? to : id));
  for (const slot of (draft.resume_slots ?? []) as { competency_id?: string }[]) {
    if (slot.competency_id === from) slot.competency_id = to;
  }
}

export function CompetenciesTab() {
  const { draft, edit, readOnly, issues, library, fields } = useEditor();
  const band = useBand();
  const [picking, setPicking] = useState(false);
  const [open, setOpen] = useState<Set<number>>(() => new Set());
  const total = draft.competencies.reduce((sum, c) => sum + (Number(c.weight) || 0), 0);
  const listIssues = issuesAt(issues, "competencies");

  const toggle = (i: number) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(i)) next.delete(i);
      else next.add(i);
      return next;
    });

  const added = new Set(draft.competencies.map((c) => c.library_ref).filter(Boolean));
  const pickerItems = library.competencies
    .filter((c) => (c.family === "core" || c.family === draft.role.family) && (!band || band in c.anchors))
    .map((c) => ({
      key: c.id,
      title: c.name,
      group: c.family === "core" ? "Core (any role)" : FAMILY_LABEL[c.family as keyof typeof FAMILY_LABEL],
      description: c.definition,
      added: added.has(`${c.family}.${c.id}@${c.version}`),
    }));

  function remove(index: number) {
    const comp = draft.competencies[index];
    if (!comp) return;
    const used = draft.questions.filter((q) => q.competency_ids.includes(comp.id)).length;
    const message = used
      ? `Remove "${comp.name || comp.id}"? ${used} question(s) assess it; they will stop referring to it.`
      : `Remove "${comp.name || comp.id}"?`;
    if (!window.confirm(message)) return;
    const signalIds = new Set(comp.signals.map((s) => s.id));
    edit((d) => {
      d.competencies.splice(index, 1);
      for (const q of d.questions) {
        q.competency_ids = q.competency_ids.filter((id) => id !== comp.id);
        q.expected_signals = (q.expected_signals ?? []).filter((s) => !signalIds.has(s));
      }
    });
    setOpen(new Set());
  }

  return (
    <div className="flex flex-col gap-4">
      <SectionIntro>
        What the interview measures. Each competency has observable signals (good and warning signs),
        a 4-level rating description for this level, and a weight. Weights must add up to 100.
      </SectionIntro>
      <div className="flex flex-wrap items-center gap-3">
        <span className={total === 100 ? "text-sm" : "text-sm font-medium text-destructive"}>
          Weights total {total} / 100
        </span>
        <IssueCounts issues={issuesAt(issues, "competencies", true)} />
        {!readOnly && (
          <div className="ml-auto flex gap-2">
            <Button variant="outline" size="sm" onClick={() => setPicking(true)}>
              <Plus /> From library
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                edit((d) => void d.competencies.push(blankCompetency(d)));
                setOpen((prev) => new Set(prev).add(draft.competencies.length));
              }}
            >
              <Plus /> Your own
            </Button>
          </div>
        )}
      </div>
      <FieldIssues issues={listIssues} />
      {draft.competencies.length === 0 && (
        <p className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">
          No competencies yet. 3 to 5 is recommended.
        </p>
      )}
      {draft.competencies.map((comp, i) => (
        <CompetencyCard
          key={i}
          index={i}
          comp={comp}
          open={open.has(i)}
          onToggle={() => toggle(i)}
          onRemove={() => remove(i)}
          jdPresent={Boolean(fields.job_description)}
        />
      ))}
      <LibraryPicker
        open={picking}
        onOpenChange={setPicking}
        title="Add a competency from the library"
        description={band ? `Rating descriptions are taken from the ${band}-level band.` : undefined}
        items={pickerItems}
        onPick={(key) => {
          const item = library.competencies.find((c) => c.id === key);
          if (!item || !band) return;
          edit((d) => void d.competencies.push(competencyFromLibrary(item, band, d)));
        }}
      />
    </div>
  );
}

function CompetencyCard({
  index,
  comp,
  open,
  onToggle,
  onRemove,
  jdPresent,
}: {
  index: number;
  comp: Competency;
  open: boolean;
  onToggle: () => void;
  onRemove: () => void;
  jdPresent: boolean;
}) {
  const { draft, edit, readOnly, issues, meta } = useEditor();
  const path = `competencies[${index}]`;
  const own = issuesAt(issues, path, true);
  // `reworded`: the recruiter changed the wording, so an AI item becomes theirs (D27).
  const change = (fn: (c: Competency) => void, reworded = false) =>
    edit((d) => {
      const c = d.competencies[index];
      if (!c) return;
      fn(c);
      if (reworded) d.competencies[index] = dropAi(c);
    });
  const dnc = new Set(comp.do_not_consider ?? meta.base_do_not_consider);
  const questionCount = draft.questions.filter((q) => q.competency_ids.includes(comp.id)).length;

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-center gap-2">
        <button type="button" onClick={onToggle} className="flex flex-1 items-center gap-2 text-left">
          {open ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
          <span className="font-medium">{comp.name || "Untitled competency"}</span>
          {comp.must_pass && <Badge variant="destructive">Must pass</Badge>}
          <Badge variant="outline">{comp.library_ref ? "Library" : "Your own"}</Badge>
          {comp.language_skill && <Badge variant="destructive">Language skill</Badge>}
        </button>
        <AiBadge ai={comp.ai} readOnly={readOnly} onReviewed={() => change((c) => void (c.ai = c.ai && { ...c.ai, reviewed: true }))} />
        <span className="text-sm text-muted-foreground">
          weight {comp.weight} · {questionCount} question{questionCount === 1 ? "" : "s"}
        </span>
        {own.length > 0 && <IssueCounts issues={own} />}
        {!readOnly && (
          <Button variant="ghost" size="icon-sm" aria-label="Remove competency" onClick={onRemove}>
            <Trash2 />
          </Button>
        )}
      </CardHeader>
      {open && (
        <CardContent className="flex flex-col gap-4">
          <FieldIssues issues={issuesAt(issues, path)} />
          <div className="grid gap-4 sm:grid-cols-[1fr_8rem_auto]">
            <Field label="Name" htmlFor={`${path}-name`}>
              <Input
                id={`${path}-name`}
                value={comp.name}
                maxLength={80}
                disabled={readOnly}
                onChange={(e) => change((c) => void (c.name = e.target.value), true)}
                onBlur={() => {
                  if (!AUTO_ID.test(comp.id) || !comp.name.trim()) return;
                  edit((d) => {
                    const taken = d.competencies.filter((_, j) => j !== index).map((c) => c.id);
                    renameCompetency(d, comp.id, uniqueId(comp.name, taken));
                  });
                }}
              />
              <FieldIssues issues={issuesAt(issues, `${path}.name`)} />
            </Field>
            <Field label="Weight" htmlFor={`${path}-weight`}>
              <Input
                id={`${path}-weight`}
                type="number"
                min={1}
                max={100}
                value={comp.weight}
                disabled={readOnly}
                onChange={(e) => change((c) => void (c.weight = Number(e.target.value)))}
              />
              <FieldIssues issues={issuesAt(issues, `${path}.weight`)} />
            </Field>
            <Field label="Must pass">
              <div className="flex h-8 items-center">
                <Switch
                  checked={comp.must_pass}
                  disabled={readOnly}
                  onCheckedChange={(checked) => change((c) => void (c.must_pass = checked))}
                />
              </div>
            </Field>
          </div>
          <p className="-mt-2 text-xs text-muted-foreground">
            Id <code>{comp.id}</code>
            {comp.library_ref && (
              <>
                {" "}· from library <code>{comp.library_ref}</code>
              </>
            )}
          </p>
          <Field label="Definition" htmlFor={`${path}-definition`}>
            <Textarea
              id={`${path}-definition`}
              rows={2}
              maxLength={500}
              value={comp.definition}
              disabled={readOnly}
              onChange={(e) => change((c) => void (c.definition = e.target.value), true)}
            />
            <FieldIssues issues={issuesAt(issues, `${path}.definition`)} />
          </Field>
          <Field
            label="Why it matters for this job"
            htmlFor={`${path}-jr`}
            hint={jdPresent ? "Quote or point to the part of the job description it comes from." : "Add the job description on the Role tab to quote from it."}
          >
            <Textarea
              id={`${path}-jr`}
              rows={2}
              maxLength={500}
              value={comp.job_relatedness}
              disabled={readOnly}
              onChange={(e) => change((c) => void (c.job_relatedness = e.target.value))}
            />
            <FieldIssues issues={issuesAt(issues, `${path}.job_relatedness`)} />
          </Field>

          <SignalsEditor index={index} comp={comp} />

          <div className="flex flex-col gap-2">
            <h4 className="text-sm font-medium">Rating descriptions (what each level sounds like)</h4>
            <FieldIssues issues={issuesAt(issues, `${path}.anchors`)} />
            {ANCHOR_LEVELS.map(({ field, label }) => (
              <Field key={field} label={label} htmlFor={`${path}-${field}`}>
                <Textarea
                  id={`${path}-${field}`}
                  rows={2}
                  maxLength={600}
                  value={comp.anchors?.[field] ?? ""}
                  disabled={readOnly}
                  onChange={(e) =>
                    change((c) => {
                      c.anchors = { ...c.anchors, [field]: e.target.value };
                    }, true)
                  }
                />
                <FieldIssues issues={issuesAt(issues, `${path}.anchors.${field}`)} />
              </Field>
            ))}
          </div>
          <Field
            label="When there isn't enough evidence"
            htmlFor={`${path}-ie`}
            hint="What the evaluator should say instead of guessing a score."
          >
            <Textarea
              id={`${path}-ie`}
              rows={2}
              maxLength={400}
              value={comp.insufficient_evidence}
              disabled={readOnly}
              onChange={(e) => change((c) => void (c.insufficient_evidence = e.target.value))}
            />
            <FieldIssues issues={issuesAt(issues, `${path}.insufficient_evidence`)} />
          </Field>
          <div className="flex flex-col gap-2">
            <h4 className="text-sm font-medium">Never judge on</h4>
            <div className="flex flex-wrap gap-x-5 gap-y-2">
              {[...meta.base_do_not_consider, ...meta.optional_do_not_consider].map((item: DoNotConsider) => {
                const locked = meta.base_do_not_consider.includes(item);
                return (
                  <label key={item} className="flex items-center gap-2 text-sm">
                    <Checkbox
                      checked={locked || dnc.has(item)}
                      disabled={readOnly || locked}
                      onCheckedChange={(checked) =>
                        change((c) => {
                          const set = new Set(c.do_not_consider ?? meta.base_do_not_consider);
                          if (checked) set.add(item);
                          else set.delete(item);
                          c.do_not_consider = [...meta.base_do_not_consider, ...meta.optional_do_not_consider].filter((x) => set.has(x) || meta.base_do_not_consider.includes(x));
                        })
                      }
                    />
                    {DO_NOT_CONSIDER_LABEL[item]}
                    {locked && <span className="text-xs text-muted-foreground">(always)</span>}
                  </label>
                );
              })}
            </div>
          </div>
          <label className="flex items-start gap-3 text-sm">
            <Switch
              checked={comp.language_skill}
              disabled={readOnly}
              onCheckedChange={(checked) => change((c) => void (c.language_skill = checked))}
            />
            <span>
              This competency is a language skill the job truly needs (for example, written English for email support).
              <span className="block text-xs text-muted-foreground">
                High risk of unfair bias: results are always reviewed by a person.
              </span>
            </span>
          </label>
          <FieldIssues issues={issuesAt(issues, `${path}.language_skill`)} />
        </CardContent>
      )}
    </Card>
  );
}

function SignalsEditor({ index, comp }: { index: number; comp: Competency }) {
  const { edit, readOnly, issues } = useEditor();
  const path = `competencies[${index}]`;
  const groups = [
    { positive: true, title: "Good signs", hint: "What a strong answer contains." },
    { positive: false, title: "Warning signs", hint: "What a weak answer contains." },
  ];

  return (
    <div className="flex flex-col gap-2">
      <h4 className="text-sm font-medium">Signals</h4>
      <FieldIssues issues={issuesAt(issues, `${path}.signals`)} />
      <div className="grid gap-4 md:grid-cols-2">
        {groups.map(({ positive, title, hint }) => (
          <div key={title} className="flex flex-col gap-2">
            <p className="text-xs text-muted-foreground">
              <span className="font-medium text-foreground">{title}</span> · {hint}
            </p>
            {comp.signals.map((signal, j) =>
              signal.id.includes("+") === positive ? (
                <div key={signal.id} className="flex flex-col gap-1">
                  <div className="flex items-center gap-2">
                    <Badge variant={positive ? "secondary" : "outline"} className="font-mono">
                      {signal.id}
                    </Badge>
                    <Input
                      value={signal.text}
                      maxLength={300}
                      disabled={readOnly}
                      aria-label={`Signal ${signal.id}`}
                      onChange={(e) =>
                        edit((d) => {
                          const c = d.competencies[index];
                          const s = c?.signals[j];
                          if (!c || !s) return;
                          s.text = e.target.value;
                          d.competencies[index] = dropAi(c);
                        })
                      }
                    />
                    {!readOnly && (
                      <Button
                        variant="ghost"
                        size="icon-sm"
                        aria-label={`Remove signal ${signal.id}`}
                        onClick={() =>
                          edit((d) => {
                            d.competencies[index]?.signals.splice(j, 1);
                            for (const q of d.questions) {
                              q.expected_signals = (q.expected_signals ?? []).filter((s) => s !== signal.id);
                            }
                          })
                        }
                      >
                        <Trash2 />
                      </Button>
                    )}
                  </div>
                  <FieldIssues issues={issuesAt(issues, `${path}.signals[${j}]`, true)} />
                </div>
              ) : null,
            )}
            {!readOnly && (
              <Button
                variant="ghost"
                size="sm"
                className="self-start"
                onClick={() =>
                  edit((d) => {
                    const c = d.competencies[index];
                    if (c) c.signals.push({ id: nextSignalId(c, d, positive), text: "" });
                  })
                }
              >
                <Plus /> Add {positive ? "good sign" : "warning sign"}
              </Button>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
