import Link from "next/link";
import type { ReactNode } from "react";

import { ThemeToggle } from "@/components/theme/theme";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

/** Sign-in, invite and company set-up pages: a form card on the aurora hero (DESIGN.md). */
export function Centered({
  title,
  description,
  children,
}: {
  title: string;
  description?: ReactNode;
  children: ReactNode;
}) {
  return (
    <main className="mx-auto flex w-full max-w-[1200px] flex-1 flex-col px-4 py-4 sm:px-6 sm:py-6">
      <section className="relative flex flex-1 flex-col items-center justify-center gap-8 rounded-[24px] bg-aurora px-4 py-16 ring-1 ring-aurora-foreground/10 ring-inset">
        <ThemeToggle className="absolute top-4 right-4" />
        <Link href="/" className="text-[15px] font-semibold tracking-[-0.3px] text-aurora-foreground">
          Interviewer
        </Link>
        <Card className="w-full max-w-md">
          <CardHeader>
            <CardTitle className="text-heading">{title}</CardTitle>
            {description && <CardDescription>{description}</CardDescription>}
          </CardHeader>
          <CardContent className="flex flex-col gap-4">{children}</CardContent>
        </Card>
      </section>
    </main>
  );
}
