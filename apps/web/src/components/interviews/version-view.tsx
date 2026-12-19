"use client";

import { useParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

import type { PlanMeta, VersionDetail } from "@interviewer/ts-client";

import { LinkButton } from "@/components/ui/link-button";
import { api, call, errorMessage } from "@/lib/client";
import { formatDate } from "@/lib/labels";
import { asDraft } from "@/lib/plan-draft";

import { EditorContext, type EditorState, type Library, type TabId } from "./editor/context";
import { PlanTabs } from "./editor/plan-tabs";

const NO_LIBRARY: Library = { competencies: [], questions: [], screening: [] };

/** A published version, frozen and read-only (decisions.md Q15, D9). */
export function VersionView() {
  const { id, n } = useParams<{ id: string; n: string }>();
  const [version, setVersion] = useState<VersionDetail | null>(null);
  const [meta, setMeta] = useState<PlanMeta | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<TabId>("competencies");

  useEffect(() => {
    Promise.all([
      call(api.GET("/v1/interviews/{interview_id}/versions/{version_no}", { params: { path: { interview_id: id, version_no: Number(n) } } })),
      call(api.GET("/v1/library/meta")),
    ]).then(
      ([v, m]) => {
        setVersion(v);
        setMeta(m);
      },
      (e) => setError(errorMessage(e)),
    );
  }, [id, n]);

  const state: EditorState | null = useMemo(() => {
    if (!version || !meta) return null;
    return {
      draft: asDraft(version.plan as unknown as Record<string, unknown>),
      edit: () => undefined,
      fields: { department: "", job_description: version.job_description ?? "" },
      setField: () => undefined,
      readOnly: true,
      issues: [],
      meta,
      library: NO_LIBRARY,
      goTo: setTab,
    };
  }, [version, meta]);

  if (error) return <p className="text-destructive">{error}</p>;
  if (!version || !state) return <p className="text-muted-foreground">Loading version…</p>;

  return (
    <EditorContext value={state}>
      <div className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight">
            {version.plan.role.title} · v{version.version_no}
          </h1>
          <LinkButton href={`/app/interviews/${id}`} variant="outline" size="sm" className="ml-auto">
            Back to interview
          </LinkButton>
        </div>
        <p className="text-sm text-muted-foreground">
          Published {formatDate(version.published_at)}
          {version.published_by ? ` by ${version.published_by}` : ""}. Frozen: this is exactly what
          candidates on this version are interviewed and evaluated with. Fingerprint{" "}
          <code className="text-xs">{version.plan_sha256.slice(0, 12)}</code>
        </p>
        {version.acknowledged_warnings.length > 0 && (
          <div className="text-sm">
            <p className="font-medium">Warnings acknowledged when publishing</p>
            <ul className="list-disc pl-5 text-muted-foreground">
              {version.acknowledged_warnings.map((w) => (
                <li key={w}>
                  <code className="text-xs">{w}</code>
                </li>
              ))}
            </ul>
          </div>
        )}
        <PlanTabs tab={tab} onTab={setTab} />
      </div>
    </EditorContext>
  );
}
