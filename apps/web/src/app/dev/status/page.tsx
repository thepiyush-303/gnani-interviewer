import { Suspense } from "react";
import { connection } from "next/server";

import type { LibraryTemplate } from "@interviewer/ts-client";

import { apiBaseUrl, serverApi } from "@/lib/api";

export const metadata = { title: "Status · Interviewer" };

type Check = { label: string; ok: boolean; detail: string };

async function loadStatus(): Promise<{ checks: Check[]; templates: LibraryTemplate[] }> {
  // Wait for a real request: the API URL and its health are runtime facts.
  await connection();
  const api = serverApi();
  try {
    const [ready, templates] = await Promise.all([
      api.GET("/readyz", { signal: AbortSignal.timeout(5000) }),
      api.GET("/v1/library/templates", { signal: AbortSignal.timeout(5000) }),
    ]);
    const readiness = ready.data ?? ready.error;
    return {
      checks: [
        { label: "API", ok: true, detail: `reachable at ${apiBaseUrl()}` },
        {
          label: "Database",
          ok: readiness?.database === "ok",
          detail: readiness?.database ?? `HTTP ${ready.response.status}`,
        },
        {
          label: "Library",
          ok: templates.data !== undefined,
          detail: templates.data
            ? `${templates.data.length} starter templates`
            : `HTTP ${templates.response.status}`,
        },
      ],
      templates: templates.data ?? [],
    };
  } catch (err) {
    const reason = err instanceof Error ? err.message : String(err);
    return {
      checks: [{ label: "API", ok: false, detail: `unreachable at ${apiBaseUrl()} (${reason})` }],
      templates: [],
    };
  }
}

async function Status() {
  const { checks, templates } = await loadStatus();
  return (
    <>
      <ul className="flex flex-col gap-2" data-testid="checks">
        {checks.map((c) => (
          <li key={c.label} className="flex gap-3">
            <span className={c.ok ? "text-green-700 dark:text-green-400" : "text-red-700 dark:text-red-400"}>
              {c.ok ? "OK" : "FAIL"}
            </span>
            <span className="font-medium">{c.label}</span>
            <span className="text-zinc-600 dark:text-zinc-400">{c.detail}</span>
          </li>
        ))}
      </ul>
      {templates.length > 0 && (
        <section className="flex flex-col gap-3">
          <h2 className="text-xl font-semibold">Starter templates</h2>
          <ul className="flex flex-col gap-3">
            {templates.map((t) => (
              <li key={t.id} className="rounded border border-zinc-200 p-4 dark:border-zinc-800">
                <div className="font-medium">{t.title}</div>
                <div className="text-sm text-zinc-600 dark:text-zinc-400">
                  {t.family} · {t.level} · {t.duration_min} min · {t.competencies.length}{" "}
                  competencies · {t.status}
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

export default function StatusPage() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-1 flex-col gap-6 px-6 py-16">
      <h1 className="text-2xl font-semibold tracking-tight">System status</h1>
      <Suspense fallback={<p>Checking the API…</p>}>
        <Status />
      </Suspense>
    </main>
  );
}
