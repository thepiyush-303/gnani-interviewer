import Link from "next/link";

export default function Home() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-1 flex-col gap-6 px-6 py-24">
      <h1 className="text-3xl font-semibold tracking-tight">Interviewer</h1>
      <p className="text-lg leading-8 text-zinc-600 dark:text-zinc-400">
        AI voice interviews for hiring teams. This is the Stage 0 shell: the plan
        schema, starter library and data foundations are in place; recruiter and
        candidate screens arrive in Phases 1 and 2.
      </p>
      <Link href="/dev/status" className="font-medium underline underline-offset-4">
        Developer status page
      </Link>
    </main>
  );
}
