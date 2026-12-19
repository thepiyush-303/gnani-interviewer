"use client";

import type { RoleFamily, RoleLevel } from "@interviewer/ts-client";

import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { FAMILY_LABEL, LEVEL_LABEL } from "@/lib/labels";
import { issuesAt } from "@/lib/plan-draft";

import { Field, SectionIntro } from "./bits";
import { useEditor } from "./context";
import { FieldIssues } from "./field-issues";

export function RoleTab() {
  const { draft, edit, fields, setField, readOnly, issues, meta } = useEditor();
  const role = draft.role;
  const levels = meta.families.find((f) => f.family === role.family)?.levels ?? [];

  return (
    <div className="flex max-w-3xl flex-col gap-4">
      <SectionIntro>
        The job this interview is for. The title is what candidates see. The job description
        helps you explain why each competency matters for this job.
      </SectionIntro>
      <Field label="Job title" htmlFor="role-title">
        <Input
          id="role-title"
          value={role.title ?? ""}
          maxLength={120}
          disabled={readOnly}
          onChange={(e) => edit((d) => void (d.role.title = e.target.value))}
        />
        <FieldIssues issues={issuesAt(issues, "role.title")} />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Role family" htmlFor="role-family">
          <NativeSelect
            id="role-family"
            className="w-full"
            value={role.family ?? ""}
            disabled={readOnly}
            onChange={(e) =>
              edit((d) => {
                const family = e.target.value as RoleFamily;
                d.role.family = family;
                const allowed = meta.families.find((f) => f.family === family)?.levels ?? [];
                if (!d.role.level || !allowed.includes(d.role.level)) d.role.level = allowed[0];
              })
            }
          >
            {meta.families.map((f) => (
              <option key={f.family} value={f.family}>
                {FAMILY_LABEL[f.family]}
              </option>
            ))}
          </NativeSelect>
          <FieldIssues issues={issuesAt(issues, "role.family")} />
        </Field>
        <Field
          label="Level"
          htmlFor="role-level"
          hint="Changing the level doesn't rewrite rating descriptions you already have."
        >
          <NativeSelect
            id="role-level"
            className="w-full"
            value={role.level ?? ""}
            disabled={readOnly}
            onChange={(e) => edit((d) => void (d.role.level = e.target.value as RoleLevel))}
          >
            {levels.map((l) => (
              <option key={l} value={l}>
                {LEVEL_LABEL[l]}
              </option>
            ))}
          </NativeSelect>
          <FieldIssues issues={issuesAt(issues, "role.level")} />
        </Field>
      </div>
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="Department (optional)" htmlFor="role-department">
          <Input
            id="role-department"
            value={fields.department}
            maxLength={120}
            disabled={readOnly}
            onChange={(e) => setField("department", e.target.value)}
          />
        </Field>
        <Field label="Location (optional)" htmlFor="role-location">
          <Input
            id="role-location"
            value={role.location ?? ""}
            maxLength={120}
            disabled={readOnly}
            onChange={(e) => edit((d) => void (d.role.location = e.target.value || null))}
          />
          <FieldIssues issues={issuesAt(issues, "role.location")} />
        </Field>
        <Field label="Length (minutes, 10–45)" htmlFor="role-duration">
          <Input
            id="role-duration"
            type="number"
            min={10}
            max={45}
            value={role.duration_min ?? ""}
            disabled={readOnly}
            onChange={(e) => edit((d) => void (d.role.duration_min = Number(e.target.value)))}
          />
          <FieldIssues issues={issuesAt(issues, "role.duration_min")} />
        </Field>
      </div>
      <Field label="Interview language" hint="More languages arrive with the voice interview phases.">
        <p className="text-sm">{(role.languages ?? ["en-IN"]).join(", ")}</p>
      </Field>
      <Field label="Job description (optional)" htmlFor="role-jd">
        <Textarea
          id="role-jd"
          rows={10}
          maxLength={20000}
          value={fields.job_description}
          disabled={readOnly}
          onChange={(e) => setField("job_description", e.target.value)}
        />
      </Field>
    </div>
  );
}
