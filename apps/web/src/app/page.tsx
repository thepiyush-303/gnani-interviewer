import Link from "next/link";

import { LinkButton } from "@/components/ui/link-button";

export default function Home() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-1 flex-col gap-6 px-6 py-24">
      <h1 className="text-3xl font-semibold tracking-tight">Interviewer</h1>
      <p className="text-lg leading-8 text-muted-foreground">
        AI voice interviews for hiring teams. Set up a role, build a fair, structured interview
        plan, and publish it. Candidate voice interviews arrive in later phases.
      </p>
      <div className="flex gap-3">
        <LinkButton href="/app" size="lg">
          Open the app
        </LinkButton>
        <LinkButton href="/login" size="lg" variant="outline">
          Sign in
        </LinkButton>
      </div>
      <Link href="/dev/status" className="text-sm text-muted-foreground underline underline-offset-4">
        Developer status page
      </Link>
    </main>
  );
}
