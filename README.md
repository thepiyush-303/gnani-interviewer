# Interviewer

An AI voice interviewer for hiring teams: set up a role, share a link, review evidence-backed
results. [idea.md](idea.md) has the research and the phase plan, [decisions.md](decisions.md)
the product decisions, and [docs/adr/](docs/adr/README.md) the engineering ones.

**Status: Phase 3a, the voice interview** (on branch `phase-3a-voice-interview`; progress in [PROGRESS.md](PROGRESS.md)). Built so far:
- Stage 0: the Interview Plan schema and its checker; a starter library for software
  engineering, customer support and campus freshers; consent profiles; a database with tenant
  isolation, an append-only audit log and consent ledger, and encrypted candidate data;
  generated TypeScript types.
- Phase 1a: email magic-link sign-in (plus development-only demo buttons); companies, team
  invitations and roles; creating interviews from a template or blank; a section-by-section
  plan editor with autosave and the checker's findings next to each field; publishing frozen
  versions; closing; an audit log.
- Phase 1b: an assistant that drafts a plan from a pasted job description and makes chat
  edits, every suggestion reviewed before it applies; a wording check for job descriptions;
  library-only drafts when AI isn't set up; daily limits and a usage log; a new look with
  light and dark themes.
- Phase 2: candidate links (one per candidate, plus a public sign-up link per interview);
  the candidate's notice and consent; requests for another format or an accommodation;
  device checks; and the consent gate in front of "Start interview".
- Phase 3a: the voice interview. An AI interviewer in a LiveKit room runs a fixed script
  (AI disclosure, the plan's questions, closing) with Gnani speech. The candidate's screen has
  captions and controls. The transcript is saved encrypted, with per-turn timings.

Not built yet: recording and the recruiter's transcript view (Phase 3b), AI-led follow-up
questions, scheduling, scoring and review.
[decisions.md](decisions.md) ("What's built" sections) explains it all in plain words.

## Layout

```
packages/py-common/   interviewer_common: plan schema + validation, library, consent, crypto
services/api/         interviewer_api: FastAPI app, SQLAlchemy models, Alembic migrations
services/agent/       interviewer_agent: the voice worker (LiveKit Agents) that runs interviews
packages/ts-client/   TypeScript types + client generated from the API's OpenAPI document
apps/web/             Next.js app (App Router, Tailwind, shadcn/ui); /api bridge to the API
scripts/              local setup helpers (db_setup.py, init_env.py, livekit_server.py)
tools/                downloaded programs such as the LiveKit server (git-ignored)
infra/                docker-compose.yml for later phases (untested)
docs/adr/             architecture decision records
```

## Prerequisites

- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- Node.js 22 or later; pnpm runs through corepack, so you don't install it
- PostgreSQL 16, with the server binaries in `/usr/lib/postgresql/*/bin` (Ubuntu's `postgresql`
  package). Tests start their own throwaway server from these binaries; set `PG_CTL` if yours
  are elsewhere.

## Quickstart

```bash
# One time: give your OS user a Postgres role that can create the database and the
# app's restricted runtime role.
sudo -u postgres createuser --createdb --createrole $USER

make setup      # uv sync + pnpm install
make env        # writes .env with fresh local keys and a random runtime DB password
make db-setup   # creates the runtime role `interviewer_app` and the `interviewer` database
make migrate    # applies migrations as your (owner) role

make dev-api    # http://127.0.0.1:8000/docs
make dev-web    # http://localhost:3000 (second terminal)
```

Pulled new code? Run `make migrate` again, because new phases add tables.

### Signing in locally

- **Quickest:** on http://localhost:3000/login, use a **Log in as Admin / Recruiter / Hiring
  Manager / Viewer** button. It opens the seeded Demo Company. These buttons exist only when
  `ENVIRONMENT=dev`; the API refuses them anywhere else.
- **Real flow:** enter any email. No email is actually sent yet: the link appears on
  http://localhost:3000/dev/outbox (and in the API's log). Open it and click **Continue**.

The browser only talks to the website. The website forwards `/api/v1/...` to the API
(`API_BASE_URL`), which accepts changes only from `WEB_BASE_URL` (Origin check).

### The AI assistant

It works in one of three ways, set by `AI_MODE` in `.env` (default `auto`):

- **Real AI (Claude Opus 5.5):** sign in once with `ant auth login   # or set ANTHROPIC_API_KEY`.
  Run it yourself, in your own terminal: it opens a browser to a Claude Console account. The
  API notices the sign-in within a minute, without a restart. Calls are billed to that account.
- **Sample replies:** `AI_MODE=fake` tries the whole flow without AI (development only; the API
  refuses to start with it when `ENVIRONMENT=prod`).
- **No AI:** with no sign-in or key (or `AI_MODE=off`), drafts come from the starter library,
  labelled "Made without AI", and chat is off.

Limits per company per 24 hours: `AI_DAILY_DRAFTS` (20) and `AI_DAILY_CHAT_EDITS` (200).
**Settings → AI assistant** shows which mode is on and what has been used.

### Candidates

After publishing an interview, open its **Candidates** tab. Add a candidate (their invite
email appears in the developer outbox, http://localhost:3000/dev/outbox), or open the public
link. The candidate's link (`/i/...`) shows the notice, asks for consent, runs the device
checks and ends at "Start interview", which opens the voice interview (below).

The public sign-up form uses Cloudflare Turnstile. Locally it uses Cloudflare's public test
keys, which always pass, and the API skips the check when `TURNSTILE_SECRET_KEY` is empty.

### The voice interview

It needs two more programs running, each in its own terminal:

```bash
make env            # once: adds the new settings (AGENT_API_TOKEN, LIVEKIT_*, ...) to .env
make voice-server   # LiveKit server on ws://127.0.0.1:7880 (downloads it into tools/ the first time)
make dev-agent      # the voice worker that joins each interview
```

Then press **Start interview** on a candidate link. Allow the microphone; the AI introduces
itself and asks the questions.

How the conversation behaves (Phase 4, decisions.md Q21):

- **Turn-taking:** a local end-of-turn model (LiveKit `turn-detector-v1-mini`, downloaded with
  the installed packages, about 450 MB of memory per worker) hears whether an answer sounds
  finished. The AI replies about 0.9 s after a finished answer and waits up to 3 s through an
  "umm…". Early in an answer (under 8 s of speech) it waits 3.5 s, because the first
  sentence is rarely the whole answer; short requests still get a quick reply.
- **Talking over the AI** stops it, except during the opening and the "out of time" line.
  Short sounds such as "mm-hmm", "okay" or "haan" don't stop it.
- **Silence:** "Take your time" at 15 s, an offer to repeat at 30 s, and moving on at 60 s.
- **Spoken requests:** "can you repeat that?", "give me a minute" / "I'm ready" (also a
  button), "are you a real person?".
- **Follow-ups and time (Phase 5a, decisions.md Q22):** after each answer, word rules check
  what it's missing (an example, "I" not only "we", a result, reasons, trade-offs) and the AI
  asks the plan's matching follow-up, at most the plan's limit per question. Behind
  schedule, follow-ups stop first, then optional questions are skipped. With the plan's
  warm-up setting on, it opens with one unscored question about the candidate's current
  role. Requests to reveal answers, scores or its instructions get a neutral reply and an
  integrity note on the review page. No language model is used yet.
- **Mic check:** the browser warns when the microphone sends no sound for 20 s, or when you
  speak while muted.
- **Pre-made phrases:** the fixed lines (nudges, hold, mic) are made once per voice and saved
  in `var/phrase-cache/` (git-ignored, setting `PHRASE_CACHE_DIR`). Delete the folder to make
  them again.

**Synthetic candidate:** with the API, LiveKit server and worker running, `make synthetic`
starts a test interview (as the demo admin, on the Backend Engineer template). It joins as
the candidate with prepared voice clips: pauses, "mm-hmm", interruptions, "repeat that",
"give me a minute", silence. It then prints PASS / FAIL / SKIP for each scenario, plus the
cut-in rate and reply delay. The full report is saved in `var/synthetic/reports/`. The
clips are made once with Gnani's "Shubham" voice and saved in `var/synthetic/`. Without a
Gnani key, the stand-in speech can't hear words, so most checks show SKIP. Use
`--api` / `--origin` for a stack on other ports.

- **Speech:** with `GNANI_API_KEY` in `.env`, the worker uses Gnani Prisma v3.0 (speech to
  text) and Timbre v3.0 (the AI's voice). Without it, and only in development, it uses
  **stand-in speech**: the AI's voice is a soft tone, its words appear as captions, and your
  answers are saved as "(stand-in transcript: about N seconds of speech)". Add the key to
  `.env` yourself (`SPEECH_MODE=auto` picks it up) and restart `make dev-agent`.
- At most `VOICE_MAX_LIVE` (8) interviews run at once.
- The worker never touches the database: it reports to the API's internal endpoints with
  `AGENT_API_TOKEN`.

### Recordings and the review page

- When the candidate agreed to recording, the worker records both voices (candidate on the
  left channel, AI on the right) and sends 30-second pieces to the API, which encrypts them
  and saves them in `var/recordings/` (git-ignored; change it with `RECORDINGS_DIR`).
- In the Candidates tab, **View interview** opens the review page: the facts, the transcript
  and a **Play recording** button; click a time in the transcript to hear that moment.
  Viewers see the facts only. Every transcript view and playback is in the audit log.
- Clean-up runs inside the API: attempts whose worker stopped reporting are marked
  interrupted after 90 seconds, and recordings and transcripts are deleted after the company's
  retention periods (180 days by default). `make purge` runs it by hand;
  `HOUSEKEEPING=false` turns the automatic run off.
- Recording and joining use PyAV (`av`), which comes with its own audio libraries; nothing
  extra to install.

### Running the demo (proctoring, scorecards, evaluation quality)

- `make migrate`, then restart the API, website, LiveKit server and worker.
- `make vision-model` once: downloads the face model the attention checks use into
  `apps/web/public/mediapipe/` (git-ignored; `make setup` also does it).
- `make demo-seed` (with the API running): adds a published interview and three finished,
  scored candidates to the demo company, and prints their review links. They have
  transcripts, scorecards and integrity notes, but no audio or video.
- Proctored interviews (the default; switch off in the interview's Settings tab) need desktop
  **Chrome or Edge**: the candidate shares their entire screen, the page goes full screen, and
  the camera records. Leaving the window pauses the interview; looking away, reading and other
  faces are noted for a person to check. Notes never change a score.
- The review page shows the scorecard (every score backed by verified quotes), the integrity
  notes, and the decision form. **Evaluation quality** in the top bar shows agreement with
  hand-scored answers, cheating cases, bias swaps and calibration. `make eval-check` prints the
  same golden-set report in the terminal.
- The shot list for the demo video is [docs/demo-script.md](docs/demo-script.md); putting it online for free is [docs/deployment.md](docs/deployment.md).

### Production notes

- Run the website behind a load balancer or proxy that appends the visitor's address to
  `X-Forwarded-For`, and set `TRUSTED_PROXY_HOPS` on the website to the number of such proxies
  (usually 1). Otherwise visitors can fake their IP address (decisions.md D16). Also put the
  website server's address in the API's `TRUSTED_PROXY_IPS`.
- Back up `RECORDINGS_DIR` with the database (or replace the local folder with cloud storage):
  the database holds the list of pieces, the folder holds the encrypted audio.
- Set `ENVIRONMENT=prod`: this turns off the demo buttons and outbox and makes the session
  cookie `Secure`.
- For the AI assistant, give the API an `ANTHROPIC_API_KEY` from your secret store. Don't
  rely on an `ant auth login` sign-in on a server.
- For the public sign-up link, create a Turnstile widget in a (free) Cloudflare account. Give
  the API its `TURNSTILE_SECRET_KEY` (it refuses to start in production without one) and
  build the website with `NEXT_PUBLIC_TURNSTILE_SITE_KEY` (decisions.md D39).
- For the voice interview, run a real LiveKit server (or LiveKit Cloud) and give the API and
  the worker its `LIVEKIT_URL`, `LIVEKIT_API_KEY` and `LIVEKIT_API_SECRET`, plus a long random
  `AGENT_API_TOKEN` shared by both (and `LIVEKIT_PUBLIC_URL` if browsers reach LiveKit at
  another address). The API refuses to start in production with the
  development LiveKit key or without the token. Stand-in speech is refused in production.

Check a plan from a starter template (the response includes its validation report):

```bash
curl -s localhost:8000/v1/interview-plans/from-template \
  -H 'content-type: application/json' -d '{"template_id": "backend_engineer_sde2"}'
```

## Everyday commands

| Command | What it does |
|---|---|
| `make test` | All Python tests. Database tests start a throwaway Postgres server |
| `make lint` | ruff, mypy (strict), ESLint, TypeScript |
| `make gen` | Regenerate the JSON Schema, OpenAPI document and TypeScript types after changing a Pydantic model |
| `make check-gen` | Fail if those generated files are stale (CI runs this) |
| `make check` | lint + test + check-gen |
| `make demo-seed` | Three finished, scored demo candidates (API must be running) |
| `make eval-check` | The evaluator's golden-set report: agreement, cheating cases, bias swaps |

## How the pieces fit

- **One plan schema** ([ADR 0003](docs/adr/0003-pydantic-plan-schema-source-of-truth.md)).
  Pydantic models in `interviewer_common.plan` generate the JSON Schema, which feeds the OpenAPI
  document, which feeds the TypeScript types. Change the Python, run `make gen`, and commit
  all of them.
- **Two database roles** ([ADR 0004](docs/adr/0004-tenant-isolation-rls-two-roles.md)).
  Migrations run as the owner (`DATABASE_URL_OWNER`). The API connects as `interviewer_app`
  (`DATABASE_URL_APP`), which can't bypass row-level security. Query tenant data only inside
  `tenant_session(sessions, org_id)`.
- **Encrypted personal data** ([ADR 0005](docs/adr/0005-envelope-encryption-blind-index.md)).
  `KEK_B64` in `.env` protects every organisation's data key. Losing it makes stored
  candidate data unreadable, so don't regenerate `.env` on a database you want to keep.
- **Append-only records** ([ADR 0006](docs/adr/0006-append-only-audit-and-consent.md)).
  Database triggers reject `UPDATE`, `DELETE` and `TRUNCATE` on `audit_logs`, `consents`,
  `interview_versions` and `notice_versions`, even for the owner.

## Library content status

Every competency, question and template in `packages/py-common/src/interviewer_common/library/data/`
is `status: draft`: written from published structured-interview practice, but not yet reviewed
by an industrial-organisational psychologist or piloted ([decisions.md](decisions.md), question 10).
Don't use scores from it for real hiring decisions until it is.
