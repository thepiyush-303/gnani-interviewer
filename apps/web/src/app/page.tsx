import Link from "next/link";

import { ThemeToggle } from "@/components/theme/theme";
import { LinkButton } from "@/components/ui/link-button";

export default function Home() {
  return (
    <main className="mx-auto flex w-full max-w-[1200px] flex-1 flex-col px-4 py-4 sm:px-6 sm:py-6">
      {/* Aurora hero card (DESIGN.md): the gradient is the elevation, so no shadow. */}
      <section className="relative flex flex-1 flex-col items-center justify-center rounded-[24px] bg-aurora px-8 py-24 text-center text-aurora-foreground ring-1 ring-aurora-foreground/10 ring-inset sm:py-32">
        <ThemeToggle className="absolute top-4 right-4" />
        <div className="flex max-w-[680px] flex-col items-center gap-6">
          <h1 className="text-display">Interviewer</h1>
          <p className="text-body-lg text-aurora-foreground/80">
            AI voice interviews for hiring teams. Set up a role, build a fair, structured
            interview plan, and publish it. Candidate voice interviews arrive in later phases.
          </p>
          <div className="flex flex-wrap justify-center gap-3">
            <LinkButton href="/app" size="lg">
              Open the app
            </LinkButton>
            <LinkButton href="/login" size="lg" variant="outline">
              Sign in
            </LinkButton>
          </div>
          <Link href="/architecture" className="text-[13px] text-aurora-foreground/70 hover:text-aurora-foreground">
            How it&apos;s built ›
          </Link>
          <Link href="/dev/status" className="text-[13px] text-aurora-foreground/70 hover:text-aurora-foreground">
            Developer status page ›
          </Link>
        </div>
      </section>
    </main>
  );
}
