import { Suspense, type ReactNode } from "react";

import { AppShell } from "@/components/app/app-shell";

export default function AppLayout({ children }: { children: ReactNode }) {
  // The shell reads the current URL (for the active nav item and sign-in redirects),
  // which is only known at request time.
  return (
    <Suspense fallback={<p className="p-8 text-muted-foreground">Loading…</p>}>
      <AppShell>{children}</AppShell>
    </Suspense>
  );
}
