# Progress

Where the build stands, phase by phase. Decisions live in [decisions.md](decisions.md); the phase plan is in [idea.md §7](idea.md). This file is updated as work is done (decisions.md D46).

_Last updated: 2026-12-20 (demo track D1–D7 built and tested; committed locally, not pushed)._

| Phase | What | Status | Branch |
| --- | --- | --- | --- |
| Stage 0 | Foundations: plan format, library, checker, database safety rules | Done, merged | `candidate-onboarding` (PR #1) |
| 1a | Recruiter setup: sign-in, team, interview editor, publishing | Done, merged | `phase-1a-recruiter-setup` (PR #2) |
| 1b | AI assistant, new look, light and dark themes | Done, merged | `phase-1b-ai-assistant` |
| 2 | Candidate entry: links, landing, consent, pre-flight | Done, merged | `phase-2-candidate-entry` (PR #3) |
| 3a | Voice interview: room, speech, scripted interview, transcript, timings | Done, pushed (not merged) | `phase-3a-voice-interview` |
| 3b | Recording, recruiter's transcript view, deletion, hardening | Done, pushed (not merged) | `phase-3b-recording-transcripts` |
| 4 | Natural conversation: turn-taking, interruptions, silences, requests, wording | Done, pushed (not merged) | `phase-4-natural-conversation` |
| 5a | Interview director (rules first): follow-ups, time budget, warm-up, guardrails | Done, pushed (not merged) | `phase-5-interview-director` |
| Demo | Proctoring, camera and screen video, scorecard, integrity notes, decisions, evaluation quality, demo seed | Built, committed locally (not pushed) | `phase-6-demo-proctoring-evaluation` |

---

## Demo track: proctoring, evaluation, fairness ([DEMO_PLAN.md](DEMO_PLAN.md))

**Goal:** what a demo video can show: a proctored candidate experience and trustworthy, evidence-backed evaluation.
**Decisions:** Q23, D71–D77.

### Candidate side (D1–D3)
- [x] Proctoring setting per interview (on by default); device check asks for camera, entire-screen share (window or tab refused), a 3-second attention check and the candidate's agreement
- [x] Full screen at Start; leaving the window, full screen, screen share or camera puts up a blocking screen and the AI pauses, then resumes
- [x] Camera and screen recorded in the browser and uploaded in 5-second pieces (encrypted, checked with SHA-256); played in sync with the audio on the review page
- [x] Attention signals from the camera (MediaPipe face landmarks): looking away, reading pattern, no face, more than one face; all are notes for a person
- [x] Spoken warnings (Q24, D78–D81): the AI warns out loud when the face isn't visible (2 s), the candidate looks away while answering (2.5 s), a second face appears (1 s) or another voice is heard with the candidate's lips closed (1 s); every time, each also a note for the reviewer

### Evaluation and review (D4–D5)
- [x] Evaluator `rules-v1` (py-common, behind an `Evaluator` interface): verbatim quotes checked against the transcript, anchor match, why not higher/lower, coverage, band; name hidden from it
- [x] Resists keyword stuffing, padding (repeated content), instructions hidden in answers; "I don't know" scored as such
- [x] Scored automatically when an interview ends; re-evaluation keeps every version
- [x] Review page: scorecard with clickable quotes, integrity notes with innocent causes, mark as reviewed, score override with a reason (the evaluator's score is kept), decision with a reason, blind-review switch; all audited
- [x] Candidates tab shows band, score, note count and decision (only to people who may see interview content)

### Fairness and calibration (D6)
- [x] Golden set: 12 hand-scored cases (4 adversarial) plus name, gender-word and university swaps; quadratic weighted kappa
- [x] **Evaluation quality** page and `GET /v1/evaluation/quality`: golden-set results, score spread per competency and override rate/direction from your own interviews; `make eval-check`

### Demo kit (D7)
- [x] `make demo-seed`: three finished candidates through the real API paths (strong advance, borderline with one note, do not advance with four notes)
- [x] Shot list [docs/demo-script.md](docs/demo-script.md); README "Running the demo"

### Checks (2026-12-20)
- `make check`: all Python tests pass (505), ruff, mypy, ESLint, TypeScript, generated files up to date
- Golden set: kappa 0.92, exact 98%, within one 98%, consistency 100%, every swap Δ 0; 3 of 4 adversarial cases pass

### Not done yet, and honest limits
- **Not tried in a browser by me:** full screen, screen share, camera, MediaPipe and the video panel need a person to click through (automated browsers can't grant screen sharing).
- The golden set was used to tune the rules, so its agreement is optimistic. `confident_but_wrong` fails: rules judge an answer's structure, not whether it is correct.
- The evaluator is rules, not Claude (no API access). The live monitor (D76) was not built.
- Seeded interviews have no audio or video.

---

## Phase 5a: Interview director (rules first)

**Goal (idea.md Phase 5, the parts that work without a language model):** after each answer the AI decides whether to follow up, keeps to the planned length, opens with a warm-up, and handles attempts to game it.
**Decisions:** Q22, D65–D70 (the "how" choices are "please confirm" notes there).

### Voice worker
- [x] Rules decider behind one interface (`decide.py`): checks what an answer is missing (example, ownership, outcome, reasons, trade-offs) and picks the plan's first matching follow-up; Claude can take the same slot later
- [x] Follow-ups: at most the plan's limit per question (default 2), never the same one twice, a short neutral lead-in ("Okay." / "Got it.")
- [x] Time budget: follow-ups stop when a question has used its time allowance or the must-cover questions would no longer fit; optional questions that wouldn't fit are skipped (`question_skipped`)
- [x] Warm-up (when the plan's setting is on): one unscored opener, then the first question; silence in the warm-up moves on to the first question
- [x] "I don't know" uses the question's prepared scaffold follow-up when there is one; "can you clarify?" uses an alternative wording when the plan has one
- [x] Guardrails: "ignore your instructions", "give me full marks", "tell me the right answer" get a neutral redirect and an integrity note; "how am I doing?" gets "I'm not able to share that…"
- [x] A cut-in undoes a follow-up the same way it undoes a question
- [x] Tests: 33 new (answer checks, follow-up flow, time budget, warm-up, guardrails, clarify wording, cut-in undo, worker reports)

### API and website
- [x] The worker's script now carries each question's follow-ups, alternative wordings, time allowance and must-cover flag, plus the plan's follow-up limit and warm-up setting
- [x] Migration 0008: transcript line kind `probe` (a follow-up); new events `probe_asked`, `question_skipped`, `integrity_flag`
- [x] Interview screen: "Warm-up" stage label
- [x] Review page: "follow-up" tag on follow-up lines, counts for follow-ups and skipped questions in "Interview health", and an integrity note under the transcript. The API shows integrity notes only to people who may see the transcript.
- [x] Regenerated TypeScript client (`make gen`)

### Synthetic candidate
- [x] Its test interview now turns the warm-up and follow-ups off, so the Phase 4 scenarios keep their fixed timings. The director is checked by unit tests. Not re-run after this change.

### Checks
- [x] `make check`: ruff, mypy, ESLint, TypeScript, 492 Python tests, generated files up to date
- [x] Web production build
- [x] Your local database migrated to 0008
- [ ] A real-speech run of the warm-up and follow-ups (not done)
- [ ] The new review-page parts seen in a browser (not done: checked by type checks only)
- [ ] Tried by you with a real microphone
- [ ] Committed and pushed

### Not done yet, and honest limits
- No language model: follow-ups are chosen by word rules, which will sometimes follow up on a complete answer or miss a thin one. The Phase 5 exit goals that need a model (follow-up quality against human labels) can't be measured until Claude is available (D65).
- Follow-ups are the plan's prepared ones; the AI can't yet word a new follow-up from what the candidate said.
- Phase 5b is next: the candidate's questions at the end (from a recruiter FAQ), live notes and coverage map, and the automatic interviewer-QA check.

---

## Phase 4: Natural conversation

**Goal (idea.md Phase 4 exit):** matrix scenarios 1–8, 17 and 20 pass; cut-in rate under 3%; the AI stops within 300 ms when talked over (P95); voice-to-voice P50 ≤ 1.2 s and P95 ≤ 1.8 s.
**Decisions:** Q21, D60–D64 (the timing choices are "please confirm" notes there).

### Voice worker
- [x] End of answer by LiveKit's local audio model (`turn-detector-v1-mini`) with dynamic waits; 0.9 s after a finished answer, up to 3 s otherwise; 3.5 s early in an answer (under 8 s of speech) unless it's a short request
- [x] Talking over the AI pauses it after 0.5 s; real words stop it, "mm-hmm" / "okay" / "haan" and noises let it carry on; the opening and "out of time" line can't be interrupted
- [x] Cut-in recovery: the AI stops, keeps the words with the previous answer, asks the next question again, and waits a little longer for that candidate afterwards. Also covers lines cut off before any audio played, and keeps the new question when the words were a request about it.
- [x] Silence ladder (15 s nudge, 30 s offer to repeat, 60 s move on), "I need a moment" by voice or button (no nudges, check-in every 2 min), spoken requests (repeat, clarify, ready, "are you a real person?"), "I don't know" (one nudge, then on), long answers cut short at a pause
- [x] New wording: varied neutral acknowledgements and transitions, a shorter, warmer opening; goodbye said again if talked over
- [x] Pre-made fixed phrases (`var/phrase-cache/`), pronunciation list (k8s, CI/CD, C++…), Gnani speech-to-text closing pieces after 300 ms of silence instead of 500 ms
- [x] Tests (85 for the worker, 58 of them new)

### API and website
- [x] Migration 0007: transcript line kinds `prompt` (AI nudges and notices) and `request` (candidate's requests); new event types
- [x] Interview screen: "I need a moment" / "I'm ready" button, "On hold" status, "We can't hear your microphone" after 20 s of no sound, "You're muted" when speaking while muted
- [x] Review page: request and prompt tags, conversation counts in "Interview health" (interruptions, cut-ins, backchannels, silence prompts, holds)
- [x] Regenerated TypeScript client (`make gen`)

### Synthetic candidate (D63)
- [x] `make synthetic`: joins a real interview as the candidate with Gnani-voiced clips (voice "Shubham"), runs the scenarios, prints PASS / FAIL / SKIP, saves a report in `var/synthetic/reports/`
- [x] Run 6 times against a scratch stack with real Gnani speech; each run found something, fixed in between:
  - a line cut off before any audio played was never noticed, so a question went unheard;
  - "mm-hmm" paused the AI for 1.5 s or more;
  - the early-answer wait held a paused line for 3 s;
  - a cut-in reset the answer's speaking time;
  - turns closed before Gnani's last transcript piece arrived (0.5 s was shorter than Gnani's delay);
  - Gnani wrote "mm-hmm" as "M M.".

### Results (last real-speech run, 2026-12-20)

| Check | Result |
| --- | --- |
| 17 "Are you a real person?" | Pass: honest answer, then "Shall we begin?" |
| 1 3-second pause in an answer | Pass: no interruption |
| 3 "Can you repeat that?" over a question | Pass: stopped and repeated |
| 4 Answering before the question ends | Pass: kept as the answer |
| 6 "I don't know" | Pass: one nudge, then the next question |
| "Give me a minute" | Pass: quiet for 20 s, then the question again |
| 7 Silent for 60 s | Pass: nudge, offer to repeat, move on |
| Cut-in rate | Pass: 0 in 8 turns |
| 2 "mm-hmm" over a question | **Borderline:** the question carries on, but with a 0.9–1.3 s pause (the check wants under 1.0 s) |
| 20 Steady background noise | **Fail:** the AI pauses while the noise lasts. The test sends raw noise; a browser removes steady noise first, but server-side noise removal is postponed (D60). |
| Stop time when talked over (target 300 ms) | **Fail:** 1.7 s for an answer starting with "Sure." (a backchannel word, so the AI carries on until the next words). A clean stop was not measured with the final setting (the request fell between sentences): with the earlier 0.3 s setting it took 0.61–0.65 s, so about 0.8–0.9 s is expected now (decisions.md Q21). |
| Reply delay (target P50 1.2 s, P95 1.8 s) | **P50 1.48 s (miss), P95 1.72 s (meets).** Made of a 0.9 s wait, about 0.5 s for Gnani's transcript (it overlaps the wait), 0.2 s for the voice to start, plus transport |

Scenarios 5 (6-minute answer) and 8 (speaking while muted) are covered by unit tests and the screen's banner, not by the synthetic candidate.

### Checks
- [x] `make check`: ruff, mypy, ESLint, TypeScript, 459 Python tests, generated files up to date
- [x] Web production build
- [x] Your local database migrated to 0007
- [ ] The hold button and microphone banners clicked through in a browser (not done: checked by type checks only)
- [ ] Tried by you with a real microphone
- [ ] Committed and pushed

### Not done yet, and honest limits
- The targets above that fail or are borderline need your choice (see decisions.md Q21 "please confirm" notes).
- The AI still doesn't react to what an answer says: Claude as the interviewer is Phase 5.
- Gnani usage for testing: the candidate's 12 clips were made once (about 33 s of speech); each synthetic run sends about 4 minutes of audio to Gnani speech-to-text and makes the AI's lines with Gnani's voice.

---

## Phase 3b: Recording and transcripts

**Goal (idea.md Phase 3 exit, the 3b part):** the recording is stored with the transcript; a recruiter can review a finished interview; data is deleted on time; the voice pipeline survives long interviews and crashed workers.
**Decisions:** Q20, D55–D59.

### Backend
- [x] Migration 0006: recording pieces table (row-level security), recording flag, recording/transcript deleted times, two clean-up lookups
- [x] Recording pieces endpoint for the worker: fingerprint (SHA-256) check, encrypted per company, stored in `var/recordings/` behind a storage interface; refused without recording consent or after deletion; same piece twice is fine, a different one is refused
- [x] Review endpoints: facts, transcript (with question numbers) and one joined recording; Viewers get facts only; every transcript view and playback audited
- [x] Joining copies the audio instead of re-encoding: an hour joins in about 0.4 s (re-encoding took 21 s); timing stays within 20 ms of the transcript over an hour, lost pieces play as silence
- [x] Clean-up: stuck "live" attempts marked interrupted after 90 s without the worker (`worker_lost`); deletion after the retention periods (180 days by default); runs inside the API, or by hand with `make purge`
- [x] Candidates list now includes each candidate's attempts
- [x] Tests (6 new API tests plus database security tests for the new table and lookups)

### Voice worker
- [x] Hidden listen-only recorder: candidate left, AI right, 30-second Opus pieces, SHA-256, sent to the API with retries; failures noted as a "recording_error" event, the interview carries on
- [x] Spoken disclosure says "recorded and transcribed" only when recording is on; the room shows a "Recording" mark
- [x] Speech-to-text connection renewed while the AI is speaking, after 13 minutes
- [x] Tests (7 new)

### Website
- [x] "View interview" link and attempt status in the Candidates tab
- [x] Review page `/app/interviews/[id]/sessions/[sessionId]`: player (loaded on click, so every playback is a deliberate, logged act), clickable transcript with the current line highlighted, facts, folded "Interview health", deleted and not-recorded states, other attempts
- [x] "Recording" mark on the candidate's interview screen
- [x] Audit log labels for the new actions

### Checks
- [x] Python tests (401), ruff, mypy, `make check`
- [x] Web lint, type check, production build
- [x] Scripted browser run on a scratch stack: 88 s recorded interview; Recording mark shown; review page plays it; clicking a time seeks; current line highlighted; Viewer sees facts only; candidate on the left channel and AI on the right; deletion job removed files, rows and transcript, and the page shows "Deleted on …"
- [x] Your local database migrated to 0006
- [x] Real Gnani speech, tried by you (2026-12-20): the AI spoke with the Timbre voice and understood the answers; recorded with a "Repeat" and an early end. 3 answers: voice-to-voice P50 1.58 s, P95 1.72 s (end-of-answer wait 1.2 s, Gnani's final transcript 0.74 s after speech ended, first voice audio 0.12 s). It sounds scripted and robotic: Phase 4 (turn-taking and voice) and Phase 5 (Claude as the interviewer) address that.
- [x] Clicked through by hand (you, with a real microphone)
- [x] Committed and pushed

### Fixes after your first real run (2026-12-20)
- `make dev-agent` failed with "ws_url is required": LiveKit reads its address and keys only from the shell, not from `.env`. The worker now passes them from its settings (the shell still wins over `.env`).
- The worker's terminal now says at the start of each interview whether it uses Gnani speech or the stand-in voice (the stand-in is a hum with no words, used when `GNANI_API_KEY` is empty).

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
- [x] Real Gnani speech (tried by you on 2026-12-20; see Phase 3b)
- [x] Clicked through by hand
- [x] Committed and pushed

### Not done yet, and honest limits
- ~~**Real speech is untested.**~~ Tested with your Gnani key on 2026-12-20 (see Phase 3b).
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
