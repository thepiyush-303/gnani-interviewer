"use client";

import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { formatSeconds, issuesAt } from "@/lib/plan-draft";

import { Field, SectionIntro } from "./bits";
import { useEditor } from "./context";
import { FieldIssues } from "./field-issues";

export function SettingsTab() {
  const { draft, edit, readOnly, issues, meta } = useEditor();
  const s = draft.settings;
  const seg = meta.fixed_segments;
  const toggles = [
    { key: "warmup", label: "Warm-up chat", hint: `An easy opening exchange (${formatSeconds(seg.warmup_s)}), not scored.` },
    { key: "practice_question", label: "Practice question", hint: "A short unscored question so the candidate gets used to the voice interviewer." },
    { key: "candidate_qa", label: "Candidate questions at the end", hint: `Time for the candidate to ask about the role (${formatSeconds(seg.candidate_qa_s)}).` },
    {
      key: "proctoring",
      label: "Proctoring: camera, entire screen and full screen",
      hint: "Records the camera and screen, pauses when the candidate leaves the window, and notes looking away or reading. Notes for a person to check; they never change a score. Needs Chrome or Edge.",
    },
  ] as const;

  return (
    <div className="flex max-w-2xl flex-col gap-5">
      <SectionIntro>How the interviewer behaves. Voice and scheduling options arrive in later phases.</SectionIntro>
      <Field
        label="Follow-up probes per question (0–3)"
        htmlFor="max-probes"
        hint="How many times the interviewer may dig deeper when an answer is vague."
      >
        <Input
          id="max-probes"
          type="number"
          min={0}
          max={3}
          className="w-24"
          value={s.max_probes ?? 2}
          disabled={readOnly}
          onChange={(e) => edit((d) => void (d.settings = { ...d.settings, max_probes: Number(e.target.value) }))}
        />
        <FieldIssues issues={issuesAt(issues, "settings.max_probes")} />
      </Field>
      {toggles.map(({ key, label, hint }) => (
        <label key={key} className="flex items-start gap-3 text-sm">
          <Switch
            checked={s[key] ?? true}
            disabled={readOnly}
            onCheckedChange={(checked) => edit((d) => void (d.settings = { ...d.settings, [key]: checked }))}
          />
          <span>
            {label}
            <span className="block text-xs text-muted-foreground">{hint}</span>
          </span>
        </label>
      ))}
      <FieldIssues issues={issuesAt(issues, "settings", true)} />
    </div>
  );
}
