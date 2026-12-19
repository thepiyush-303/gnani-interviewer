"use client";

import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import type { ApplyOut, AssistantRun, AssistantStatus } from "@interviewer/ts-client";

import { ApiError, api, call, errorMessage } from "@/lib/client";

/** How often a running draft or chat edit is checked (decisions.md Q16, TN: polling). */
const POLL_MS = 1500;

export type AssistantApi = {
  status: AssistantStatus | null;
  /** Newest first. */
  runs: AssistantRun[];
  loading: boolean;
  /** Starting a run or applying decisions. */
  busy: boolean;
  running: AssistantRun | undefined;
  startDraft: () => Promise<void>;
  sendChat: (message: string) => Promise<boolean>;
  decide: (run: AssistantRun, accept: string[], reject: string[]) => Promise<void>;
};

/**
 * The editor's assistant: loads the run history, polls runs that are still going, and
 * applies the recruiter's decisions through the API (which saves the draft, D26).
 *
 * Before anything is sent, pending autosaves are flushed, so the assistant works on
 * what the recruiter sees. While decisions are applied, editing pauses, so no older
 * edit is saved over the applied changes.
 */
export function useAssistant({
  interviewId,
  canWrite,
  flush,
  currentRevision,
  pauseEditing,
  onApplied,
}: {
  interviewId: string;
  canWrite: boolean;
  flush: () => Promise<boolean>;
  currentRevision: () => number;
  pauseEditing: (paused: boolean) => void;
  onApplied: (out: ApplyOut) => void;
}): AssistantApi {
  const [status, setStatus] = useState<AssistantStatus | null>(null);
  const [runs, setRuns] = useState<AssistantRun[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);

  const refreshStatus = useCallback(() => {
    call(api.GET("/v1/assistant/status")).then(setStatus, () => undefined);
  }, []);

  const loadRuns = useCallback(async () => {
    try {
      setRuns(
        await call(
          api.GET("/v1/interviews/{interview_id}/assistant/runs", { params: { path: { interview_id: interviewId } } }),
        ),
      );
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setLoading(false);
    }
  }, [interviewId]);

  useEffect(() => {
    let cancelled = false;
    call(api.GET("/v1/assistant/status")).then(
      (s) => !cancelled && setStatus(s),
      () => undefined,
    );
    call(api.GET("/v1/interviews/{interview_id}/assistant/runs", { params: { path: { interview_id: interviewId } } })).then(
      (list) => {
        if (cancelled) return;
        setRuns(list);
        setLoading(false);
      },
      (e) => {
        if (cancelled) return;
        toast.error(errorMessage(e));
        setLoading(false);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [interviewId]);

  const upsert = useCallback((run: AssistantRun) => {
    setRuns((prev) => (prev.some((r) => r.id === run.id) ? prev.map((r) => (r.id === run.id ? run : r)) : [run, ...prev]));
  }, []);

  // Poll runs that are still going.
  const running = runs.find((r) => r.status === "running");
  const runningId = running?.id;
  useEffect(() => {
    if (!runningId) return;
    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const run = await call(
          api.GET("/v1/interviews/{interview_id}/assistant/runs/{run_id}", {
            params: { path: { interview_id: interviewId, run_id: runningId } },
          }),
        );
        if (cancelled) return;
        upsert(run);
        if (run.status !== "running") refreshStatus();
      } catch {
        // A dropped request is retried on the next tick.
      }
      if (!cancelled) setTick((t) => t + 1);
    }, POLL_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [runningId, tick, interviewId, upsert, refreshStatus]);

  const start = useCallback(
    async (send: () => Promise<AssistantRun>): Promise<boolean> => {
      if (!canWrite) return false;
      setBusy(true);
      try {
        if (!(await flush())) {
          toast.error("Your latest edits aren't saved yet. Fix that first, then ask the assistant.");
          return false;
        }
        upsert(await send());
        refreshStatus();
        return true;
      } catch (e) {
        toast.error(errorMessage(e));
        if (e instanceof ApiError && e.code === "run_active") void loadRuns();
        return false;
      } finally {
        setBusy(false);
      }
    },
    [canWrite, flush, upsert, refreshStatus, loadRuns],
  );

  const startDraft = useCallback(async () => {
    await start(() =>
      call(api.POST("/v1/interviews/{interview_id}/assistant/draft", { params: { path: { interview_id: interviewId } } })),
    );
  }, [start, interviewId]);

  const sendChat = useCallback(
    (message: string) =>
      start(() =>
        call(
          api.POST("/v1/interviews/{interview_id}/assistant/chat", {
            params: { path: { interview_id: interviewId } },
            body: { message },
          }),
        ),
      ),
    [start, interviewId],
  );

  const decide = useCallback(
    async (run: AssistantRun, accept: string[], reject: string[]) => {
      if (!canWrite || (accept.length === 0 && reject.length === 0)) return;
      setBusy(true);
      pauseEditing(true);
      try {
        if (accept.length > 0 && !(await flush())) {
          toast.error("Your latest edits aren't saved yet, so suggestions can't be applied.");
          return;
        }
        const out = await call(
          api.POST("/v1/interviews/{interview_id}/assistant/runs/{run_id}/apply", {
            params: { path: { interview_id: interviewId, run_id: run.id } },
            body: { revision: currentRevision(), accept, reject },
          }),
        );
        upsert(out.run);
        onApplied(out);
        if (out.stale > 0) {
          toast.warning(
            out.stale === 1
              ? "One suggestion wasn't applied: that part of the plan changed since it was made."
              : `${out.stale} suggestions weren't applied: those parts of the plan changed since they were made.`,
          );
        }
      } catch (e) {
        toast.error(
          e instanceof ApiError && e.code === "stale_revision"
            ? "Someone else saved this interview meanwhile. Reload to see their changes, then try again."
            : errorMessage(e),
        );
      } finally {
        pauseEditing(false);
        setBusy(false);
      }
    },
    [canWrite, flush, currentRevision, interviewId, pauseEditing, onApplied, upsert],
  );

  return { status, runs, loading, busy, running, startDraft, sendChat, decide };
}
