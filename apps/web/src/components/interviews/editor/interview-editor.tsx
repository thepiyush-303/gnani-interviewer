"use client";

import { Sparkles } from "lucide-react";
import { useParams, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import type { ApplyOut, InterviewDetail, Issue, PlanMeta, SaveDraftOut } from "@interviewer/ts-client";

import { useMe } from "@/components/app/me-context";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { LinkButton } from "@/components/ui/link-button";
import { ApiError, api, call, errorMessage } from "@/lib/client";
import { formatDate } from "@/lib/labels";
import { asDraft, type Draft } from "@/lib/plan-draft";
import { cn } from "@/lib/utils";

import { CandidatesTab } from "../candidates/candidates-tab";
import { StatusBadge } from "../status-badge";
import { AssistantPanel } from "./assistant/assistant-panel";
import { useAssistant } from "./assistant/use-assistant";
import { EditorContext, type EditorState, type Library, type OuterFields, type TabId } from "./context";
import { IssueCounts } from "./field-issues";
import { PlanTabs } from "./plan-tabs";
import { PublishDialog } from "./publish-dialog";
import { useAutosave, type SaveStatus } from "./use-autosave";

type Loaded = { detail: InterviewDetail; meta: PlanMeta; library: Library };
type Tagged = Loaded & { generation: number };

/** /app/interviews/[id]: load everything the editor needs, then show it. */
export function InterviewEditorPage() {
  const { id } = useParams<{ id: string }>();
  const [loaded, setLoaded] = useState<Tagged | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [generation, setGeneration] = useState(0);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      call(api.GET("/v1/interviews/{interview_id}", { params: { path: { interview_id: id } } })),
      call(api.GET("/v1/library/meta")),
      call(api.GET("/v1/library/competencies")),
      call(api.GET("/v1/library/questions")),
      call(api.GET("/v1/library/screening")),
    ]).then(
      ([detail, meta, competencies, questions, screening]) => {
        if (!cancelled) setLoaded({ detail, meta, library: { competencies, questions, screening }, generation });
      },
      (e) => !cancelled && setError(e instanceof ApiError && e.status === 404 ? "This interview doesn't exist, or you can't see it." : errorMessage(e)),
    );
    return () => {
      cancelled = true;
    };
  }, [id, generation]);

  if (error) {
    return (
      <div className="flex flex-col items-start gap-3">
        <p className="text-destructive">{error}</p>
        <LinkButton href="/app" variant="outline">Back to interviews</LinkButton>
      </div>
    );
  }
  if (!loaded || loaded.generation !== generation || loaded.detail.id !== id) {
    return <p className="text-muted-foreground">Loading interview…</p>;
  }
  return (
    <Editor
      key={`${id}-${generation}`}
      detail={loaded.detail}
      meta={loaded.meta}
      library={loaded.library}
      onReload={() => setGeneration((g) => g + 1)}
    />
  );
}

const SAVE_LABEL: Record<SaveStatus, string> = {
  saved: "All changes saved",
  dirty: "Unsaved changes…",
  saving: "Saving…",
  error: "Couldn't save",
  conflict: "Not saved: someone else changed this interview",
};

function Editor({ detail: initial, meta, library, onReload }: Loaded & { onReload: () => void }) {
  const { can } = useMe();
  const [detail, setDetail] = useState(initial);
  const [draft, setDraft] = useState<Draft>(() => asDraft(initial.draft_plan));
  const [fields, setFields] = useState<OuterFields>({
    department: initial.department ?? "",
    job_description: initial.job_description ?? "",
  });
  const [issues, setIssues] = useState<Issue[]>(initial.report.issues);
  const searchParams = useSearchParams();
  // ?tab=candidates comes from the email a recruiter gets about a candidate's request (D43).
  const [tab, setTab] = useState<TabId>(
    searchParams.get("tab") === "candidates"
      ? "candidates"
      : initial.status === "draft" && initial.draft_revision === 0
        ? "role"
        : "review",
  );
  const [publishOpen, setPublishOpen] = useState(false);
  const [publishKey, setPublishKey] = useState(0);
  const [publishing, setPublishing] = useState(false);
  const [publishError, setPublishError] = useState<string | null>(null);
  const [closeOpen, setCloseOpen] = useState(false);
  // Opened from "New interview → From a job description" with ?assistant=1 (D25).
  const [assistantOpen, setAssistantOpen] = useState(() => searchParams.get("assistant") === "1");
  const draftRef = useRef(draft);
  const fieldsRef = useRef(fields);
  // Editing pauses while the assistant's accepted changes are being applied.
  const pausedRef = useRef(false);
  const readOnly = !detail.can_edit;

  const onSaved = useCallback((out: SaveDraftOut) => {
    setIssues(out.report.issues);
    setDetail((d) => ({ ...d, draft_revision: out.revision, has_unpublished_changes: out.has_unpublished_changes, updated_at: out.updated_at }));
  }, []);
  const autosave = useAutosave(detail.id, initial.draft_revision, onSaved);

  const edit = useCallback(
    (change: (d: Draft) => void) => {
      if (readOnly || pausedRef.current) return;
      const next = structuredClone(draftRef.current);
      change(next);
      draftRef.current = next;
      setDraft(next);
      autosave.schedule({ plan: next, fields: fieldsRef.current });
    },
    [readOnly, autosave],
  );

  const setField = useCallback(
    (name: keyof OuterFields, value: string) => {
      if (readOnly || pausedRef.current) return;
      const next = { ...fieldsRef.current, [name]: value };
      fieldsRef.current = next;
      setFields(next);
      autosave.schedule({ plan: draftRef.current, fields: next });
    },
    [readOnly, autosave],
  );

  // The API saved the draft with the accepted changes: show it and continue from its revision.
  const onApplied = useCallback(
    (out: ApplyOut) => {
      const next = asDraft(out.draft_plan);
      draftRef.current = next;
      setDraft(next);
      setIssues(out.report.issues);
      autosave.setRevision(out.revision);
      setDetail((d) => ({
        ...d,
        draft_revision: out.revision,
        has_unpublished_changes: out.has_unpublished_changes,
        updated_at: out.updated_at,
      }));
    },
    [autosave],
  );
  const pauseEditing = useCallback((paused: boolean) => {
    pausedRef.current = paused;
  }, []);
  const assistant = useAssistant({
    interviewId: detail.id,
    canWrite: !readOnly && detail.status !== "closed",
    flush: autosave.flush,
    currentRevision: autosave.currentRevision,
    pauseEditing,
    onApplied,
  });
  const pendingSuggestions = assistant.runs.reduce(
    (n, run) => n + run.changes.filter((c) => (c.decision ?? "pending") === "pending").length,
    0,
  );

  const state: EditorState = useMemo(
    () => ({ draft, edit, fields, setField, readOnly, issues, meta, library, goTo: setTab }),
    [draft, edit, fields, setField, readOnly, issues, meta, library],
  );

  const latest = detail.versions.at(-1)?.version_no ?? 0;
  const canPublish = !readOnly && detail.status !== "closed" && (detail.status === "draft" || detail.has_unpublished_changes);

  async function openPublish() {
    setPublishError(null);
    if (!(await autosave.flush())) {
      toast.error("Your latest changes aren't saved yet, so they can't be published.");
      return;
    }
    setPublishKey((k) => k + 1);
    setPublishOpen(true);
  }

  async function publish(acknowledged: string[]) {
    setPublishing(true);
    setPublishError(null);
    try {
      const next = await call(
        api.POST("/v1/interviews/{interview_id}/publish", {
          params: { path: { interview_id: detail.id } },
          body: { revision: autosave.currentRevision(), acknowledged_warnings: acknowledged },
        }),
      );
      setDetail(next);
      setIssues(next.report.issues);
      setPublishOpen(false);
      toast.success(`Version ${next.current_version_no} published.`);
    } catch (e) {
      if (e instanceof ApiError && e.detail.report) setIssues(e.detail.report.issues);
      setPublishError(errorMessage(e));
    } finally {
      setPublishing(false);
    }
  }

  async function closeInterview() {
    try {
      const next = await call(api.POST("/v1/interviews/{interview_id}/close", { params: { path: { interview_id: detail.id } } }));
      setDetail(next);
      setCloseOpen(false);
      toast.success("Interview closed.");
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }

  return (
    <EditorContext value={state}>
      <div className={cn("grid items-start gap-6", assistantOpen && "lg:grid-cols-[minmax(0,1fr)_400px]")}>
  <div className="flex min-w-0 flex-col gap-4">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-title">{draft.role.title || detail.title}</h1>
            <StatusBadge status={detail.status} />
            {detail.current_version_no && <span className="text-sm text-muted-foreground">live: v{detail.current_version_no}</span>}
            {detail.status === "published" && detail.has_unpublished_changes && (
              <span className="text-sm text-warning">unpublished edits</span>
            )}
            <div className="ml-auto flex items-center gap-3">
              {!readOnly && (
                <span className={autosave.status === "error" || autosave.status === "conflict" ? "text-sm text-destructive" : "text-sm text-muted-foreground"} aria-live="polite">
                  {SAVE_LABEL[autosave.status]}
                </span>
              )}
              <IssueCounts issues={issues} />
              <Button variant="outline" onClick={() => setAssistantOpen((o) => !o)} aria-pressed={assistantOpen}>
                <Sparkles className="text-signal" /> Assistant
                {pendingSuggestions > 0 && (
                  <span className="rounded-full bg-signal px-1.5 text-xs text-white">{pendingSuggestions}</span>
                )}
              </Button>
              {detail.status === "published" && can("interviews.write") && (
                <Button variant="outline" onClick={() => setCloseOpen(true)}>
                  Close interview
                </Button>
              )}
              {!readOnly && detail.status !== "closed" && (
                <Button onClick={openPublish} disabled={!canPublish || autosave.status === "conflict"}>
                  {detail.status === "draft" ? "Publish" : detail.has_unpublished_changes ? `Publish changes as v${latest + 1}` : "Published"}
                </Button>
              )}
            </div>
          </div>

          {autosave.status === "conflict" && (
            <Alert variant="destructive">
              <AlertTitle>Someone else saved this interview while you were editing</AlertTitle>
              <AlertDescription>
                To avoid overwriting their work, your latest changes were not saved. Reload to see their
                version (your unsaved changes will be lost).
                <div className="mt-2">
                  <Button size="sm" variant="outline" onClick={onReload}>
                    Reload
                  </Button>
                </div>
              </AlertDescription>
            </Alert>
          )}
          {autosave.status === "error" && (
            <Alert variant="destructive">
              <AlertTitle>Couldn&apos;t save</AlertTitle>
              <AlertDescription>
                {autosave.error}
                <div className="mt-2">
                  <Button size="sm" variant="outline" onClick={() => void autosave.retry()}>
                    Try again
                  </Button>
                </div>
              </AlertDescription>
            </Alert>
          )}
          {detail.status === "closed" && (
            <Alert>
              <AlertTitle>Closed{detail.closed_at ? ` on ${formatDate(detail.closed_at)}` : ""}</AlertTitle>
              <AlertDescription>Closing is final: this interview can no longer be edited or published.</AlertDescription>
            </Alert>
          )}
          {readOnly && detail.status !== "closed" && (
            <p className="text-sm text-muted-foreground">You can view this interview; your role can&apos;t edit it.</p>
          )}
          {detail.status === "published" && !readOnly && (
            <p className="text-sm text-muted-foreground">
              Candidates use the live version (v{detail.current_version_no}). Your edits here are a new draft until you publish them.
            </p>
          )}

          <PlanTabs
            tab={tab}
            onTab={setTab}
            interviewId={detail.id}
            versions={detail.versions}
            candidates={can("candidates.read") ? <CandidatesTab interviewId={detail.id} status={detail.status} /> : undefined}
          />
        </div>
        {assistantOpen && (
          <AssistantPanel
            assistant={assistant}
            jobDescription={fields.job_description}
            hasPlan={draft.competencies.length > 0 || draft.questions.length > 0}
            readOnly={readOnly || detail.status === "closed"}
            onClose={() => setAssistantOpen(false)}
            onEditJd={() => setTab("role")}
          />
        )}
      </div>

      <PublishDialog
        key={publishKey}
        open={publishOpen}
        onOpenChange={setPublishOpen}
        issues={issues}
        nextVersion={latest + 1}
        busy={publishing}
        error={publishError}
        onPublish={publish}
      />
      <Dialog open={closeOpen} onOpenChange={setCloseOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Close this interview?</DialogTitle>
            <DialogDescription>
              Closing is final. The interview can&apos;t be edited or published again. Its versions stay
              available to view.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCloseOpen(false)}>
              Cancel
            </Button>
            <Button variant="destructive" onClick={closeInterview}>
              Close interview
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </EditorContext>
  );
}
