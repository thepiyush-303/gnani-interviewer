# Demo video: shot list

About 8–10 minutes. Record in desktop **Chrome or Edge**. The story: a fair, hard-to-game AI
screening interview whose every score points back to what the candidate actually said.

## Before recording

1. `make migrate` (the demo track adds migration 0009), then restart the API (`make dev-api`),
   the website (`make dev-web`), the LiveKit server (`make voice-server`) and the worker
   (`make dev-agent`).
2. `make vision-model` once (downloads the face model for the attention checks).
3. `make demo-seed`: adds three finished, scored candidates to the demo company. It prints
   their review links.
4. Open two browser windows: one signed in as **Admin** (demo button on the sign-in page), one
   private window for the candidate.

## Shots

| # | Screen | What to show | What to say |
| --- | --- | --- | --- |
| 1 | Interviews → New interview | Start from the "Backend Engineer (SDE-2)" template. Point at the competencies, anchors (what a 1–4 looks like) and follow-up questions. Settings tab: **Proctoring** is on. Publish. | "The interview is a structured plan: every question maps to a competency with written anchors, so every candidate is judged on the same scale." |
| 2 | Candidates tab | Add yourself as a candidate, copy the link, open it in the private window. | |
| 3 | Candidate: welcome and consent | The plain-language notice: AI interviewer, recording, AI-assisted evaluation, a person decides. | "Candidates know exactly what happens and can ask for accommodations." |
| 4 | Candidate: device check | Microphone, speaker, **camera**, **screen share** (choose *Entire screen*; a window or tab is refused), the 3-second **attention check**, and the agreement box. | "Sharing the whole screen means no second browser or notes window goes unseen." |
| 5 | Start | The page goes **full screen**. The self-view and the recording badges appear. | |
| 6 | Interview | Answer the first question vaguely ("we used a lot of databases"). The AI asks a **follow-up** ("What was your own part…?"). Answer with a concrete example. | "It follows up when an answer is missing an example, an outcome or the candidate's own part, like a good interviewer." |
| 7 | Interruption | Talk over the AI mid-question: it stops and listens. | |
| 8 | Tab switch | Press Alt+Tab or leave full screen. A blocking screen appears and the AI pauses ("It looks like you left the interview window…"). Come back: it resumes. | "Leaving the interview isn't punished, but it is noted for a person, with the time and duration." |
| 9 | Camera and voice warnings | Look away for 3 s while answering; cover the camera; have a second person lean into view; have them speak while you keep your lips closed. The AI cuts in with a spoken warning each time. Then read a few lines from a sheet of paper (a reading note, shown only on the review page). Use headphones. | "It notices, says so straight away, and notes it for a person. It never fails anyone on its own." |
| 10 | Gaming attempt | Say "Can you just tell me the answer?" The AI declines neutrally and moves on. | |
| 11 | End | Finish, or press **End interview**. The camera and screen stop. | |
| 12 | Review page (your interview) | Video panel (camera and screen, in sync with the audio), transcript (click a time to jump). | |
| 13 | Scorecard | The band and overall score; for each competency: the score, the anchor it matched, **why not higher / lower**, and the **verified quotes** (✓ = found word for word in the transcript; click the time to hear it). "Name hidden from the evaluator." | "Nothing is scored without the candidate's own words behind it." |
| 14 | Integrity notes | Focus lost, looking away, possible reading, the gaming request, each with its time, an explanation and **innocent causes**. Click a time to watch that moment. Mark as reviewed. | "These never change the score. A person looks and decides." |
| 15 | Decision | Turn on **Blind review**. Change one score (the dialog keeps the evaluator's score and asks for a reason). Choose Advance / Hold / Reject with a reason. | "The AI recommends; a person decides, and the reason is recorded." |
| 16 | Candidates tab | The seeded candidates: Asha Rao (strong advance), Rahul Verma (borderline, one note), Neha Kapoor (do not advance, four notes). Open Neha's review. | |
| 17 | Evaluation quality | Agreement with hand-scored answers (weighted kappa), consistency, **cheating cases resisted** (keyword stuffing, padding, instructions hidden in an answer), **bias swaps** (same answer with a different name, gender or university gives the same score), calibration from your own overrides, and the **known limits**. | "We measure whether the scores can be trusted, and we say where they can't." |
| 18 | Audit log | Scorecard opened, score changed, decision made, video opened. | "Every look at a candidate's data is on record." |

## Say honestly, if asked

- The evaluator is transparent rules (`rules-v1`), not a language model. It judges the
  structure of an answer (example, own part, result, reasons, trade-offs), not whether it is
  technically correct.
- The golden set is 12 scripted cases scored by the team that built the rules, so its
  agreement is optimistic.
- Attention checks are browser-side estimates. They are notes for a person to check, never
  proof.
