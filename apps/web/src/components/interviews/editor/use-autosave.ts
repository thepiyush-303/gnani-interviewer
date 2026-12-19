"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import type { SaveDraftOut } from "@interviewer/ts-client";

import { ApiError, api, call, errorMessage } from "@/lib/client";

import type { OuterFields } from "./context";

export type SaveStatus = "saved" | "dirty" | "saving" | "error" | "conflict";

type Payload = { plan: Record<string, unknown>; fields: OuterFields };

const DEBOUNCE_MS = 2000;

/**
 * Autosave (decisions.md Q15, D10): save about 2 s after the last change, one save at
 * a time, always with the revision the last save returned. If someone else saved in
 * between, the API answers `stale_revision` and we stop and show a conflict instead of
 * overwriting their work.
 */
export function useAutosave(
  interviewId: string,
  initialRevision: number,
  onSaved: (out: SaveDraftOut) => void,
) {
  const [status, setStatusState] = useState<SaveStatus>("saved");
  const [error, setError] = useState<string | null>(null);
  const statusRef = useRef<SaveStatus>("saved");
  const revision = useRef(initialRevision);
  const pending = useRef<Payload | null>(null);
  const inFlight = useRef<Promise<void> | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const onSavedRef = useRef(onSaved);

  useEffect(() => {
    onSavedRef.current = onSaved;
  }, [onSaved]);

  const setStatus = useCallback((next: SaveStatus) => {
    statusRef.current = next;
    setStatusState(next);
  }, []);

  const run = useCallback(async (): Promise<void> => {
    clearTimeout(timer.current);
    while (inFlight.current) await inFlight.current;
    const payload = pending.current;
    if (!payload || statusRef.current === "conflict") return;
    pending.current = null;
    setStatus("saving");
    const attempt = (async () => {
      try {
        const out = await call(
          api.PUT("/v1/interviews/{interview_id}/draft", {
            params: { path: { interview_id: interviewId } },
            body: {
              revision: revision.current,
              plan: payload.plan,
              department: payload.fields.department || null,
              job_description: payload.fields.job_description || null,
            },
          }),
        );
        revision.current = out.revision;
        setError(null);
        onSavedRef.current(out);
        setStatus(pending.current ? "dirty" : "saved");
      } catch (e) {
        if (e instanceof ApiError && e.code === "stale_revision") {
          setStatus("conflict");
          setError(e.message);
          return;
        }
        pending.current ??= payload;
        setError(errorMessage(e));
        setStatus("error");
      }
    })();
    inFlight.current = attempt;
    await attempt;
    inFlight.current = null;
  }, [interviewId, setStatus]);

  const schedule = useCallback(
    (payload: Payload) => {
      if (statusRef.current === "conflict") return;
      pending.current = payload;
      setStatus("dirty");
      clearTimeout(timer.current);
      timer.current = setTimeout(() => void run(), DEBOUNCE_MS);
    },
    [run, setStatus],
  );

  /** Save now (before publishing). True when everything is saved. */
  const flush = useCallback(async (): Promise<boolean> => {
    await run();
    while (inFlight.current) await inFlight.current;
    return statusRef.current === "saved";
  }, [run]);

  /** The revision the next save or publish must send. */
  const currentRevision = useCallback(() => revision.current, []);

  /**
   * Another request saved the draft (the assistant applying accepted changes): continue
   * from its revision. Call only after `flush()` succeeded, with editing paused meanwhile,
   * so no older edit is waiting to be sent.
   */
  const setRevision = useCallback(
    (next: number) => {
      revision.current = next;
      if (!pending.current && statusRef.current !== "conflict") setStatus("saved");
    },
    [setStatus],
  );

  // Warn before leaving with unsaved edits.
  useEffect(() => {
    function warn(event: BeforeUnloadEvent) {
      if (statusRef.current !== "saved") event.preventDefault();
    }
    window.addEventListener("beforeunload", warn);
    return () => {
      window.removeEventListener("beforeunload", warn);
      clearTimeout(timer.current);
    };
  }, []);

  return { status, error, schedule, flush, retry: run, currentRevision, setRevision };
}
