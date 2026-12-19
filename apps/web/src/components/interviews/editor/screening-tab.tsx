"use client";

import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";

import type { ScreeningAnswerType, ScreeningQuestion } from "@interviewer/ts-client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { ANSWER_TYPE_LABEL } from "@/lib/labels";
import { blankScreening, dropAi, issuesAt, screeningFromLibrary } from "@/lib/plan-draft";

import { AiBadge } from "./assistant/ai-badge";
import { Field, SectionIntro } from "./bits";
import { useEditor } from "./context";
import { FieldIssues } from "./field-issues";
import { LibraryPicker } from "./library-picker";

export function ScreeningTab() {
  const { draft, edit, readOnly, issues, library } = useEditor();
  const [picking, setPicking] = useState(false);
  const added = new Set(draft.screening.map((s) => s.library_ref).filter(Boolean));

  return (
    <div className="flex flex-col gap-4">
      <SectionIntro>
        Quick eligibility facts asked before the interview, such as notice period or shift availability.
        They are never scored. An answer you mark as a flag is only highlighted for a person to review;
        it never rejects anyone automatically.
      </SectionIntro>
      {!readOnly && (
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={() => setPicking(true)}>
            <Plus /> From library
          </Button>
          <Button variant="outline" size="sm" onClick={() => edit((d) => void d.screening.push(blankScreening(d)))}>
            <Plus /> Your own
          </Button>
        </div>
      )}
      <FieldIssues issues={issuesAt(issues, "screening")} />
      {draft.screening.length === 0 && (
        <p className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">No screening questions.</p>
      )}
      {draft.screening.map((item, i) => (
        <ScreeningCard key={i} index={i} item={item} />
      ))}
      <LibraryPicker
        open={picking}
        onOpenChange={setPicking}
        title="Add a screening question"
        items={library.screening.map((s) => ({
          key: s.id,
          title: s.text,
          description: ANSWER_TYPE_LABEL[s.answer_type] + (s.options?.length ? `: ${s.options.join(" / ")}` : ""),
          added: added.has(`screening.${s.id}@${s.version}`),
        }))}
        onPick={(key) => {
          const item = library.screening.find((s) => s.id === key);
          if (item) edit((d) => void d.screening.push(screeningFromLibrary(item, d)));
        }}
      />
    </div>
  );
}

function ScreeningCard({ index, item }: { index: number; item: ScreeningQuestion }) {
  const { edit, readOnly, issues } = useEditor();
  const path = `screening[${index}]`;
  const change = (fn: (s: ScreeningQuestion) => void, reworded = false) =>
    edit((d) => {
      const s = d.screening[index];
      if (!s) return;
      fn(s);
      if (reworded) d.screening[index] = dropAi(s);
    });
  const options = item.options ?? [];
  const flags = new Set(item.flag_if ?? []);

  return (
    <Card>
      <CardContent className="flex flex-col gap-3 pt-4">
        <div className="flex items-start gap-2">
          <Field label="Question" htmlFor={`${path}-text`} className="flex-1">
            <Input
              id={`${path}-text`}
              value={item.text}
              maxLength={300}
              disabled={readOnly}
              onChange={(e) => change((s) => void (s.text = e.target.value), true)}
            />
          </Field>
          {item.ai ? (
            <span className="mt-7 flex items-center gap-2">
              <AiBadge ai={item.ai} readOnly={readOnly} onReviewed={() => change((s) => void (s.ai = s.ai && { ...s.ai, reviewed: true }))} />
            </span>
          ) : (
            <Badge variant="outline" className="mt-7">
              {item.library_ref ? "Library" : "Your own"}
            </Badge>
          )}
          {!readOnly && (
            <Button variant="ghost" size="icon-sm" className="mt-6" aria-label="Remove screening question" onClick={() => edit((d) => void d.screening.splice(index, 1))}>
              <Trash2 />
            </Button>
          )}
        </div>
        <FieldIssues issues={issuesAt(issues, path, true)} />
        <Field label="Answer type" htmlFor={`${path}-type`}>
          <NativeSelect
            id={`${path}-type`}
            value={item.answer_type}
            disabled={readOnly}
            onChange={(e) =>
              change((s) => {
                s.answer_type = e.target.value as ScreeningAnswerType;
                s.options = s.answer_type === "enum" ? (s.options?.length ? s.options : ["", ""]) : [];
                s.flag_if = [];
              })
            }
          >
            {Object.entries(ANSWER_TYPE_LABEL).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </NativeSelect>
        </Field>
        {item.answer_type === "enum" && (
          <div className="flex flex-col gap-2">
            <p className="text-sm font-medium">Choices (tick the ones to flag for review)</p>
            {options.map((option, j) => (
              <div key={j} className="flex items-center gap-2">
                <Checkbox
                  checked={flags.has(option) && option !== ""}
                  disabled={readOnly || !option}
                  aria-label={`Flag "${option}"`}
                  onCheckedChange={(checked) =>
                    change((s) => {
                      const set = new Set(s.flag_if ?? []);
                      if (checked) set.add(option);
                      else set.delete(option);
                      s.flag_if = (s.options ?? []).filter((o) => set.has(o));
                    })
                  }
                />
                <Input
                  value={option}
                  maxLength={80}
                  disabled={readOnly}
                  aria-label={`Choice ${j + 1}`}
                  onChange={(e) =>
                    change((s) => {
                      const next = [...(s.options ?? [])];
                      const old = next[j];
                      next[j] = e.target.value;
                      s.options = next;
                      s.flag_if = (s.flag_if ?? []).map((f) => (f === old ? e.target.value : f));
                    })
                  }
                />
                {!readOnly && (
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    aria-label="Remove choice"
                    onClick={() =>
                      change((s) => {
                        s.options = (s.options ?? []).filter((_, k) => k !== j);
                        s.flag_if = (s.flag_if ?? []).filter((f) => f !== option);
                      })
                    }
                  >
                    <Trash2 />
                  </Button>
                )}
              </div>
            ))}
            {!readOnly && options.length < 10 && (
              <Button variant="ghost" size="sm" className="self-start" onClick={() => change((s) => void (s.options = [...(s.options ?? []), ""]))}>
                <Plus /> Add choice
              </Button>
            )}
          </div>
        )}
        {item.answer_type === "boolean" && (
          <Field label="Flag for review when the answer is" htmlFor={`${path}-flag`}>
            <NativeSelect
              id={`${path}-flag`}
              value={item.flag_if?.[0] ?? ""}
              disabled={readOnly}
              onChange={(e) => change((s) => void (s.flag_if = e.target.value ? [e.target.value] : []))}
            >
              <option value="">Never flag</option>
              <option value="true">Yes</option>
              <option value="false">No</option>
            </NativeSelect>
          </Field>
        )}
      </CardContent>
    </Card>
  );
}
