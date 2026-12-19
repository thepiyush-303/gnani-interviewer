"use client";

import { useCallback, useEffect, useState } from "react";

import type { AuditEntry } from "@interviewer/ts-client";

import { useMe } from "@/components/app/me-context";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, call, errorMessage } from "@/lib/client";
import { formatDate } from "@/lib/labels";

const ACTION_LABEL: Record<string, string> = {
  "org.created": "Company created",
  "org.renamed": "Company renamed",
  "team.member_added": "Member added",
  "team.role_changed": "Role changed",
  "team.member_removed": "Member removed",
  "team.invited": "Invitation sent",
  "team.invite_revoked": "Invitation withdrawn",
  "team.invite_accepted": "Invitation accepted",
  "interview.created": "Interview created",
  "interview.draft_edited": "Draft edited",
  "interview.published": "Interview published",
  "interview.closed": "Interview closed",
  "ai.draft_requested": "Assistant draft requested",
  "ai.chat_requested": "Assistant change requested",
  "ai.changes_applied": "Assistant suggestions decided",
  "demo.seeded": "Demo data created",
};

const DETAIL_LABEL: Record<string, string> = {
  title: "title",
  email: "email",
  role: "role",
  from: "from",
  to: "to",
  version_no: "version",
  template_id: "template",
  mode: "mode",
  model: "model",
  applied: "accepted",
  stale: "no longer applied",
  rejected: "rejected",
};

function details(entry: AuditEntry): string {
  const m = entry.metadata;
  const parts: string[] = [];
  for (const [key, label] of Object.entries(DETAIL_LABEL)) {
    const value = m[key];
    if (value !== undefined && value !== null && value !== "") parts.push(`${label}: ${String(value)}`);
  }
  const acknowledged = m.acknowledged_warnings;
  if (Array.isArray(acknowledged)) parts.push(`${acknowledged.length} warning(s) acknowledged`);
  return parts.join(" · ");
}

/** Who did what, newest first (decisions.md Q15, D12: Admin and Viewer only). */
export function AuditPage() {
  const { can } = useMe();
  const [entries, setEntries] = useState<AuditEntry[]>([]);
  const [next, setNext] = useState<number | null | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const loadOlder = useCallback(async (before: number) => {
    setBusy(true);
    try {
      const page = await call(api.GET("/v1/audit-logs", { params: { query: { limit: 50, before_id: before } } }));
      setEntries((prev) => [...prev, ...page.entries]);
      setNext(page.next_before_id);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }, []);

  const allowed = can("audit.read");
  useEffect(() => {
    if (!allowed) return;
    call(api.GET("/v1/audit-logs", { params: { query: { limit: 50 } } })).then(
      (page) => {
        setEntries(page.entries);
        setNext(page.next_before_id);
      },
      (e) => setError(errorMessage(e)),
    );
  }, [allowed]);

  if (!allowed) return <p className="text-sm text-muted-foreground">Only Admins and Viewers can see the audit log.</p>;

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-title">Audit log</h1>
      <p className="max-w-3xl text-sm text-muted-foreground">
        Every change in this company, newest first. Entries can&apos;t be edited or deleted. Draft edits are
        recorded at most once per person per interview every 15 minutes.
      </p>
      {error && <p className="text-sm text-destructive">{error}</p>}
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>When</TableHead>
            <TableHead>Who</TableHead>
            <TableHead>What</TableHead>
            <TableHead>Details</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {entries.map((e) => (
            <TableRow key={e.id}>
              <TableCell className="text-sm whitespace-nowrap text-muted-foreground">{formatDate(e.created_at)}</TableCell>
              <TableCell className="text-sm">{e.actor_email ?? e.actor_type}</TableCell>
              <TableCell className="text-sm font-medium">{ACTION_LABEL[e.action] ?? e.action}</TableCell>
              <TableCell className="text-sm text-muted-foreground">{details(e)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {next && (
        <Button variant="outline" className="self-start" disabled={busy} onClick={() => void loadOlder(next)}>
          {busy ? "Loading…" : "Load older"}
        </Button>
      )}
      {next === null && entries.length > 0 && <p className="text-xs text-muted-foreground">That&apos;s everything.</p>}
    </div>
  );
}
