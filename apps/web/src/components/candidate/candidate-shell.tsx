import type { ReactNode } from "react";

import { ThemeToggle } from "@/components/theme/theme";

/** The candidate's pages (decisions.md Q18): calm, one column, the company's name on top. */
export function CandidateShell({ company, children }: { company?: string | null; children: ReactNode }) {
  return (
    <div className="flex min-h-full flex-col">
      <header className="mx-auto flex w-full max-w-3xl items-center gap-3 px-4 py-5 sm:px-6">
        <span className="text-[15px] font-semibold tracking-[-0.3px]">{company ?? "Interview"}</span>
        <span className="text-sm text-muted-foreground">· AI interview</span>
        <ThemeToggle className="ml-auto" />
      </header>
      <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-6 px-4 pb-16 sm:px-6">{children}</main>
    </div>
  );
}

/**
 * The notice text (Q7). Our own notice uses only "## headings" and paragraphs, so a
 * tiny renderer is enough; no HTML from the text is ever inserted into the page.
 */
export function NoticeText({ markdown }: { markdown: string }) {
  const blocks = markdown.split(/\n\s*\n/).map((b) => b.trim()).filter(Boolean);
  return (
    <div className="flex flex-col gap-3 text-[15px] leading-relaxed">
      {blocks.map((block, i) =>
        block.startsWith("## ") ? (
          <h3 key={i} className="mt-2 font-semibold tracking-[-0.2px]">
            {block.slice(3)}
          </h3>
        ) : (
          <p key={i} className="text-subtle">
            {block.replace(/\n/g, " ")}
          </p>
        ),
      )}
    </div>
  );
}
