"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import type { LibraryTemplate, PlanMeta, RoleFamily, RoleLevel } from "@interviewer/ts-client";

import { useMe } from "@/components/app/me-context";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, call, errorMessage } from "@/lib/client";
import { FAMILY_LABEL, LEVEL_LABEL } from "@/lib/labels";
import { cn } from "@/lib/utils";

type Start = { kind: "template"; id: string } | { kind: "blank" };

export function NewInterview() {
  const router = useRouter();
  const { can } = useMe();
  const [templates, setTemplates] = useState<LibraryTemplate[]>([]);
  const [meta, setMeta] = useState<PlanMeta | null>(null);
  const [start, setStart] = useState<Start | null>(null);
  const [title, setTitle] = useState("");
  const [department, setDepartment] = useState("");
  const [location, setLocation] = useState("");
  const [jd, setJd] = useState("");
  const [family, setFamily] = useState<RoleFamily>("software_engineering");
  const [level, setLevel] = useState<RoleLevel>("sde2");
  const [duration, setDuration] = useState(25);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([call(api.GET("/v1/library/templates")), call(api.GET("/v1/library/meta"))]).then(
      ([t, m]) => {
        setTemplates(t);
        setMeta(m);
      },
      (e) => setError(errorMessage(e)),
    );
  }, []);

  function pickTemplate(t: LibraryTemplate) {
    setStart({ kind: "template", id: t.id });
    if (!title) setTitle(t.title);
    setDuration(t.duration_min);
  }

  const levels = meta?.families.find((f) => f.family === family)?.levels ?? [];

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!start) return;
    setBusy(true);
    setError(null);
    try {
      const created = await call(
        api.POST("/v1/interviews", {
          body: {
            title,
            department: department || null,
            location: location || null,
            job_description: jd || null,
            duration_min: duration,
            ...(start.kind === "template" ? { template_id: start.id } : { family, level }),
          },
        }),
      );
      router.replace(`/app/interviews/${created.id}`);
    } catch (e) {
      setError(errorMessage(e));
      setBusy(false);
    }
  }

  if (!can("interviews.write")) {
    return <p className="text-sm text-muted-foreground">Your role can view interviews but not create them.</p>;
  }

  return (
    <form onSubmit={submit} className="flex max-w-3xl flex-col gap-6">
      <h1 className="text-2xl font-semibold tracking-tight">New interview</h1>

      <section className="flex flex-col gap-3">
        <h2 className="font-medium">1. Start from</h2>
        <div className="grid gap-3 sm:grid-cols-2">
          {templates.map((t) => (
            <button
              type="button"
              key={t.id}
              onClick={() => pickTemplate(t)}
              className="text-left"
              aria-pressed={start?.kind === "template" && start.id === t.id}
            >
              <Card className={cn("h-full transition-colors hover:border-primary/60", start?.kind === "template" && start.id === t.id && "border-primary ring-2 ring-primary/30")}>
                <CardHeader>
                  <CardTitle className="text-base">{t.title}</CardTitle>
                  <CardDescription>
                    {FAMILY_LABEL[t.family]} · {LEVEL_LABEL[t.level]} · {t.duration_min} min · {t.competencies.length} competencies · {t.questions.length} questions
                  </CardDescription>
                </CardHeader>
                <CardContent className="text-sm text-muted-foreground">{t.description}</CardContent>
              </Card>
            </button>
          ))}
          <button type="button" onClick={() => setStart({ kind: "blank" })} className="text-left" aria-pressed={start?.kind === "blank"}>
            <Card className={cn("h-full transition-colors hover:border-primary/60", start?.kind === "blank" && "border-primary ring-2 ring-primary/30")}>
              <CardHeader>
                <CardTitle className="text-base">Blank interview</CardTitle>
                <CardDescription>Pick competencies and questions yourself, from the library or your own.</CardDescription>
              </CardHeader>
            </Card>
          </button>
        </div>
        <p className="text-xs text-muted-foreground">
          Library content is a starting draft that hasn&apos;t been reviewed by an assessment expert yet; review it before publishing.
        </p>
      </section>

      {start && (
        <section className="flex flex-col gap-3">
          <h2 className="font-medium">2. About the job</h2>
          {start.kind === "blank" && meta && (
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="family">Role family</Label>
                <NativeSelect
                  id="family"
                  value={family}
                  onChange={(e) => {
                    const f = e.target.value as RoleFamily;
                    setFamily(f);
                    setLevel(meta.families.find((x) => x.family === f)?.levels[0] ?? level);
                  }}
                >
                  {meta.families.map((f) => (
                    <option key={f.family} value={f.family}>
                      {FAMILY_LABEL[f.family]}
                    </option>
                  ))}
                </NativeSelect>
              </div>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="level">Level</Label>
                <NativeSelect id="level" value={level} onChange={(e) => setLevel(e.target.value as RoleLevel)}>
                  {levels.map((l) => (
                    <option key={l} value={l}>
                      {LEVEL_LABEL[l]}
                    </option>
                  ))}
                </NativeSelect>
              </div>
            </div>
          )}
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="title">Job title</Label>
            <Input id="title" required minLength={3} maxLength={120} value={title} onChange={(e) => setTitle(e.target.value)} />
          </div>
          <div className="grid gap-3 sm:grid-cols-3">
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="department">Department (optional)</Label>
              <Input id="department" maxLength={120} value={department} onChange={(e) => setDepartment(e.target.value)} />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="location">Location (optional)</Label>
              <Input id="location" maxLength={120} value={location} onChange={(e) => setLocation(e.target.value)} />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="duration">Length (minutes)</Label>
              <Input id="duration" type="number" min={10} max={45} value={duration} onChange={(e) => setDuration(Number(e.target.value))} />
            </div>
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="jd">Job description (optional)</Label>
            <Textarea id="jd" rows={6} maxLength={20000} value={jd} onChange={(e) => setJd(e.target.value)} placeholder="Paste the job description. You'll use it to explain why each competency matters for this job." />
          </div>
          <Button type="submit" disabled={busy} className="self-start">
            {busy ? "Creating…" : "Create draft"}
          </Button>
        </section>
      )}
      {error && <p className="text-sm text-destructive">{error}</p>}
    </form>
  );
}
