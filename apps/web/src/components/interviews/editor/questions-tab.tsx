"use client";

import { ArrowDown, ArrowUp, ChevronDown, ChevronRight, Plus, Trash2 } from "lucide-react";
import { useState } from "react";

import type { ProbeType, Question, QuestionType } from "@interviewer/ts-client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { PROBE_TYPE_LABEL, QUESTION_TYPE_LABEL } from "@/lib/labels";
import {
  blankQuestion,
  formatSeconds,
  issuesAt,
  itemIds,
  markReworded,
  moveItem,
  questionFromLibrary,
  uniqueId,
} from "@/lib/plan-draft";

import { AiBadge } from "./assistant/ai-badge";
import { Field, SectionIntro } from "./bits";
import { useBand, useEditor } from "./context";
import { FieldIssues, IssueCounts } from "./field-issues";
import { LibraryPicker } from "./library-picker";

const AUTO_ID = /^new_question(_\d+)?$/;

export function QuestionsTab() {
  const { draft, edit, readOnly, issues, library } = useEditor();
  const band = useBand();
  const [picking, setPicking] = useState(false);
  const [open, setOpen] = useState<Set<number>>(() => new Set());

  // Library ids of the plan's competencies -> the plan's own competency name.
  const planCompetency = new Map(
    draft.competencies
      .filter((c) => c.library_ref)
      .map((c) => [c.library_ref!.split(".")[1]?.split("@")[0] ?? "", c.name] as const),
  );
  const addedRefs = new Set(draft.questions.map((q) => q.library_ref).filter(Boolean));
  const pickerItems = library.questions
    .filter((q) => planCompetency.has(q.competency_ids[0] ?? "") && (!band || q.bands.includes(band)))
    .map((q) => ({
      key: q.id,
      title: q.text,
      group: planCompetency.get(q.competency_ids[0] ?? ""),
      description: `${QUESTION_TYPE_LABEL[q.type]} · about ${formatSeconds(q.default_time_alloc_s)} · difficulty ${q.difficulty}/3`,
      added: addedRefs.has(`question.${q.id}@${q.version}`),
    }));

  const toggle = (i: number) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(i)) next.delete(i);
      else next.add(i);
      return next;
    });

  const move = (from: number, to: number) => {
    edit((d) => void (d.questions = moveItem(d.questions, from, to)));
    setOpen(new Set());
  };

  return (
    <div className="flex flex-col gap-4">
      <SectionIntro>
        Asked in this order. Must-cover questions are always asked; others only if time allows. Each
        question assesses one competency (or two, primary first) and lists the signals a good answer shows.
      </SectionIntro>
      <div className="flex flex-wrap items-center gap-3">
        <span className="text-sm">{draft.questions.length} questions</span>
        <IssueCounts issues={issuesAt(issues, "questions", true)} />
        {!readOnly && (
          <div className="ml-auto flex gap-2">
            <Button variant="outline" size="sm" onClick={() => setPicking(true)} disabled={draft.competencies.length === 0}>
              <Plus /> From library
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                edit((d) => void d.questions.push(blankQuestion(d, d.competencies[0]?.id)));
                setOpen((prev) => new Set(prev).add(draft.questions.length));
              }}
            >
              <Plus /> Your own
            </Button>
          </div>
        )}
      </div>
      <FieldIssues issues={issuesAt(issues, "questions")} />
      {draft.questions.length === 0 && (
        <p className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">
          No questions yet. Add competencies first, then questions for them.
        </p>
      )}
      {draft.questions.map((question, i) => (
        <QuestionCard
          key={i}
          index={i}
          question={question}
          open={open.has(i)}
          onToggle={() => toggle(i)}
          onMove={(to) => move(i, to)}
          onRemove={() => {
            if (!window.confirm("Remove this question?")) return;
            edit((d) => void d.questions.splice(i, 1));
            setOpen(new Set());
          }}
        />
      ))}
      <LibraryPicker
        open={picking}
        onOpenChange={setPicking}
        title="Add a question from the library"
        description="Showing questions for the library competencies in this plan, at this level."
        items={pickerItems}
        onPick={(key) => {
          const item = library.questions.find((q) => q.id === key);
          if (item) edit((d) => void d.questions.push(questionFromLibrary(item, d)));
        }}
      />
    </div>
  );
}

function QuestionCard({
  index,
  question,
  open,
  onToggle,
  onMove,
  onRemove,
}: {
  index: number;
  question: Question;
  open: boolean;
  onToggle: () => void;
  onMove: (to: number) => void;
  onRemove: () => void;
}) {
  const { draft, edit, readOnly, issues } = useEditor();
  const path = `questions[${index}]`;
  const own = issuesAt(issues, path, true);
  const change = (fn: (q: Question) => void, reworded = false) =>
    edit((d) => {
      const q = d.questions[index];
      if (!q) return;
      fn(q);
      if (reworded) d.questions[index] = markReworded(q);
    });
  const competencyName = (id: string) => draft.competencies.find((c) => c.id === id)?.name || id;
  const signals = draft.competencies
    .filter((c) => question.competency_ids.includes(c.id))
    .flatMap((c) => c.signals.filter((s) => s.id.includes("+")));
  const provenance =
    question.source === "library" ? "Library" : question.library_ref ? "Adapted from library" : question.source === "ai_generated" ? "AI suggestion" : "Your own";

  return (
    <Card>
      <CardHeader className="flex flex-col gap-2">
        {/* Row 1 never wraps, so the move and remove buttons stay put however many badges row 2 has. */}
        <div className="flex w-full items-center gap-2">
          <span className="w-6 shrink-0 text-sm text-muted-foreground">{index + 1}.</span>
          <button type="button" onClick={onToggle} className="flex min-w-0 flex-1 items-center gap-2 text-left">
            {open ? <ChevronDown className="size-4 shrink-0" /> : <ChevronRight className="size-4 shrink-0" />}
            <span className="truncate font-medium">{question.text || "Untitled question"}</span>
          </button>
          {!readOnly && (
            <span className="flex shrink-0">
              <Button variant="ghost" size="icon-sm" aria-label="Move up" disabled={index === 0} onClick={() => onMove(index - 1)}>
                <ArrowUp />
              </Button>
              <Button variant="ghost" size="icon-sm" aria-label="Move down" disabled={index === draft.questions.length - 1} onClick={() => onMove(index + 1)}>
                <ArrowDown />
              </Button>
              <Button variant="ghost" size="icon-sm" aria-label="Remove question" onClick={onRemove}>
                <Trash2 />
              </Button>
            </span>
          )}
        </div>
        <div className="flex w-full flex-wrap items-center gap-2 pl-8">
          {question.ai ? (
            <AiBadge ai={question.ai} readOnly={readOnly} onReviewed={() => change((q) => void (q.ai = q.ai && { ...q.ai, reviewed: true }))} />
          ) : (
            <Badge variant="outline">{provenance}</Badge>
          )}
          {!question.must_cover && <Badge variant="secondary">If time allows</Badge>}
          <span className="text-sm text-muted-foreground">
            {formatSeconds(question.time_alloc_s)} · {question.competency_ids.map(competencyName).join(", ") || "no competency"}
          </span>
          {own.length > 0 && <IssueCounts issues={own} />}
        </div>
      </CardHeader>
      {open && (
        <CardContent className="flex flex-col gap-4">
          <FieldIssues issues={issuesAt(issues, path)} />
          <Field
            label="Question, as the interviewer will say it"
            htmlFor={`${path}-text`}
            hint={question.source === "library" ? "Rewording a library question makes it your own question (the original stays recorded)." : undefined}
          >
            <Textarea
              id={`${path}-text`}
              rows={2}
              maxLength={400}
              value={question.text}
              disabled={readOnly}
              onChange={(e) => change((q) => void (q.text = e.target.value), true)}
              onBlur={() => {
                if (!AUTO_ID.test(question.id) || question.text.trim().length < 10) return;
                const base = question.text.split(/\s+/).slice(0, 5).join(" ");
                edit((d) => {
                  const q = d.questions[index];
                  if (q) q.id = uniqueId(base, itemIds(d).filter((id) => id !== q.id));
                });
              }}
            />
            <FieldIssues issues={issuesAt(issues, `${path}.text`)} />
          </Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Main competency" htmlFor={`${path}-c0`}>
              <NativeSelect
                id={`${path}-c0`}
                className="w-full"
                value={question.competency_ids[0] ?? ""}
                disabled={readOnly}
                onChange={(e) =>
                  change((q) => {
                    const second = q.competency_ids[1];
                    q.competency_ids = [e.target.value, ...(second && second !== e.target.value ? [second] : [])];
                  })
                }
              >
                <option value="" disabled>
                  Choose…
                </option>
                {draft.competencies.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name || c.id}
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Second competency (optional)" htmlFor={`${path}-c1`}>
              <NativeSelect
                id={`${path}-c1`}
                className="w-full"
                value={question.competency_ids[1] ?? ""}
                disabled={readOnly || !question.competency_ids[0]}
                onChange={(e) =>
                  change((q) => {
                    const first = q.competency_ids[0];
                    if (!first) return;
                    q.competency_ids = e.target.value ? [first, e.target.value] : [first];
                  })
                }
              >
                <option value="">None</option>
                {draft.competencies
                  .filter((c) => c.id !== question.competency_ids[0])
                  .map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name || c.id}
                    </option>
                  ))}
              </NativeSelect>
            </Field>
          </div>
          <FieldIssues issues={issuesAt(issues, `${path}.competency_ids`, true)} />
          <div className="grid gap-4 sm:grid-cols-4">
            <Field label="Type" htmlFor={`${path}-type`} className="sm:col-span-2">
              <NativeSelect
                id={`${path}-type`}
                className="w-full"
                value={question.type}
                disabled={readOnly}
                onChange={(e) => change((q) => void (q.type = e.target.value as QuestionType))}
              >
                {Object.entries(QUESTION_TYPE_LABEL).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Time (seconds)" htmlFor={`${path}-time`} hint={formatSeconds(question.time_alloc_s || 0)}>
              <Input
                id={`${path}-time`}
                type="number"
                min={60}
                max={900}
                step={30}
                value={question.time_alloc_s}
                disabled={readOnly}
                onChange={(e) => change((q) => void (q.time_alloc_s = Number(e.target.value)))}
              />
              <FieldIssues issues={issuesAt(issues, `${path}.time_alloc_s`)} />
            </Field>
            <Field label="Difficulty" htmlFor={`${path}-difficulty`}>
              <NativeSelect
                id={`${path}-difficulty`}
                className="w-full"
                value={String(question.difficulty ?? 2)}
                disabled={readOnly}
                onChange={(e) => change((q) => void (q.difficulty = Number(e.target.value)))}
              >
                <option value="1">1 · easier</option>
                <option value="2">2 · typical</option>
                <option value="3">3 · harder</option>
              </NativeSelect>
            </Field>
          </div>
          <label className="flex items-center gap-3 text-sm">
            <Switch
              checked={question.must_cover}
              disabled={readOnly}
              onCheckedChange={(checked) => change((q) => void (q.must_cover = checked))}
            />
            Must cover (always asked). Off: asked only if time allows.
          </label>

          <div className="flex flex-col gap-2">
            <h4 className="text-sm font-medium">Signals a good answer shows</h4>
            {signals.length === 0 && <p className="text-xs text-muted-foreground">The chosen competencies have no good signs yet.</p>}
            <div className="flex flex-col gap-1.5">
              {signals.map((s) => (
                <label key={s.id} className="flex items-start gap-2 text-sm">
                  <Checkbox
                    checked={(question.expected_signals ?? []).includes(s.id)}
                    disabled={readOnly}
                    onCheckedChange={(checked) =>
                      change((q) => {
                        const current = q.expected_signals ?? [];
                        q.expected_signals = checked
                          ? [...current.filter((x) => x !== s.id), s.id]
                          : current.filter((x) => x !== s.id);
                      })
                    }
                  />
                  <span>
                    <code className="text-xs">{s.id}</code> {s.text}
                  </span>
                </label>
              ))}
            </div>
            <FieldIssues issues={issuesAt(issues, `${path}.expected_signals`, true)} />
          </div>

          <div className="flex flex-col gap-2">
            <h4 className="text-sm font-medium">Other ways to ask it (variants)</h4>
            <p className="text-xs text-muted-foreground">The interviewer may use one so candidates don&apos;t all hear identical wording.</p>
            {(question.variants ?? []).map((variant, j) => (
              <div key={j} className="flex flex-col gap-1">
                <div className="flex gap-2">
                  <Textarea
                    rows={1}
                    maxLength={400}
                    value={variant}
                    disabled={readOnly}
                    aria-label={`Variant ${j + 1}`}
                    onChange={(e) =>
                      change((q) => {
                        q.variants = [...(q.variants ?? [])];
                        q.variants[j] = e.target.value;
                      }, true)
                    }
                  />
                  {!readOnly && (
                    <Button variant="ghost" size="icon-sm" aria-label="Remove variant" onClick={() => change((q) => void (q.variants = (q.variants ?? []).filter((_, k) => k !== j)), true)}>
                      <Trash2 />
                    </Button>
                  )}
                </div>
                <FieldIssues issues={issuesAt(issues, `${path}.variants[${j}]`)} />
              </div>
            ))}
            {!readOnly && (question.variants ?? []).length < 5 && (
              <Button variant="ghost" size="sm" className="self-start" onClick={() => change((q) => void (q.variants = [...(q.variants ?? []), ""]), true)}>
                <Plus /> Add variant
              </Button>
            )}
          </div>

          <div className="flex flex-col gap-2">
            <h4 className="text-sm font-medium">Follow-up probes</h4>
            <p className="text-xs text-muted-foreground">Used when an answer is vague; at most the number set on the Settings tab per question.</p>
            {(question.probes ?? []).map((probe, j) => (
              <div key={j} className="flex flex-col gap-1">
                <div className="flex flex-wrap gap-2 sm:flex-nowrap">
                  <NativeSelect
                    value={probe.type}
                    disabled={readOnly}
                    aria-label={`Probe ${j + 1} type`}
                    onChange={(e) =>
                      change((q) => {
                        const p = q.probes?.[j];
                        if (p) p.type = e.target.value as ProbeType;
                      }, true)
                    }
                  >
                    {Object.entries(PROBE_TYPE_LABEL).map(([value, label]) => (
                      <option key={value} value={value}>
                        {label}
                      </option>
                    ))}
                  </NativeSelect>
                  <Input
                    value={probe.text}
                    maxLength={300}
                    disabled={readOnly}
                    aria-label={`Probe ${j + 1}`}
                    onChange={(e) =>
                      change((q) => {
                        const p = q.probes?.[j];
                        if (p) p.text = e.target.value;
                      }, true)
                    }
                  />
                  {!readOnly && (
                    <Button variant="ghost" size="icon-sm" aria-label="Remove probe" onClick={() => change((q) => void (q.probes = (q.probes ?? []).filter((_, k) => k !== j)), true)}>
                      <Trash2 />
                    </Button>
                  )}
                </div>
                <FieldIssues issues={issuesAt(issues, `${path}.probes[${j}]`, true)} />
              </div>
            ))}
            {!readOnly && (question.probes ?? []).length < 6 && (
              <Button
                variant="ghost"
                size="sm"
                className="self-start"
                onClick={() => change((q) => void (q.probes = [...(q.probes ?? []), { type: "specificity", text: "" }]), true)}
              >
                <Plus /> Add probe
              </Button>
            )}
          </div>
          <p className="text-xs text-muted-foreground">
            Id <code>{question.id}</code>
            {question.library_ref && (
              <>
                {" "}· {question.source === "library" ? "from" : "adapted from"} <code>{question.library_ref}</code>
              </>
            )}
          </p>
        </CardContent>
      )}
    </Card>
  );
}
