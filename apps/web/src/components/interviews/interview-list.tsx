"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import type { InterviewSummary } from "@interviewer/ts-client";

import { useMe } from "@/components/app/me-context";
import { LinkButton } from "@/components/ui/link-button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, call, errorMessage } from "@/lib/client";
import { FAMILY_LABEL, LEVEL_LABEL, formatDate } from "@/lib/labels";

import { StatusBadge } from "./status-badge";

export function InterviewList() {
  const { me, can } = useMe();
  const [items, setItems] = useState<InterviewSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    call(api.GET("/v1/interviews")).then(setItems, (e) => setError(errorMessage(e)));
  }, [me.active_org?.id]);

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">Interviews</h1>
        {can("interviews.write") && (
          <LinkButton href="/app/interviews/new" className="ml-auto">
            New interview
          </LinkButton>
        )}
      </div>
      {error && <p className="text-sm text-destructive">{error}</p>}
      {items?.length === 0 && (
        <p className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">
          No interviews yet.
          {can("interviews.write") ? " Start one from a template or from scratch." : ""}
        </p>
      )}
      {items && items.length > 0 && (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Interview</TableHead>
              <TableHead>Role</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Live version</TableHead>
              <TableHead>Last changed</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((item) => (
              <TableRow key={item.id}>
                <TableCell>
                  <Link href={`/app/interviews/${item.id}`} className="font-medium hover:underline">
                    {item.title}
                  </Link>
                  {item.department && <div className="text-xs text-muted-foreground">{item.department}</div>}
                </TableCell>
                <TableCell className="text-sm">
                  {FAMILY_LABEL[item.role_family as keyof typeof FAMILY_LABEL] ?? item.role_family} ·{" "}
                  {LEVEL_LABEL[item.level as keyof typeof LEVEL_LABEL] ?? item.level}
                </TableCell>
                <TableCell>
                  <StatusBadge status={item.status} />
                </TableCell>
                <TableCell className="text-sm">
                  {item.current_version_no ? `v${item.current_version_no}` : "—"}
                  {item.has_unpublished_changes && item.current_version_no && item.status !== "closed" && (
                    <span className="ml-2 text-xs text-amber-700 dark:text-amber-400">unpublished edits</span>
                  )}
                </TableCell>
                <TableCell className="text-sm text-muted-foreground">{formatDate(item.updated_at)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </div>
  );
}
