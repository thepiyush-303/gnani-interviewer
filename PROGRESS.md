# Progress

Where the build stands, phase by phase. Decisions live in [decisions.md](decisions.md); the phase plan is in [idea.md §7](idea.md). This file is updated as work is done (decisions.md D46).

_Last updated: 2026-12-20 (Phase 3a committed and pushed; Phase 3b started)._

| Phase | What | Status | Branch |
| --- | --- | --- | --- |
| Stage 0 | Foundations: plan format, library, checker, database safety rules | Done, merged | `candidate-onboarding` (PR #1) |
| 1a | Recruiter setup: sign-in, team, interview editor, publishing | Done, merged | `phase-1a-recruiter-setup` (PR #2) |
| 1b | AI assistant, new look, light and dark themes | Done, merged | `phase-1b-ai-assistant` |
| 2 | Candidate entry: links, landing, consent, pre-flight | Done, merged | `phase-2-candidate-entry` (PR #3) |
| 3a | Voice interview: room, speech, scripted interview, transcript, timings | Done, pushed (not merged; real Gnani speech untested) | `phase-3a-voice-interview` |
| 3b | Recording, recruiter's transcript view, hardening | Not started | |

---

## Phase 3a: Voice interview

**Goal (idea.md Phase 3 exit, the 3a part):** a full scripted interview runs end to end in the browser; the transcript is stored; voice-to-voice delay is measured per turn (P50 recorded). Recording is 3b.
**Decisions:** Q19, D47–D54.

### Setup
- [x] LiveKit server: `make voice-server` (downloads v1.14.1 into git-ignored `tools/`, checks the checksum)
- [x] Voice worker package `services/agent` (LiveKit Agents 1.9.6, Gnani plugin, Silero VAD); `make dev-agent`
- [x] Settings: `LIVEKIT_*`, `AGENT_API_TOKEN`, `SPEECH_MODE`, `GNANI_API_KEY` (you add it), `VOICE_MAX_LIVE`. `make env` adds missing settings to an existing `.env` without changing a line; empty values now count as "not set"

### Backend
- [x] Migration 0005: live session fields, transcript lines (encrypted), per-turn timings, session events
- [x] Join endpoint: room pass + one interviewer per room (explicit dispatch), live-interview limit
- [x] Internal endpoints for the voice worker (begin, transcript line, turn timings, event, end), shared secret
- [x] Candidate page knows when an interview is finished
- [x] Tests (API: join, LiveKit down, live limit, shared secret, a whole worker run, interrupted attempt; database security tests cover the new tables and lookups)

### Voice worker
- [x] Scripted interview: greeting and AI disclosure, readiness, questions in order, acknowledgements, closing
- [x] Gnani Prisma v3.0 and Timbre v3.0; stand-in speech mode without a key
- [x] Time limit (soft and hard), candidate controls (repeat, end), progress and clock for the screen
- [x] Transcript lines and per-turn timings sent to the API; P50/P95 at the end
- [x] The outcome is reported even when the connection drops or the job shuts down (found by the browser run, fixed, tested)
- [x] Tests for the script logic, the report queue, the stand-in speech and the end reporting

### Website
- [x] Interview screen: listening/thinking/speaking, clock, "Question N of M", captions, mute (with a mic level meter), repeat, end with confirmation, connection quality, "Test mode" label for stand-in speech
- [x] Finished screen (finished, ended by you, interrupted, our fault)
- [x] Microphone asked for before the room opens, so a refusal never uses up an attempt; "Try again" for busy or unreachable voice rooms

### Checks (2026-12-20)
- [x] Python tests, ruff, mypy: 386 tests pass (36 new in 3a); `make check-gen` clean
- [x] Web lint, type check, production build
- [x] Scripted browser run (Chrome, simulated microphone, stand-in speech): a whole interview with one "Repeat question" (6 answers, about 100 s, status completed, 14 transcript lines, 6 turn timings); a second candidate ending early in the light theme (ended by candidate); a third whose browser was killed mid-interview (interrupted, `candidate_left`, about 20 s later). No browser errors.
- [x] Measured with stand-in speech: voice-to-voice P50 1.23 s, P95 1.23 s, nearly all of it the 1.2 s wait that decides an answer has ended. Real Gnani adds its speech-to-text and voice start-up time on top.
- [x] Your local database migrated to 0005
- [ ] Real Gnani speech (needs your key)
- [ ] Clicked through by hand
- [x] Committed and pushed

### Not done yet, and honest limits
- **Real speech is untested.** No Gnani key yet, so every run used the stand-in voice (a tone) and stand-in transcripts. The Gnani settings follow the plugin's code, not a live call.
- **No recording yet** (3b). The AI says "transcribed", not "recorded".
- **A crashed worker can leave an attempt "live".** If the worker process is killed outright, nothing reports the end; the attempt stays "live" and the candidate can rejoin it. A clean-up job for this is 3b hardening.
- **Leaving ends the attempt.** A browser refresh mid-interview counts as leaving; LiveKit's own reconnect covers short network blips only.
- **Clock skew:** the screen's clock uses the worker's start time, so a badly set computer clock shows a wrong time (the time limit itself is kept by the worker).
- Not tried with a real microphone, on a phone, or with more than one interview at a time.
- `make dev-agent` uses LiveKit's `dev` mode, which prints a "deprecated" notice but works.

---

## Phase 2: Candidate entry

**Goal (idea.md Phase 2 exit):** a candidate reaches a "ready" state; the microphone is never requested before consent; consent records are complete and can't be changed.
**Decisions:** Q18, D36–D46.

### Backend
- [x] Migration 0004: candidate links, requests, sessions, link rules, public link, draft notice v1
- [x] Cross-company lookups by link token (as for team invites)
- [x] Recruiter endpoints: link rules, public link on/off, add candidate, list, copy link, withdraw link, resend email
- [x] Requests: list, approve, decline; email to the interview's owner
- [x] Candidate endpoints: open link, consent, withdraw consent, request another format, pre-flight result, start (consent gate)
- [x] Public sign-up with Turnstile check and per-IP limit
- [x] Emails: candidate invite, request notice
- [x] Audit entries for every step
- [x] Tests (11 new API tests; database security tests cover the new tables and lookups)

### Website
- [x] Candidates tab in the interview page (links, public link, requests)
- [x] Candidate pages: landing and notice, consent, request another format, pre-flight, ready
- [x] Public sign-up page with Turnstile
- [x] Regenerated TypeScript client (`make gen`)

### Checks (2026-12-19)
- [x] Python tests, ruff, mypy: 350 tests pass (15 new); `make check` is clean, generated files up to date
- [x] Web lint, type check, production build
- [x] Scripted browser run: invite → notice → consent → device checks (simulated microphone) → request → start; public sign-up through Turnstile's test key; Candidates tab; both themes. No errors in the API log.
- [x] Your local database migrated to 0004 (`make migrate`)
- [ ] Clicked through by hand
- [x] Committed and pushed

### Not done yet, and honest limits
- "Start interview" sets up the attempt, then stops: the voice room is Phase 3.
- The notice is our draft wording, not legally reviewed (D38); English only.
- Not tried with a real microphone, or on a phone.
- Production still needs a real email provider (T3) and Turnstile keys (D39).
- Approve and Decline only record the answer; there is no scheduling yet.


---

## Open items from earlier phases

- **Q16 "please confirm" items** (in decisions.md): failed AI requests that used no tokens don't count against the daily limit; AI wording warnings must quote the job description.
- **Q18 "please confirm" items** (in decisions.md): which optional consents are shown, who sees candidates, public sign-up with an existing email.
- **Real Claude calls are untested** (no Claude sign-in on this machine yet).
- **Nobody has clicked through 1b or the themes by hand** yet; only scripted screenshots.
- **Still to choose:** a real email provider (T3); production Turnstile keys (D39).
