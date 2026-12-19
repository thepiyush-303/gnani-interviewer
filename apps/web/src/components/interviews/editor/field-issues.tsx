import type { Issue } from "@interviewer/ts-client";

import { cn } from "@/lib/utils";

/** The checker's findings for one field, shown right under it. */
export function FieldIssues({ issues, className }: { issues: Issue[]; className?: string }) {
  if (issues.length === 0) return null;
  return (
    <ul className={cn("flex flex-col gap-0.5 text-xs", className)}>
      {issues.map((issue, i) => (
        <li
          key={`${issue.code}-${i}`}
          className={issue.severity === "error" ? "text-destructive" : "text-amber-700 dark:text-amber-400"}
        >
          {issue.severity === "error" ? "Error: " : "Warning: "}
          {issue.message}
        </li>
      ))}
    </ul>
  );
}

export function IssueCounts({ issues }: { issues: Issue[] }) {
  const errors = issues.filter((i) => i.severity === "error").length;
  const warnings = issues.length - errors;
  return (
    <span className="text-xs">
      <span className={errors ? "font-medium text-destructive" : "text-muted-foreground"}>
        {errors} {errors === 1 ? "error" : "errors"}
      </span>
      {" · "}
      <span className={warnings ? "font-medium text-amber-700 dark:text-amber-400" : "text-muted-foreground"}>
        {warnings} {warnings === 1 ? "warning" : "warnings"}
      </span>
    </span>
  );
}
