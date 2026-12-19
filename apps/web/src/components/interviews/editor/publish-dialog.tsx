"use client";

import { useState } from "react";

import type { Issue } from "@interviewer/ts-client";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

/** How a warning is acknowledged (matches the API's `code@path`). */
export const warningKey = (issue: Issue) => `${issue.code}@${issue.path}`;

/**
 * Publishing (decisions.md Q15, D8): errors block it; every warning needs its own
 * tick. The ticks are stored with the version and in the audit log.
 */
export function PublishDialog({
  open,
  onOpenChange,
  issues,
  nextVersion,
  busy,
  error,
  onPublish,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  issues: Issue[];
  nextVersion: number;
  busy: boolean;
  error: string | null;
  onPublish: (acknowledged: string[]) => void;
}) {
  const errors = issues.filter((i) => i.severity === "error");
  const warnings = issues.filter((i) => i.severity === "warning");
  // The editor gives this dialog a new key each time it opens, so ticks start empty.
  const [ticked, setTicked] = useState<Set<string>>(new Set());

  const allTicked = warnings.every((w) => ticked.has(warningKey(w)));

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Publish version {nextVersion}</DialogTitle>
          <DialogDescription>
            A published version is frozen: candidates will be interviewed and evaluated with exactly
            this plan. Later edits go into a new draft and become version {nextVersion + 1} when published.
          </DialogDescription>
        </DialogHeader>
        {errors.length > 0 ? (
          <div className="flex flex-col gap-2">
            <p className="text-sm font-medium text-destructive">
              Fix {errors.length} error{errors.length === 1 ? "" : "s"} first:
            </p>
            <ul className="list-disc pl-5 text-sm">
              {errors.map((e, i) => (
                <li key={i}>{e.message}</li>
              ))}
            </ul>
          </div>
        ) : warnings.length > 0 ? (
          <div className="flex flex-col gap-3">
            <p className="text-sm font-medium">Tick each warning to confirm you&apos;ve considered it:</p>
            {warnings.map((w) => {
              const key = warningKey(w);
              return (
                <label key={key} className="flex items-start gap-3 text-sm">
                  <Checkbox
                    className="mt-0.5"
                    checked={ticked.has(key)}
                    onCheckedChange={(checked) =>
                      setTicked((prev) => {
                        const next = new Set(prev);
                        if (checked) next.add(key);
                        else next.delete(key);
                        return next;
                      })
                    }
                  />
                  <span>
                    {w.message}
                    <span className="block text-xs text-muted-foreground">{w.path}</span>
                  </span>
                </label>
              );
            })}
          </div>
        ) : (
          <p className="text-sm">No errors or warnings.</p>
        )}
        {error && <p className="text-sm text-destructive">{error}</p>}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            disabled={busy || errors.length > 0 || !allTicked}
            onClick={() => onPublish(warnings.map(warningKey))}
          >
            {busy ? "Publishing…" : `Publish version ${nextVersion}`}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
