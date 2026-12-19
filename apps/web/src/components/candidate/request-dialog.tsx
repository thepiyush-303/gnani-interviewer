"use client";

import { useState, type FormEvent } from "react";

import type { AccommodationOption, CandidateView } from "@interviewer/ts-client";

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
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api, call, errorMessage } from "@/lib/client";
import { ACCOMMODATION_LABEL } from "@/lib/labels";

const OPTIONS = Object.keys(ACCOMMODATION_LABEL) as AccommodationOption[];

/** "Ask for another format" (Q7 opt-out and Tier 2 accommodations, D43). Always reachable. */
export function RequestDialog({
  token,
  company,
  open,
  onOpenChange,
  onSent,
}: {
  token: string;
  company: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSent: (view: CandidateView) => void;
}) {
  const [kind, setKind] = useState<"other_format" | "accommodation">("other_format");
  const [options, setOptions] = useState<AccommodationOption[]>([]);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const view = await call(
        api.POST("/v1/candidate/request", {
          body: { token, kind, options: kind === "accommodation" ? options : [], note: note.trim() || null },
        }),
      );
      setNote("");
      setOptions([]);
      onSent(view);
      onOpenChange(false);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const toggle = (option: AccommodationOption, on: boolean) =>
    setOptions((list) => (on ? [...list, option] : list.filter((o) => o !== option)));

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <form onSubmit={submit} className="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle>Ask for another format</DialogTitle>
            <DialogDescription>
              {company} gets your request and contacts you. Asking never counts against you, and you don&apos;t have to
              say why.
            </DialogDescription>
          </DialogHeader>
          <fieldset className="flex flex-col gap-2">
            <legend className="mb-1 text-sm font-medium">What would you like?</legend>
            <label className="flex items-start gap-2 text-sm">
              <input
                type="radio"
                name="kind"
                className="mt-1 accent-signal"
                checked={kind === "other_format"}
                onChange={() => setKind("other_format")}
              />
              A different format instead of the AI interview, for example a conversation with a person
            </label>
            <label className="flex items-start gap-2 text-sm">
              <input
                type="radio"
                name="kind"
                className="mt-1 accent-signal"
                checked={kind === "accommodation"}
                onChange={() => setKind("accommodation")}
              />
              Changes to the AI interview (an accommodation)
            </label>
          </fieldset>
          {kind === "accommodation" && (
            <div className="flex flex-col gap-2 pl-6">
              {OPTIONS.map((option) => (
                <label key={option} className="flex items-center gap-2 text-sm">
                  <Checkbox checked={options.includes(option)} onCheckedChange={(on) => toggle(option, on === true)} />
                  {ACCOMMODATION_LABEL[option]}
                </label>
              ))}
              <p className="text-xs text-muted-foreground">
                Captions, slower speech and extra thinking time need no request: you can turn them on yourself in the
                device check.
              </p>
            </div>
          )}
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="request-note">Anything else? (optional)</Label>
            <Textarea id="request-note" maxLength={2000} rows={3} value={note} onChange={(e) => setNote(e.target.value)} />
            <p className="text-xs text-muted-foreground">
              Only the people handling your application see this. It is never shown to whoever assesses your answers.
            </p>
          </div>
          {error && <p className="text-sm text-destructive">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy || (kind === "accommodation" && options.length === 0 && !note.trim())}>
              {busy ? "Sending…" : "Send request"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
