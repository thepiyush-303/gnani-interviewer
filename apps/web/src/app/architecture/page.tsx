import Link from "next/link";
import type { ReactNode } from "react";

import {
  BoxDiagram,
  type DiagramEdge,
  type DiagramNode,
  SequenceDiagram,
} from "@/components/architecture/diagrams";
import { ThemeToggle } from "@/components/theme/theme";
import { LinkButton } from "@/components/ui/link-button";

export const metadata = {
  title: "Architecture · Interviewer",
  description: "How the AI Interviewer is built: services, interview flow, data and deployment.",
};

/* ---------------------------------------------------------------- diagrams */

const SYSTEM_NODES: DiagramNode[] = [
  { x: 30, y: 40, w: 170, h: 64, title: "Recruiter browser", sub: "app, editor, review", tone: "browser" },
  { x: 30, y: 350, w: 170, h: 72, title: "Candidate browser", sub: "mic · camera · screen", tone: "browser" },
  { x: 280, y: 40, w: 190, h: 64, title: "Website", sub: "Next.js :3000", tone: "service" },
  { x: 560, y: 40, w: 190, h: 64, title: "API", sub: "FastAPI :8000", tone: "service" },
  { x: 840, y: 14, w: 170, h: 46, title: "Claude API", sub: "plan assistant", tone: "outside" },
  { x: 840, y: 70, w: 170, h: 46, title: "Turnstile", sub: "sign-up bot check", tone: "outside" },
  { x: 840, y: 126, w: 170, h: 46, title: "Email", sub: "magic links, invites", tone: "outside" },
  { x: 630, y: 210, w: 120, h: 60, title: "PostgreSQL", sub: "RLS · encrypted", tone: "data" },
  { x: 840, y: 210, w: 170, h: 60, title: "Recording store", sub: "encrypted pieces", tone: "data" },
  { x: 280, y: 354, w: 190, h: 64, title: "LiveKit", sub: "WebRTC media :7880", tone: "service" },
  { x: 560, y: 354, w: 190, h: 64, title: "Voice worker", sub: "LiveKit Agents", tone: "service" },
  { x: 840, y: 354, w: 170, h: 64, title: "Gnani", sub: "speech to text · voice", tone: "outside" },
];

const SYSTEM_EDGES: DiagramEdge[] = [
  { points: [[200, 72], [278, 72]], label: "HTTPS", labelAt: [240, 60] },
  { points: [[150, 350], [330, 106]], label: "HTTPS", labelAt: [238, 250], labelAnchor: "start" },
  { points: [[470, 72], [558, 72]], label: "/api/v1", labelAt: [515, 60] },
  { points: [[750, 58], [838, 40]] },
  { points: [[750, 78], [838, 93]] },
  { points: [[750, 96], [838, 146]] },
  { points: [[690, 104], [690, 208]] },
  { points: [[740, 104], [870, 208]] },
  { points: [[565, 104], [420, 352]], label: "rooms · dispatch · tokens", labelAt: [488, 196], labelAnchor: "end" },
  { points: [[600, 354], [600, 106]], label: "reports · bearer token", labelAt: [592, 318], labelAnchor: "end" },
  { points: [[200, 386], [278, 386]], label: "WebRTC", labelAt: [240, 372], both: true },
  { points: [[470, 386], [558, 386]], label: "WebRTC", labelAt: [515, 372], both: true },
  { points: [[750, 386], [838, 386]], label: "STT / TTS", labelAt: [795, 372], both: true },
];

const EVAL_NODES: DiagramNode[] = [
  { x: 20, y: 30, w: 145, h: 64, title: "Transcript", sub: "candidate lines only", tone: "data" },
  { x: 193, y: 30, w: 145, h: 64, title: "Answer units", sub: "Q → answer → follow-up", tone: "service" },
  { x: 366, y: 30, w: 145, h: 64, title: "Evidence", sub: "verbatim, tagged quotes", tone: "service" },
  { x: 539, y: 30, w: 145, h: 64, title: "Score 1–4", sub: "against plan anchors", tone: "service" },
  { x: 712, y: 30, w: 145, h: 64, title: "Band", sub: "weights · must-pass", tone: "service" },
  { x: 885, y: 30, w: 145, h: 64, title: "Scorecard", sub: "rules-v1, versioned", tone: "data" },
  { x: 366, y: 160, w: 145, h: 64, title: "Integrity flags", sub: "browser + spoken", tone: "browser" },
  { x: 712, y: 160, w: 145, h: 64, title: "Review page", sub: "evidence · video · flags", tone: "service" },
  { x: 885, y: 160, w: 145, h: 64, title: "Human decision", sub: "advance · hold · reject", tone: "browser" },
];

const EVAL_EDGES: DiagramEdge[] = [
  { points: [[165, 62], [191, 62]] },
  { points: [[338, 62], [364, 62]] },
  { points: [[511, 62], [537, 62]] },
  { points: [[684, 62], [710, 62]] },
  { points: [[857, 62], [883, 62]] },
  { points: [[930, 94], [800, 158]] },
  { points: [[511, 192], [710, 192]], dashed: true, label: "separate panel, never scored", labelAt: [610, 178] },
  { points: [[857, 192], [883, 192]] },
];

const DATA_NODES: DiagramNode[] = [
  { x: 20, y: 40, w: 150, h: 64, title: "API", sub: "every request", tone: "service" },
  { x: 210, y: 40, w: 190, h: 64, title: "interviewer_app role", sub: "NOBYPASSRLS, data only", tone: "data" },
  { x: 440, y: 40, w: 190, h: 64, title: "Row-level security", sub: "org_id = current company", tone: "data" },
  { x: 670, y: 40, w: 200, h: 64, title: "Company data", sub: "+ append-only audit, consent", tone: "data" },
  { x: 210, y: 140, w: 190, h: 56, title: "Owner role", sub: "schema + migrations", tone: "data" },
  { x: 20, y: 236, w: 170, h: 56, title: "KEK", sub: "env var today, KMS later", tone: "outside" },
  { x: 230, y: 236, w: 170, h: 56, title: "Data keys", sub: "AES-GCM, wrapped", tone: "service" },
  { x: 450, y: 236, w: 210, h: 56, title: "Names · emails · transcripts", sub: "encrypted columns", tone: "data" },
  { x: 700, y: 236, w: 170, h: 56, title: "Recording pieces", sub: "encrypted files", tone: "data" },
  { x: 20, y: 326, w: 170, h: 50, title: "Blind index key", sub: "HMAC", tone: "outside" },
  { x: 230, y: 326, w: 170, h: 50, title: "Email lookups", sub: "no plaintext search", tone: "data" },
];

const DATA_EDGES: DiagramEdge[] = [
  { points: [[170, 72], [208, 72]] },
  { points: [[400, 72], [438, 72]] },
  { points: [[630, 72], [668, 72]] },
  { points: [[400, 168], [770, 168], [770, 106]], dashed: true, label: "make migrate", labelAt: [585, 156] },
  { points: [[190, 264], [228, 264]] },
  { points: [[400, 264], [448, 264]] },
  { points: [[315, 292], [315, 312], [785, 312], [785, 294]] },
  { points: [[190, 351], [228, 351]] },
];

const DEPLOY_NODES: DiagramNode[] = [
  { x: 20, y: 110, w: 150, h: 64, title: "Users", sub: "recruiters, candidates", tone: "browser" },
  { x: 230, y: 110, w: 160, h: 64, title: "Caddy", sub: "HTTPS :443", tone: "service" },
  { x: 420, y: 110, w: 160, h: 64, title: "web", sub: "Next.js :3000", tone: "service" },
  { x: 610, y: 110, w: 160, h: 64, title: "api", sub: "FastAPI :8000", tone: "service" },
  { x: 830, y: 50, w: 180, h: 64, title: "postgres", sub: "volume", tone: "data" },
  { x: 830, y: 170, w: 180, h: 64, title: "recordings", sub: "volume", tone: "data" },
  { x: 610, y: 210, w: 160, h: 64, title: "agent", sub: "voice worker", tone: "service" },
  { x: 610, y: 330, w: 160, h: 64, title: "LiveKit Cloud", sub: "WebRTC", tone: "outside" },
  { x: 830, y: 330, w: 180, h: 64, title: "Gnani", sub: "speech", tone: "outside" },
];

const DEPLOY_EDGES: DiagramEdge[] = [
  { points: [[170, 142], [228, 142]] },
  { points: [[390, 142], [418, 142]] },
  { points: [[580, 142], [608, 142]] },
  { points: [[770, 130], [828, 86]] },
  { points: [[770, 156], [828, 200]] },
  { points: [[690, 210], [690, 176]] },
  { points: [[690, 274], [690, 328]], both: true },
  { points: [[770, 262], [860, 328]], both: true },
  { points: [[95, 174], [95, 362], [608, 362]], both: true, label: "WebRTC media", labelAt: [350, 350] },
];

/* ---------------------------------------------------------------- content */

const PARTS = [
  {
    name: "Website",
    path: "apps/web",
    tech: "Next.js 16 · React 19 · Tailwind",
    job: "Recruiter app, candidate pages and the interview room. Forwards /api/v1 to the API, so browsers never reach the API directly.",
  },
  {
    name: "API",
    path: "services/api",
    tech: "FastAPI · SQLAlchemy · Alembic",
    job: "All business logic: interviews, plans, candidates, consent, recordings, evaluation, review, audit. Runs clean-up in the background.",
  },
  {
    name: "Voice worker",
    path: "services/agent",
    tech: "LiveKit Agents (Python)",
    job: "The AI interviewer in each room: speaks, listens, takes turns, asks follow-ups, records audio. Reports to the API and never touches the database.",
  },
  {
    name: "LiveKit",
    path: "server or LiveKit Cloud",
    tech: "WebRTC SFU",
    job: "Carries live audio, camera and screen between the candidate's browser and the worker.",
  },
  {
    name: "PostgreSQL 16",
    path: "services/api/alembic",
    tech: "Row-level security",
    job: "Every table, isolated by company. Personal fields and transcripts are encrypted.",
  },
  {
    name: "Shared code",
    path: "packages/*",
    tech: "py-common · ts-client",
    job: "Plan schema and checker, library, consent, crypto, evaluation rules, integrity signals; TypeScript types generated from OpenAPI.",
  },
];

const RULES = [
  [
    "The browser only talks to the website.",
    "The /api bridge forwards only the headers the API needs. The session cookie stays first-party and the API checks every change's Origin.",
  ],
  [
    "The worker is stateless.",
    "It gets the script from /internal/v1/voice/.../begin and reports lines, turns, events and audio with a shared bearer token.",
  ],
  [
    "The plan is the contract.",
    "Pydantic models are the source of truth; JSON Schema, OpenAPI and TypeScript are generated, and CI fails on drift.",
  ],
  [
    "People decide.",
    "Integrity signals and scorecards are evidence for a reviewer. Nothing rejects a candidate automatically.",
  ],
];

const ACTORS = [
  { name: "Candidate", tone: "browser" as const },
  { name: "Website", tone: "service" as const },
  { name: "API", tone: "service" as const },
  { name: "LiveKit", tone: "service" as const },
  { name: "Voice worker", tone: "service" as const },
  { name: "Gnani", tone: "outside" as const },
];

const SECTIONS = [
  ["overview", "Overview"],
  ["flow", "Interview flow"],
  ["integrity", "Integrity"],
  ["evaluation", "Evaluation"],
  ["data", "Data & security"],
  ["deploy", "Deployment"],
] as const;

/* ---------------------------------------------------------------- layout */

function Section({ id, title, lead, children }: { id: string; title: string; lead: string; children: ReactNode }) {
  return (
    <section id={id} className="scroll-mt-6 flex flex-col gap-5">
      <div className="flex flex-col gap-2">
        <h2 className="text-heading">{title}</h2>
        <p className="max-w-[760px] text-muted-foreground">{lead}</p>
      </div>
      {children}
    </section>
  );
}

function Panel({ children, caption }: { children: ReactNode; caption?: string }) {
  return (
    <figure className="flex flex-col gap-3 rounded-[24px] bg-card p-4 shadow-card ring-1 ring-border sm:p-6">
      {children}
      {caption && <figcaption className="text-caption text-muted-foreground">{caption}</figcaption>}
    </figure>
  );
}

function Code({ children }: { children: string }) {
  return (
    <pre className="overflow-x-auto rounded-xl bg-muted p-4 font-mono text-[12.5px] leading-relaxed text-subtle">
      <code>{children}</code>
    </pre>
  );
}

function Bullets({ items }: { items: ReactNode[] }) {
  return (
    <ul className="flex list-disc flex-col gap-2 pl-5 text-subtle marker:text-faint">
      {items.map((item, i) => (
        <li key={i}>{item}</li>
      ))}
    </ul>
  );
}

const DEPLOY_STEPS = `# 1. LiveKit Cloud: create a project, copy its wss:// URL, API key and secret.
# 2. A VM (4 vCPU / 8 GB) with Docker, a domain pointing at it, ports 80 + 443 open.
# 3. Secrets: generate locally, copy into the server's .env
make env            # KEK_B64, BLIND_INDEX_KEY_B64, AGENT_API_TOKEN, DB password
#    then set ENVIRONMENT=prod, WEB_BASE_URL, CORS_ORIGINS, LIVEKIT_*, GNANI_API_KEY,
#    TURNSTILE_SECRET_KEY, TRUSTED_PROXY_HOPS=1, API_BASE_URL=http://api:8000

# 4. Add Dockerfiles for web, api and agent and a caddy service to the compose file
#    (not in the repo yet; see architecture.md §7), then build and start:
docker compose -f infra/docker-compose.yml up -d --build

# 5. Database: create the runtime role, then migrate (on every deploy)
docker compose run --rm api python scripts/db_setup.py
docker compose run --rm api alembic -c services/api/alembic.ini upgrade head

# 6. Backups: nightly pg_dump + the recordings volume; keep KEK_B64 somewhere separate.`;

export default function ArchitecturePage() {
  return (
    <main className="mx-auto flex w-full max-w-[1200px] flex-1 flex-col gap-14 px-4 py-4 sm:px-6 sm:py-6">
      <header className="relative flex flex-col items-start gap-5 rounded-[24px] bg-aurora px-8 py-16 text-aurora-foreground ring-1 ring-aurora-foreground/10 ring-inset sm:px-12 sm:py-20">
        <ThemeToggle className="absolute top-4 right-4" />
        <Link href="/" className="text-[13px] text-aurora-foreground/70 hover:text-aurora-foreground">
          ‹ Interviewer
        </Link>
        <h1 className="text-display">Architecture</h1>
        <p className="max-w-[680px] text-body-lg text-aurora-foreground/80">
          A Next.js website, a FastAPI service, a LiveKit voice worker and PostgreSQL. This page
          shows how they fit together, how a voice interview moves through them, how data is
          kept safe, and how to deploy it.
        </p>
        <nav className="flex flex-wrap gap-2">
          {SECTIONS.map(([id, label]) => (
            <a
              key={id}
              href={`#${id}`}
              className="rounded-full bg-aurora-foreground/10 px-3.5 py-1.5 text-[13px] font-medium hover:bg-aurora-foreground/20"
            >
              {label}
            </a>
          ))}
        </nav>
      </header>

      <Section
        id="overview"
        title="The system at a glance"
        lead="Five programs to run, plus outside services. The candidate's browser holds two connections: HTTPS to the website and WebRTC to LiveKit."
      >
        <Panel caption="Arrows point from the caller. Double-headed arrows are live media streams.">
          <BoxDiagram
            id="system"
            title="System overview diagram"
            width={1040}
            height={440}
            nodes={SYSTEM_NODES}
            edges={SYSTEM_EDGES}
            legend
          />
        </Panel>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {PARTS.map((p) => (
            <div key={p.name} className="flex flex-col gap-2 rounded-[20px] bg-card p-5 ring-1 ring-border">
              <div className="flex items-baseline justify-between gap-3">
                <h3 className="font-semibold">{p.name}</h3>
                <span className="text-micro text-faint">{p.path}</span>
              </div>
              <p className="text-caption text-ai">{p.tech}</p>
              <p className="text-sm text-subtle">{p.job}</p>
            </div>
          ))}
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          {RULES.map(([head, body]) => (
            <div key={head} className="rounded-[20px] bg-aurora-wash p-5 ring-1 ring-border">
              <p className="font-semibold">{head}</p>
              <p className="mt-1 text-sm text-subtle">{body}</p>
            </div>
          ))}
        </div>
      </Section>

      <Section
        id="flow"
        title="A voice interview, end to end"
        lead="The API sets up the room and asks LiveKit for an interviewer. The worker fetches its script, then runs the conversation and reports everything back as it goes."
      >
        <Panel caption="Dashed arrows are replies. Media and proctoring uploads run alongside the loop.">
          <SequenceDiagram
            id="flow"
            title="Interview sequence diagram"
            actors={ACTORS}
            items={[
              { from: 0, to: 1, label: "open /i/{token}" },
              { from: 1, to: 2, label: "open · consent · preflight" },
              { from: 0, to: 1, label: "Start interview" },
              { from: 1, to: 2, label: "start · join" },
              { from: 2, to: 3, label: "create room + dispatch" },
              { from: 2, to: 0, label: "LiveKit URL + candidate token", reply: true },
              { from: 0, to: 3, label: "join: mic, camera, screen" },
              { from: 3, to: 4, label: "job for this room" },
              { from: 4, to: 2, label: "POST …/begin" },
              { from: 2, to: 4, label: "script: questions, follow-ups, timing", reply: true },
              {
                loop: "each question",
                items: [
                  { from: 4, to: 5, label: "text to speech" },
                  { from: 4, to: 0, label: "AI voice + captions (via LiveKit)" },
                  { from: 0, to: 4, label: "candidate speech (via LiveKit)" },
                  { from: 4, to: 5, label: "speech to text" },
                  { from: 4, to: 4, label: "turn end? follow-up? time?" },
                  { from: 4, to: 2, label: "utterances · turns · events · audio" },
                ],
              },
              { from: 0, to: 2, label: "proctor events + camera/screen chunks" },
              { from: 4, to: 2, label: "POST …/end" },
              { from: 2, to: 2, label: "evaluate → scorecard" },
            ]}
          />
        </Panel>
        <div className="grid gap-4 md:grid-cols-2">
          <Panel>
            <h3 className="font-semibold">Inside the worker</h3>
            <Bullets
              items={[
                <><code className="text-micro">script.py</code>: AI disclosure, warm-up, the plan&apos;s questions, close.</>,
                <><code className="text-micro">decide.py</code>: the director. Word rules find what an answer lacks and pick the plan&apos;s follow-up.</>,
                <><code className="text-micro">pacing.py</code>: the time budget. Behind schedule, follow-ups stop first, then optional questions.</>,
                <><code className="text-micro">intents.py</code>: &quot;repeat that&quot;, &quot;give me a minute&quot;, and gaming attempts, which get a neutral reply and a flag.</>,
                <><code className="text-micro">speech.py</code>: Gnani Prisma (STT) and Timbre (TTS); stand-in speech in development.</>,
                <><code className="text-micro">recorder.py</code>: two-channel audio, sent in 30-second encrypted pieces.</>,
              ]}
            />
          </Panel>
          <Panel>
            <h3 className="font-semibold">Natural conversation</h3>
            <Bullets
              items={[
                "LiveKit's local end-of-turn model decides when an answer is finished (about 0.9 s after it).",
                "Talking over the AI stops it; backchannels like “mm-hmm” or “haan” don't.",
                "Silence: “take your time” at 15 s, an offer to repeat at 30 s, moving on at 60 s.",
                "At most VOICE_MAX_LIVE interviews at once; each uses two Gnani connections.",
              ]}
            />
          </Panel>
        </div>
      </Section>

      <Section
        id="integrity"
        title="Proctoring and integrity"
        lead="Runs in the candidate's browser. No video leaves the browser for analysis; signals are notes for a person, never a score change."
      >
        <div className="grid gap-4 md:grid-cols-3">
          <Panel>
            <h3 className="font-semibold">The room</h3>
            <Bullets
              items={[
                "Full screen, entire-screen share (a single window or tab is refused), camera self-view.",
                "Desktop Chrome or Edge only.",
              ]}
            />
          </Panel>
          <Panel>
            <h3 className="font-semibold">What is caught</h3>
            <Bullets
              items={[
                "Tab or window switch, leaving full screen, stopping the share, covering the camera.",
                "MediaPipe face checks, calibrated per person: no face, two faces, looking away, possible reading.",
              ]}
            />
          </Panel>
          <Panel>
            <h3 className="font-semibold">Where it goes</h3>
            <Bullets
              items={[
                <>Events → <code className="text-micro">/v1/candidate/proctor/events</code></>,
                <>Camera and screen chunks → <code className="text-micro">/v1/candidate/media/…</code>, encrypted like audio.</>,
                "Each flag shows its time, severity and the usual innocent causes.",
              ]}
            />
          </Panel>
        </div>
      </Section>

      <Section
        id="evaluation"
        title="Evaluation"
        lead="Transparent rules (rules-v1) behind an Evaluator interface that a language model can take over later. Every run is a new version; nothing is overwritten."
      >
        <Panel caption="Only the candidate's own words count. Keyword repetition and length earn nothing; fluency, accent and grammar are never scored; the evaluator never sees the name or email.">
          <BoxDiagram id="eval" title="Evaluation pipeline diagram" width={1040} height={240} nodes={EVAL_NODES} edges={EVAL_EDGES} />
        </Panel>
      </Section>

      <Section
        id="data"
        title="Data and security"
        lead="Tenant isolation in the database itself, envelope encryption for anything personal, and an audit log nobody can edit."
      >
        <Panel caption="Losing KEK_B64 makes every encrypted field and recording unreadable: back it up separately from the database.">
          <BoxDiagram
            id="data"
            title="Data and security diagram"
            width={1040}
            height={390}
            nodes={DATA_NODES}
            edges={DATA_EDGES}
            frames={[{ x: 200, y: 10, w: 690, h: 196, label: "PostgreSQL" }]}
          />
        </Panel>
        <Bullets
          items={[
            "Two roles (ADR 0004): the API connects as interviewer_app, which cannot bypass row-level security; each request sets the current company.",
            "Envelope encryption (ADR 0005): AES-GCM data keys wrapped by the KEK; email lookups use an HMAC blind index.",
            "Append-only audit and consent (ADR 0006): transcript views, playbacks, decisions and overrides are all logged.",
            "Retention: housekeeping deletes recordings and transcripts after the company's period (180 days by default) and closes stuck attempts after 90 s.",
          ]}
        />
      </Section>

      <Section
        id="deploy"
        title="Deploying it"
        lead="Quickest path for a demo or pilot: one VM running Docker Compose behind Caddy, with LiveKit Cloud for media so you don't operate WebRTC yourself."
      >
        <Panel caption="Only Caddy is public. The API and Postgres stay on the internal Docker network.">
          <BoxDiagram
            id="deploy"
            title="Deployment diagram"
            width={1040}
            height={410}
            nodes={DEPLOY_NODES}
            edges={DEPLOY_EDGES}
            frames={[{ x: 200, y: 20, w: 830, h: 270, label: "One VM · Docker Compose" }]}
          />
        </Panel>
        <Code>{DEPLOY_STEPS}</Code>
        <div className="grid gap-4 md:grid-cols-2">
          <Panel>
            <h3 className="font-semibold">Managed alternative</h3>
            <Bullets
              items={[
                "Website on Vercel; API and worker on Render, Railway or Fly.io.",
                "Postgres 16 on Neon, Supabase or RDS (two roles, RLS).",
                "The worker must be a long-running process, not serverless.",
                "Keep one API instance always on for housekeeping, or schedule make purge.",
              ]}
            />
          </Panel>
          <Panel>
            <h3 className="font-semibold">Before real candidates</h3>
            <Bullets
              items={[
                "A real email provider (only a dev outbox exists today).",
                "KEK in a KMS; recordings in object storage (the RecordingStore interface is ready).",
                "Legal review of the consent notice.",
              ]}
            />
          </Panel>
        </div>
        <p className="text-sm text-muted-foreground">
          The full settings table is in <code className="text-micro">architecture.md</code> at the repository root.
        </p>
      </Section>

      <footer className="flex justify-center pb-10">
        <LinkButton href="/" variant="outline">
          Back to the start page
        </LinkButton>
      </footer>
    </main>
  );
}
