import type { InterviewSummary } from "@interviewer/ts-client";

import { Badge } from "@/components/ui/badge";

const STATUS = {
  draft: { label: "Draft", variant: "secondary" },
  published: { label: "Published", variant: "default" },
  closed: { label: "Closed", variant: "outline" },
} as const;

export function StatusBadge({ status }: { status: InterviewSummary["status"] }) {
  const { label, variant } = STATUS[status];
  return <Badge variant={variant}>{label}</Badge>;
}
