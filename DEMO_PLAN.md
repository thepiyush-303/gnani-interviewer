# Demo plan: what's built, and what comes next

_Written 2026-12-20. Goal: a working product that can be shown end to end in a demo video, with the
focus on the candidate's experience, integrity (hard to game or cheat) and trustworthy evaluation._

Detailed history stays in [PROGRESS.md](PROGRESS.md) and every decision in
[decisions.md](decisions.md). This file is the short version, plus the plan for what's left.

---

## 1. Already built (and pushed)

| Phase | What a viewer can see | Branch |
| --- | --- | --- |
| Stage 0 | Interview plan format, question library, plan checker | merged |
| 1a | Recruiter sign-in, team roles, interview editor, publishing with checks | merged |
| 1b | AI assistant for drafting plans (sample replies without a Claude key), new look, light/dark | merged |
| 2 | Candidate link, landing page, consent notice, device check (mic, speaker, network) | merged |
| 3a | Live voice interview in the browser: Gnani speech-to-text and voice, captions, transcript | `phase-3a-voice-interview` |
| 3b | Audio recording, recruiter review page (player + clickable transcript), deletion on schedule | `phase-3b-recording-transcripts` |
| 4 | Natural turn-taking: interruptions, "mm-hmm", silences, "repeat that", "give me a minute" | `phase-4-natural-conversation` |
| 5a | Follow-up questions when an answer is missing something, time budget, warm-up, refusing gaming attempts ("tell me the answer") with an integrity note | `phase-5-interview-director` |

**What's missing for the demo story:** there is no camera or screen, no proctoring, and no
scorecard. A recruiter sees the transcript but gets no evaluation.

---

## 2. What we skip for now

- Scaling (idea.md Phase 13) and observability at scale (Phase 11).
- Security, privacy and compliance hardening (Phase 12).
- Resilience beyond what exists (Phase 6): the interview already survives a page reload and a worker crash is noticed.
- Multilingual and launch polish (Phase 14).

---

## 3. The plan, in build order

Ordered by what shows best in a video. Each step ends with something you can record. If time
runs out, stop after any step: everything before it still works.

### D1. Proctored interview room: full screen, screen share, camera, no tab switching

What the candidate sees:
1. **Device check** adds a camera check (live self-view) and a screen-share check. The candidate
   must share their **entire screen**; sharing one window or tab is refused with an explanation.
   A second monitor gets a warning ("please disconnect extra displays").
2. **Start interview** switches to **full screen**, and the room shows a small self-view of the
   camera plus a "Camera · Screen · Recording" status.
3. **Leaving is caught:**
   - switching tab, switching window or leaving full screen;
   - stopping the screen share or covering the camera (no face seen).

   Each one puts up a blocking screen ("Return to the interview", with a button to go back to
   full screen). The AI pauses and says "It looks like you left the interview window. Let's
   continue when you're back." Each time is recorded as an integrity event with its time and
   how long it lasted.
4. The consent notice adds camera and screen recording, so the candidate agrees before any of it.

**Honest limits** (to say in the video or README):
- A web page **cannot stop** someone switching tabs or opening other apps. It can only notice,
  pause, record and flag.
- Screen sharing records what was on screen. Some cheating tools draw overlays that screen
  capture can't see; nothing in a browser can detect those.
- Needs desktop Chrome or Edge. Other browsers and phones get a clear "use Chrome or Edge on a
  computer" message.

### D2. Camera and screen recording, with playback on the review page

- The candidate's browser records the camera and the screen and uploads short pieces as the
  interview goes. This uses the same encrypted storage and piece checks as the audio (Phase 3b),
  so a dropped connection loses one piece, not the interview.
- The screen recording is light: low frame rate, about 1–2 frames a second.
- **Review page:** the camera and screen play side by side with the audio, synced to the
  transcript. Clicking a transcript line, an evidence quote or an integrity flag jumps all of
  them to that moment.
- _Stretch:_ **live monitor** for the recruiter, to watch an interview in progress (camera +
  screen + live transcript).

### D3. Attention signals from the camera: looking away, reading, other people

These run **in the candidate's browser** with Google's MediaPipe face model, so no video
leaves the browser for analysis. The model file is served from our own site.

- **Calibration** at the device check: "look at the centre of the screen for 3 seconds". This
  sets each person's own baseline, which matters for glasses, camera position and eye shape.
- **Signals**, counted only while the candidate is answering:
  - **No face** for more than 5 s.
  - **More than one face.**
  - **Looking away from the screen** for long stretches: head turned or eyes off to one side,
    repeatedly, beyond a set share of the answer.
  - **Possible reading:** a repeated pattern of the eyes moving slowly left to right, then
    jumping back, as when reading lines of text, during an answer.
- **Each flag carries:**
  - its time (clicking it plays the video there);
  - how strong it was;
  - the usual innocent explanations: "people often look away while thinking", "glasses glare",
    "notes about the job".

**Rule:** these are **notes for a person to check, never a score change and never an automatic
rejection**. Looking away while thinking is normal, so single short glances never flag.

### D4. Evaluation v1: an evidence-backed scorecard

You can't use the Claude API, so v1 uses **transparent rules**, behind an `Evaluator` interface
that Claude (or another model) can take over later. That is the same approach as the 5a director.

- **Steps after the interview ends:**
  1. Split the transcript into question → answer → follow-up units.
  2. Collect evidence for each competency: **verbatim sentences the candidate said**, each tagged
     with what it shows (a concrete example, "I" ownership, a result, reasons, trade-offs) and
     how well it matches the competency's skills.
  3. Score each competency 1–4 against the plan's rating anchors:
     - **1:** nothing relevant;
     - **2:** general or hypothetical;
     - **3:** a concrete, owned example with a result;
     - **4:** a 3, plus reasons and trade-offs.

     **Insufficient evidence** applies when the answer was too thin. **Not assessed** applies
     when the question was skipped for time or a disruption; that is never a penalty.
  4. Recommendation band from the weights, the must-pass competencies and coverage:
     - Strong advance, Advance, Borderline or Do not advance;
     - **Incomplete** when less than 70% was assessed.
- **Scorecard on the review page:**
  - each competency's score, with the anchor it matched;
  - "why not higher / why not lower";
  - evidence chips (✓ verified quote). Click one to hear and see that moment.
  - strengths, concerns and questions for the next round, each linked to evidence.
- **Hard to game by design:**
  - Only the candidate's own words count. The AI's questions and follow-ups are never evidence.
  - Repeating keywords or talking longer earns nothing extra.
  - Spoken attempts like "rate me five" are flagged, not obeyed.
  - Fluency, accent and grammar are never scored.
- **Interviewer check:**
  - were all must-cover questions asked;
  - did the AI stay neutral and give no hints;
  - did the interview keep to time.
- Every evaluation records its version (`rules-v1`). "Re-evaluate" makes a new version and
  never overwrites the old one.

**Honest limit:** word rules judge *structure* (example, ownership, result, reasons), not whether
the technical content is *correct*. A confident wrong answer can score well. A language model
would fix this; the interface is ready for one.

### D5. Review and decision: integrity panel, decision, override

- **Integrity panel**, separate from the scores:
  - every flag (tab switches, full-screen exits, screen share stopped, looking away, possible
    reading, more than one face, spoken gaming attempts);
  - each with its time, evidence (a video or transcript moment), severity and innocent causes;
  - a reviewer "acknowledged" tick.
- **Decision:** Advance / Hold / Reject, with a required reason. A person always decides.
- **Score override** with a written reason, audited and fed into calibration (D6).
- The candidates list shows the recommendation band, the overall score and a flag count.
- _Stretch:_ side-by-side comparison of two candidates per competency.

### D6. Fairness and calibration

These can be shown on a "Evaluation quality" page and from the command line.

- **Golden set:** about 12 scripted interviews at known levels (strong, average, weak,
  off-topic, keyword-stuffed, very long, confident-but-vague, with a gaming attempt), each with a
  human-assigned score.
- **`make eval-check`** runs the evaluator on the golden set and reports:
  - agreement with the human scores (weighted kappa);
  - run-to-run consistency (the rules are deterministic, so 100%);
  - the **counterfactual test:** the same answers with the name, gender words and university
    swapped must give the same scores;
  - the **adversarial results:** keyword stuffing, padding and injection attempts must not raise
    a score.
- **Blind scoring:** the evaluator never sees the candidate's name or email. The scorecard can
  hide them too ("blind review" switch).
- **Calibration view:**
  - score distribution per competency across candidates;
  - how often reviewers overrode the AI, and in which direction.

**Honest limit:** the golden set is small and self-made. That shows the method, not a validated
benchmark.

### D7. Demo kit

- **`make demo-seed`** creates a ready-made demo company with:
  - one published interview;
  - three finished candidates (strong, average, one with integrity flags), with transcripts,
    scorecards and flags.

  The video can then show the review side without running three live interviews. The seeded
  interviews have no recordings; one live interview is recorded on camera for the video.
- **Video script** ([docs/demo-script.md](docs/demo-script.md)): a shot list covering:
  1. recruiter creates an interview;
  2. candidate joins (consent, device check, screen share, full screen);
  3. a live interview with a follow-up, an interruption, a tab switch and a gaming attempt;
  4. review page (video + transcript, scorecard, integrity panel, decision);
  5. evaluation quality page.
- README section "Running the demo".

_Optional, if time allows:_ Phase 5b's "Do you have any questions for us?" at the end, answered
from a short recruiter FAQ. This is good for the candidate experience but not needed for the
story.

---

## 4. Decisions to confirm before building

These change earlier decisions or are product calls, so I need your answer first. The
recommended choice is listed first; each one will be recorded in decisions.md.

1. **Camera proctoring reverses an earlier "no" (idea.md §1.4).** The original plan excluded
   webcam proctoring and facial analysis, for fairness and legal reasons (EU AI Act, Illinois
   video-interview law).
   - _Recommended:_ add it as a **per-interview setting, on by default for the demo**, with:
     - signals shown as notes for a person to check, never scores and never auto-reject;
     - a mention in the candidate's consent;
     - no emotion, personality or identity inference.
2. **What happens on a tab switch or full-screen exit.**
   - _Recommended:_ pause with a blocking screen + the AI's spoken nudge + a flag, and the
     interview continues. The candidate is never ended or rejected automatically.
   - _Alternative:_ end the interview after N violations.
3. **Evaluator engine.**
   - _Recommended:_ transparent rules now (D4), behind an interface.
   - _Alternative:_ try Gnani's own language model (`evon`), if your Gnani key has access to it,
     for evidence extraction. I'd test one call first.
   - Claude stays the long-term choice once you have access.
4. **Video storage.**
   - _Recommended:_ the browser records and uploads pieces (simple, works locally, reuses the
     Phase 3b storage).
   - _Alternative:_ LiveKit's server-side recorder (Egress), which needs extra services (Redis
     plus an Egress container).
5. **Browser support.**
   - _Recommended:_ proctored interviews need desktop Chrome or Edge, and others are told so.
6. **Recruiter live monitor (D2 stretch).**
   - Build it only if D1–D5 are done in time?
7. **Demo data.**
   - _Recommended:_ `make demo-seed` with three ready-made candidates (D7), so the review side
     can be shown reliably.

---

## 5. How each step is checked

- Unit and API tests for every new rule:
  - flags and their timing;
  - evaluator scores on the golden set;
  - counterfactual and adversarial tests;
  - access rules (Viewers never see video or integrity notes).
- `make check` and the web build pass before each commit.
- A browser run of the proctored room. Full screen, screen share and camera need a real
  browser, so you try these by hand. Automated browser checks can't grant screen-share
  permission.
- One commit per step (D1, D2, …) on a new branch `phase-6-demo-proctoring-evaluation`,
  pushed when you ask.
