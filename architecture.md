# Architecture

How the AI Interviewer is put together: the moving parts, how a voice interview flows through
them, where data lives and how it is protected, and how to deploy it.

The same content, with drawn diagrams, is in the web app at **`/architecture`**
(http://localhost:3000/architecture locally). Product decisions are in
[decisions.md](decisions.md), engineering decisions in [docs/adr/](docs/adr/README.md).

---

## 1. The system at a glance

Five programs you run, plus outside services:

| Part | Code | Tech | Job |
| --- | --- | --- | --- |
| **Website** | `apps/web` | Next.js 16 (App Router), React 19, Tailwind, shadcn/ui | Recruiter app, candidate pages, interview room. Also a bridge (`/api/v1/...`) to the API, so browsers never talk to the API directly. |
| **API** | `services/api` | FastAPI, SQLAlchemy (async), Alembic | All business logic: accounts, interviews, plans, candidates, consent, recordings, evaluation, review, audit. Runs clean-up in the background. |
| **Voice worker** | `services/agent` | LiveKit Agents (Python) | Joins each interview room as the AI interviewer: speaks, listens, takes turns, asks follow-ups, records audio, reports to the API. Never touches the database. |
| **LiveKit server** | (binary / LiveKit Cloud) | WebRTC SFU | Carries live audio (and camera/screen) between the candidate's browser and the worker. |
| **PostgreSQL 16** | migrations in `services/api/alembic` | Row-level security | Every table; tenant isolation by company. |

Shared code: `packages/py-common` (the Interview Plan schema, plan checker, question library,
consent, encryption, evaluation rules, integrity signals) and `packages/ts-client`
(TypeScript types generated from the API's OpenAPI document, `make gen`).

Outside services: **Gnani** (speech to text and the AI's voice), **Claude API** (the plan
assistant, optional), **Cloudflare Turnstile** (public sign-up bot check), an **email
provider** (magic links, invites; only a dev outbox today), and **MediaPipe** (face model,
served from our own site, runs in the candidate's browser).

```mermaid
flowchart LR
  subgraph Browsers
    R[Recruiter browser]
    C[Candidate browser<br/>mic, camera, screen<br/>MediaPipe face checks]
  end

  subgraph Platform
    W[Website<br/>Next.js :3000<br/>/api bridge]
    A[API<br/>FastAPI :8000]
    DB[(PostgreSQL<br/>RLS, encrypted fields)]
    FS[(Recording store<br/>encrypted pieces)]
    LK[LiveKit server<br/>:7880 WebRTC]
    AG[Voice worker<br/>LiveKit Agents]
  end

  subgraph Outside
    G[Gnani<br/>STT + TTS]
    CL[Claude API]
    T[Turnstile]
    M[Email]
  end

  R -- HTTPS --> W
  C -- HTTPS --> W
  W -- "/api/v1/* (server side)" --> A
  C <-- "WebRTC audio" --> LK
  AG <-- "WebRTC audio" --> LK
  A -- "create room, dispatch worker, tokens" --> LK
  AG -- "internal API + bearer token" --> A
  A --> DB
  A --> FS
  AG <--> G
  A --> CL
  A --> T
  A --> M
```

### Rules that shape the design

- **The browser only talks to the website.** `apps/web/src/app/api/[...path]/route.ts`
  forwards `/api/v1/...` to the API with only the headers it needs (session cookie, Origin,
  content type, the visitor's address). The session cookie stays first-party and the API is
  never public. The API also rejects changes whose `Origin` is not `WEB_BASE_URL`.
- **The worker is stateless and has no database access.** It gets the interview script from
  `POST /internal/v1/voice/sessions/{id}/begin` and reports lines, turns, events, recording
  pieces and the end to the same internal endpoints, authenticated with `AGENT_API_TOKEN`.
- **The plan is the contract.** Pydantic models in `py-common` are the single source of truth;
  the JSON Schema, OpenAPI document and TypeScript types are generated from them and CI
  fails if they drift (`make check-gen`).
- **People decide.** Integrity signals and the scorecard are evidence for a reviewer. Nothing
  rejects a candidate automatically.

---

## 2. A voice interview, end to end

```mermaid
sequenceDiagram
  autonumber
  participant C as Candidate browser
  participant W as Website
  participant A as API
  participant L as LiveKit
  participant V as Voice worker
  participant G as Gnani

  C->>W: open /i/{token}
  W->>A: /v1/candidate/open, consent, preflight
  C->>W: Start interview
  W->>A: /v1/candidate/start, /join
  A->>L: create room + dispatch "interviewer"
  A-->>C: LiveKit URL + candidate token
  C->>L: join room (mic, camera, screen)
  L->>V: job for this room
  V->>A: /internal/.../begin
  A-->>V: script (questions, follow-ups, timing)
  loop each question
    V->>G: text to speech
    V->>L: AI voice
    L->>C: audio + captions
    C->>L: candidate speech
    L->>V: audio
    V->>G: speech to text
    V->>A: /utterances, /turns, /events
    V->>A: PUT /recording/{n} (30 s audio piece)
  end
  C->>A: proctor events + camera/screen chunks (via website)
  V->>A: /end
  A->>A: evaluate (rules-v1), store scorecard
```

**Inside the worker** (`services/agent/src/interviewer_agent/`):

- `worker.py`: the LiveKit Agents entry point; one job per room.
- `script.py`: the fixed script: AI disclosure, optional warm-up, the plan's questions, close.
- `decide.py`: the interview director (Phase 5a). Word rules find what an answer lacks (an
  example, "I" ownership, a result, reasons, trade-offs) and pick the plan's follow-up.
- `pacing.py`: the time budget. Behind schedule, follow-ups stop first, then optional
  questions are skipped.
- `intents.py`, `lexicon.py`: spoken requests ("repeat that", "give me a minute", "are you
  real?") and gaming attempts ("tell me the answer", "rate me five"), which get a neutral
  reply and an integrity flag.
- `speech.py` / `fake_speech.py`: Gnani Prisma (STT) and Timbre (TTS), or stand-in speech in
  development.
- `recorder.py`: two-channel audio (candidate left, AI right), sent in 30-second pieces.

Turn-taking uses LiveKit's local end-of-turn model; backchannels ("mm-hmm", "haan") never count
as a turn; silences get "take your time" (15 s), a repeat offer (30 s), then moving on (60 s).

---

## 3. Proctoring and integrity

Runs in the candidate's browser (`apps/web/src/lib/proctor/`, `components/candidate/proctor.tsx`):

- Full screen, entire-screen share (one window or tab is refused), camera self-view.
- Leaving is caught: tab or window switch, leaving full screen, stopping the share, covering
  the camera. Each shows a blocking "Return to the interview" screen and is recorded with its
  time and duration.
- MediaPipe face landmarks, calibrated per person: no face, more than one face, looking away,
  possible reading. Only while the candidate is answering; short glances never flag.

Signals go to `POST /v1/candidate/proctor/events`; camera and screen are uploaded as small
encrypted chunks to `PUT /v1/candidate/media/{kind}/{take}/{seq}`.
`packages/py-common/src/interviewer_common/integrity.py` gives every signal a plain
explanation and the usual innocent causes. **Signals never change a score.**

---

## 4. Evaluation

```mermaid
flowchart LR
  T[Transcript<br/>candidate lines only] --> U[Question → answer<br/>→ follow-up units]
  U --> E[Evidence per competency<br/>verbatim quotes, tagged]
  E --> S[Score 1–4<br/>against the plan's anchors]
  S --> B[Recommendation band<br/>weights, must-pass, coverage]
  B --> SC[Scorecard v N<br/>never overwritten]
  I[Integrity flags] -.separate panel.-> RV[Review page]
  SC --> RV
  RV --> D[Human decision<br/>advance / hold / reject + reason]
```

- `interviewer_common/evaluation/rules.py`: the `rules-v1` evaluator behind an `Evaluator`
  interface, so a language model can replace it later.
- Only the candidate's own words count. Repeating keywords or talking longer earns nothing.
  Fluency, accent and grammar are never scored. The evaluator never sees the name or email.
- Bands: Strong advance, Advance, Borderline, Do not advance, or Incomplete (under 70%
  assessed). "Not assessed" (skipped for time) is never a penalty.
- `golden.py`, `quality.py`: the golden set and agreement, consistency, counterfactual and
  adversarial checks.
- Each evaluation is a new row (`SessionEvaluation`); re-evaluating never overwrites.

---

## 5. Data and security

```mermaid
flowchart TB
  subgraph Postgres
    O[Owner role<br/>runs migrations, owns schema]
    APP[interviewer_app role<br/>NOBYPASSRLS, data only]
    RLS{{Row-level security<br/>org_id = current company}}
    AUD[(Audit log + consent ledger<br/>append-only)]
  end
  API[API] -- every request --> APP --> RLS
  O -. make migrate .-> Postgres
  KEK[KEK<br/>env var today, KMS later] --> DEK[Per-record data keys]
  DEK --> PII[Encrypted fields:<br/>names, emails, transcripts]
  DEK --> REC[Encrypted recording pieces]
  BI[Blind index key] --> LOOK[Searchable email hashes]
```

- **Tenant isolation (ADR 0004):** two database roles. The API connects as
  `interviewer_app`, which cannot bypass row-level security; each request sets the current
  company and Postgres filters every row.
- **Envelope encryption (ADR 0005):** personal fields, transcripts and recordings are
  encrypted with AES-GCM data keys wrapped by `KEK_B64`. Lookups by email use a blind index
  (HMAC), never plaintext. **Losing `KEK_B64` makes the data unreadable: back it up.**
- **Append-only audit and consent (ADR 0006):** every transcript view, playback, decision and
  override is logged; the runtime role cannot update or delete these rows.
- **Retention:** the API's housekeeping loop deletes recordings and transcripts after the
  company's retention period (180 days default) and marks attempts whose worker stopped
  reporting as interrupted after 90 s.
- **Auth:** email magic links, session cookie set by the website; roles Admin, Recruiter,
  Hiring Manager, Viewer. Candidates use a per-candidate link token.

---

## 6. Repository layout

```
apps/web/             Next.js website (recruiter app, candidate pages, /api bridge, /architecture)
services/api/         FastAPI app, models, routes, Alembic migrations, housekeeping
services/agent/       LiveKit Agents voice worker + synthetic candidate
packages/py-common/   Plan schema & checker, library, consent, crypto, evaluation, integrity
packages/ts-client/   Generated OpenAPI types + typed client
scripts/              init_env, db_setup, livekit_server, vision-model
infra/                docker-compose.yml (Postgres, Redis, MinIO; untested)
docs/adr/             Architecture decision records
```

---

## 7. Deploying it

### What production needs

| Setting | Where | Why |
| --- | --- | --- |
| `ENVIRONMENT=prod` | API, worker | Turns off demo logins and the dev outbox, makes cookies `Secure`, refuses stand-in speech. |
| `DATABASE_URL_OWNER`, `DATABASE_URL_APP` | API (owner only for migrations) | Two roles, see §5. |
| `KEK_B64`, `BLIND_INDEX_KEY_B64` | API | Encryption keys. Generate once, store in a secret manager, back up. |
| `WEB_BASE_URL`, `CORS_ORIGINS` | API | The public website address (Origin check, links in emails). |
| `API_BASE_URL`, `TRUSTED_PROXY_HOPS=1` | Website | Where the bridge forwards; how many proxies add `X-Forwarded-For`. |
| `TRUSTED_PROXY_IPS` | API | The website server's address. |
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` (+ `LIVEKIT_PUBLIC_URL`) | API, worker | A real LiveKit server or LiveKit Cloud; dev keys are refused. |
| `AGENT_API_TOKEN` | API, worker | Long random shared secret. |
| `GNANI_API_KEY` | Worker | Speech. |
| `ANTHROPIC_API_KEY` | API (optional) | Plan assistant; without it drafts come from the library. |
| `TURNSTILE_SECRET_KEY` / `NEXT_PUBLIC_TURNSTILE_SITE_KEY` | API / website build | Required in prod for the public sign-up link. |
| `RECORDINGS_DIR` | API | A persistent volume; back it up with the database. |

### Quickest path: one VM with Docker Compose

Best for a demo or pilot: one machine (4 vCPU / 8 GB is comfortable; each worker uses about
450 MB for the turn model), a domain, and **LiveKit Cloud** so you don't operate WebRTC
yourself (free tier is enough for a demo).

```mermaid
flowchart LR
  U[Users] -->|443| CD[Caddy<br/>TLS + X-Forwarded-For]
  CD --> WEB[web :3000]
  WEB --> API[api :8000]
  API --> PG[(postgres<br/>volume)]
  API --> VOL[(recordings<br/>volume)]
  AGT[agent] --> API
  AGT <--> LKC[LiveKit Cloud]
  U <-->|WebRTC| LKC
  AGT <--> GN[Gnani]
```

Steps:

1. **LiveKit Cloud:** create a project; copy its URL (`wss://...livekit.cloud`), API key and
   secret.
2. **VM:** Ubuntu with Docker; point `app.example.com` at it; open ports 80 and 443.
3. **Images:** add three Dockerfiles (none exist yet):
   - `web`: `node:22`, `corepack pnpm install --frozen-lockfile`, `./scripts/vision-model.sh`,
     `pnpm --filter web build` (pass `NEXT_PUBLIC_TURNSTILE_SITE_KEY` as a build arg),
     run `pnpm --filter web start`.
   - `api`: `python:3.12-slim` + `uv sync --frozen --package interviewer-api`, run
     `uvicorn interviewer_api.main:app --host 0.0.0.0 --port 8000 --proxy-headers`.
   - `agent`: same base, `--package interviewer-agent`, run
     `python -m interviewer_agent.worker start`. Run it once at build time with
     `download-files` so the turn model is baked into the image.
4. **Compose:** extend `infra/docker-compose.yml` with `web`, `api`, `agent` and a `caddy`
   service (`app.example.com { reverse_proxy web:3000 }`, automatic HTTPS). Keep the API and
   Postgres on the internal network only. Mount volumes for Postgres and `RECORDINGS_DIR`.
5. **Secrets:** `make env` locally to generate keys, then copy them into a production `.env`
   on the server with the settings above (`ENVIRONMENT=prod`).
6. **Database:** `docker compose run --rm api python scripts/db_setup.py` then
   `alembic -c services/api/alembic.ini upgrade head` (run migrations on every deploy).
7. `docker compose up -d`. Check the API with
   `docker compose exec api python -c "import urllib.request as u; print(u.urlopen('http://localhost:8000/readyz').read())"` (database should be `ok`), then
   sign in at `https://app.example.com/login` and run one interview end to end.
8. **Backups:** nightly `pg_dump` plus the recordings volume, and keep `KEK_B64` somewhere
   safe and separate.

### Managed alternative (less ops, more pieces)

| Part | Service |
| --- | --- |
| Website | Vercel (set `API_BASE_URL` to the API's private or authenticated URL) |
| API | Render / Railway / Fly.io web service, with a persistent disk for recordings |
| Worker | Render / Railway / Fly.io background worker (long-running, not serverless) |
| Database | Neon, Supabase or RDS Postgres 16 (needs two roles and RLS: avoid poolers in transaction mode for the owner role) |
| LiveKit | LiveKit Cloud |

The worker must be a long-running process (it holds WebRTC connections), so serverless
platforms don't work for it. The API runs housekeeping in-process, so keep at least one
instance always on (or set `HOUSEKEEPING=false` and run `make purge` on a schedule).

### Before real candidates

- A real email provider (only a dev outbox exists today).
- Move `KEK_B64` into a KMS, and recordings to object storage (the `RecordingStore`
  interface is ready; MinIO is already in the compose file).
- The consent notice wording is a draft and needs legal review.
