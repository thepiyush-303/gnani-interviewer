"use client";

import { Check } from "lucide-react";

import type { AiOrigin } from "@interviewer/ts-client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

/**
 * D27: an AI-written item shows where it came from until a recruiter marks it reviewed.
 * Each unreviewed one raises its own publish warning that needs a tick.
 */
export function AiBadge({
  ai,
  readOnly,
  onReviewed,
}: {
  ai: AiOrigin | null | undefined;
  readOnly: boolean;
  onReviewed: () => void;
}) {
  if (!ai) return null;
  const origin = `Written by ${ai.model} (${ai.prompt_version}).`;
  if (ai.reviewed) {
    return (
      <Badge variant="outline" title={origin}>
        <Check /> AI draft, reviewed
      </Badge>
    );
  }
  return (
    <>
      <Badge variant="ai" title={`${origin} Read it, then mark it reviewed.`}>
        AI draft
      </Badge>
      {!readOnly && (
        <Button size="xs" variant="outline" onClick={onReviewed}>
          <Check /> Mark reviewed
        </Button>
      )}
    </>
  );
}
