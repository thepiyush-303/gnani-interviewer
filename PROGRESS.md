# Progress

Where the build stands, phase by phase. Decisions live in [decisions.md](decisions.md); the phase plan is in [idea.md §7](idea.md). This file is updated as work is done (decisions.md D46).

_Last updated: 2026-12-19 (Phase 2 built)._

| Phase | What | Status | Branch |
| --- | --- | --- | --- |
| Stage 0 | Foundations: plan format, library, checker, database safety rules | Done, merged | `candidate-onboarding` (PR #1) |
| 1a | Recruiter setup: sign-in, team, interview editor, publishing | Done, merged | `phase-1a-recruiter-setup` (PR #2) |
| 1b | AI assistant, new look, light and dark themes | Done, pushed, **not merged** | `phase-1b-ai-assistant` |
| 2 | Candidate entry: links, landing, consent, pre-flight | Built and checked, pushed, **not merged** | `phase-2-candidate-entry` |
| 3 | Real-time voice interview | Not started | |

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

### Next
- **Phase 3: real-time voice interview** (idea.md §7): voice room, Gnani speech-to-text and text-to-speech, a fixed-script interview, recording and transcript. It needs decisions first (for example the voice framework and the Gnani account).

---

## Open items from earlier phases

- **Q16 "please confirm" items** (in decisions.md): failed AI requests that used no tokens don't count against the daily limit; AI wording warnings must quote the job description.
- **Q18 "please confirm" items** (in decisions.md): which optional consents are shown, who sees candidates, public sign-up with an existing email.
- **Real Claude calls are untested** (no Claude sign-in on this machine yet).
- **Nobody has clicked through 1b or the themes by hand** yet; only scripted screenshots.
- **Still to choose:** a real email provider (T3); production Turnstile keys (D39).
