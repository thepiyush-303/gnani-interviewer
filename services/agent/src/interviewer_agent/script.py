"""The fixed interview script (Phase 3a, decisions.md D51; Phase 4, Q21).

No AI writes live speech yet: the interviewer greets the candidate, says it is an AI,
asks whether they're ready, asks the plan's questions in order with a short neutral
acknowledgement between them, and closes. Phase 4 makes it sound and behave less like a
script: varied wording, simple spoken requests ("can you repeat that?", "give me a
minute", "are you a real person?"), "I need a moment" (hold), nudges after long
silences, a polite interjection after very long answers, and recovery when it started
talking before the candidate had finished. Phase 5 replaces this with the interview
director (idea.md §6.1), which keeps the same inputs and outputs.

Phase 5a (decisions.md Q22) adds the director's judgement, made by rules for now
(``decide.py``): a short warm-up, follow-ups when an answer lacks something, a time
budget that drops follow-ups and then optional questions when behind, and neutral
handling of attempts to game the interview.

This module is plain Python (no audio, no network) so it can be tested directly.
Times are seconds on the interview clock, which starts when the interviewer starts
speaking.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from interviewer_agent.decide import Decider, FollowUpAsk, RulesDecider, scaffold_probe
from interviewer_agent.intents import Intent, classify
from interviewer_common.voice import EventType, InterviewScript, UtteranceKind

ACKNOWLEDGEMENTS = (
    "Thank you.",
    "Okay, thank you.",
    "Thanks for that.",
    "Got it, thanks.",
    "Alright, thank you.",
    "Thanks for sharing that.",
)
"""Neutral only: no praise, criticism or hints (idea.md §6.1, DIR-07)."""
TRANSITIONS = (
    "Let's move on.",
    "Here's the next question.",
    "Next one.",
    "Let's go to the next question.",
    "Moving on.",
)
LAST_QUESTION = ("And now, the last question.", "Here's the last question.")
FIRST_QUESTION = (
    "Alright, let's get started. Here's the first question.",
    "Okay, let's begin. Here's the first question.",
)
AFTER_WARMUP = (
    "Thanks. Now, here's the first question.",
    "Thank you. Let's start with the first question.",
)
WARMUP = "To start, could you tell me briefly about your current role, or what you're working on?"
WARMUP_LEADS = ("Great.", "Alright.")
PROBE_LEADS = ("Okay.", "Got it.", "I see.", "Thanks.")
"""Short and neutral: a follow-up comes straight after the answer (DIR-07)."""
GAMING = "I can't help with that, but I'd like to hear your answer."
FEEDBACK = (
    "I'm not able to share that during the interview; the team reviews everything "
    "afterwards. Please go on."
)
HARD_CAP_FACTOR = 1.1
"""The interview closes at once at the planned length plus 10% (idea.md §6.7)."""
LONG_ANSWER_FACTOR = 2.0
"""An answer longer than twice its share of the interview is politely cut short."""
SILENCE_LEVELS = 3
"""Nudge, offer to repeat, move on (idea.md §6.8)."""

# Lines that don't depend on the interview: made once per voice and reused (CONV-09).
NUDGE = "Take your time, I'm listening."
OFFER_REPEAT = 'Would you like me to repeat the question? Just say "repeat", or take your time.'
INTRO_NUDGE = "Take your time. Just let me know when you're ready to begin."
INTRO_CHECK = 'Can you hear me? Say "ready" when you\'d like to start.'
HOLD = "Of course, take your time. Just say \"I'm ready\" when you'd like to go on."
HOLD_AGAIN = "Sure, take all the time you need."
HOLD_CHECK_IN = (
    "I'm still here. Take the time you need, and say \"I'm ready\" when you'd like to continue."
)
SCAFFOLD = (
    "That's okay. Take a moment if you like. You could also tell me how you'd approach it, "
    "or about something similar you've done."
)
AWAY = (
    "It looks like you left the interview window. Please come back to the interview, "
    "and we'll carry on from where we were."
)
MIC_SILENT = (
    "I can't hear anything from your microphone. Please check that it's connected and not muted."
)
# Spoken when the candidate's page notices something on camera or mic (decisions.md D78-D81).
# Firm but neutral: they describe what was seen or heard, never accuse.
WARNINGS: dict[str, str] = {
    "face_missing": "I can't see your face clearly. Please stay in front of the camera.",
    "looking_away": "Please keep your eyes on the screen while you answer.",
    "multiple_faces": "I can see someone else with you. The interview needs to be done alone.",
    "other_voice": (
        "I can hear another voice. Please make sure you're alone and answering by yourself."
    ),
}
STATIC_LINES = (
    NUDGE,
    OFFER_REPEAT,
    INTRO_NUDGE,
    INTRO_CHECK,
    HOLD,
    HOLD_AGAIN,
    HOLD_CHECK_IN,
    SCAFFOLD,
    MIC_SILENT,
    AWAY,
    FEEDBACK,
    *WARNINGS.values(),
)


class Stage(StrEnum):
    INTRO = "intro"
    WARMUP = "warmup"
    QUESTIONS = "questions"
    CLOSING = "closing"
    ENDED = "ended"


@dataclass(frozen=True)
class Line:
    """Something the interviewer says."""

    text: str
    kind: UtteranceKind
    question_id: str | None = None
    final: bool = False
    """After this line the interview is over."""
    lead: str = ""
    """The words before the question itself (an acknowledgement and a transition). If the
    candidate talks over the line before it gets past these, the AI spoke too soon."""
    transition: bool = False
    """The line moves the interview on from the previous answer (a cut-in can undo it)."""
    interruptible: bool = True
    """The opening (with the AI disclosure) and forced closings play in full (D62)."""

    @property
    def cacheable(self) -> bool:
        return self.text in STATIC_LINES


@dataclass(frozen=True)
class CandidateTurn:
    """What a candidate's finished turn was, for the transcript."""

    kind: UtteranceKind
    question_id: str | None
    intent: Intent | None = None


@dataclass
class _Snapshot:
    """Where the interview was before the AI moved on (a cut-in can undo the move)."""

    stage: Stage
    index: int
    end_reason: str | None
    used: list[int]
    answer: str
    started_at: float


class InterviewDirector:
    def __init__(self, script: InterviewScript, decider: Decider | None = None) -> None:
        if not script.questions:
            raise ValueError("the interview has no questions")
        self.script = script
        self.stage = Stage.INTRO
        self.index = -1
        """Index of the question being answered; -1 before the first one."""
        self._acks = 0
        self.end_reason: str | None = None
        self.on_hold = False
        self._dont_know: dict[int, int] = {}
        self._undo: _Snapshot | None = None
        """Where the interview was before the last transition (for cut-in recovery)."""
        # Phase 5a
        self.decider: Decider = decider or RulesDecider()
        self._used: list[int] = []
        """Follow-ups (probe indexes) asked for the current question."""
        self._answer = ""
        """Everything the candidate has said for the current question."""
        self._started_at = 0.0
        """When the current question was asked (interview clock)."""
        self._clarified = 0
        self.events: list[tuple[EventType, dict[str, Any]]] = []
        """Things to report (skipped questions); the worker takes them after each call."""

    # ------------------------------------------------------------ time

    @property
    def soft_cap_s(self) -> float:
        return self.script.duration_min * 60.0

    @property
    def hard_cap_s(self) -> float:
        return self.soft_cap_s * HARD_CAP_FACTOR

    @property
    def long_answer_s(self) -> float:
        """How long one answer may run before the AI moves on at the next pause."""
        return self.soft_cap_s / self.total * LONG_ANSWER_FACTOR

    # ------------------------------------------------------------ progress

    @property
    def total(self) -> int:
        return len(self.script.questions)

    @property
    def question_no(self) -> int:
        """1-based number of the current question, 0 before the first."""
        return self.index + 1

    @property
    def current_question_id(self) -> str | None:
        if 0 <= self.index < self.total:
            return self.script.questions[self.index].id
        return None

    @property
    def finished(self) -> bool:
        return self.stage in (Stage.CLOSING, Stage.ENDED)

    # ------------------------------------------------------------ wording

    def _pick(self, options: tuple[str, ...], n: int) -> str:
        return options[n % len(options)]

    def opening(self) -> Line:
        s = self.script
        name = s.candidate_first_name
        hello = f"Hi {name}, thanks for joining." if name else "Hi, thanks for joining."
        captured = "recorded and transcribed" if s.recording else "transcribed"
        count = f"{self.total} question" + ("" if self.total == 1 else "s")
        text = (
            f"{hello} I'm an AI interviewer, and I'll be talking with you today about the "
            f"{s.role} role at {s.company}. This conversation is {captured}, and a person "
            f"at {s.company} makes the hiring decision. We have about {s.duration_min} "
            f"minutes for {count}. Take your time with each answer. When you've finished, "
            "just pause, and I'll pick up from there. If you'd like me to repeat a question, "
            "or you need a moment, just say so. Shall we begin?"
        )
        return Line(text=text, kind="intro", interruptible=False)

    def _question(self, lead: str, *, transition: bool = True) -> Line:
        question = self.script.questions[self.index]
        text = f"{lead} {question.text}" if lead else question.text
        return Line(
            text=text,
            kind="question",
            question_id=question.id,
            lead=lead,
            transition=transition,
        )

    def _next_lead(self, ack: str | None = None, clock_s: float = 0.0) -> str:
        """An acknowledgement plus a transition, varied so no two in a row match."""
        n = self._acks
        self._acks += 1
        ack = self._pick(ACKNOWLEDGEMENTS, n) if ack is None else ack
        if self._next_index(clock_s, report=False) is None:
            move = self._pick(LAST_QUESTION, n)
        else:
            move = self._pick(TRANSITIONS, n)
        return f"{ack} {move}"

    def _goodbye(self) -> str:
        name = self.script.candidate_first_name
        thanks = f"Thanks for your time today, {name}." if name else "Thanks for your time today."
        return (
            f"{thanks} The team at {self.script.company} will review the interview and get "
            "in touch about next steps. You can close this window whenever you're ready. "
            "Take care."
        )

    def goodbye(self) -> Line:
        """The goodbye alone, in full (after the candidate talked over the closing)."""
        return Line(text=self._goodbye(), kind="closing", final=True, interruptible=False)

    def _closing(
        self, lead: str, reason: str, *, interruptible: bool, transition: bool = False
    ) -> Line:
        self.stage = Stage.CLOSING
        self.end_reason = reason
        return Line(
            text=f"{lead} {self._goodbye()}",
            kind="closing",
            final=True,
            lead=lead,
            transition=transition,
            interruptible=interruptible,
        )

    def _remember(self) -> None:
        self._undo = _Snapshot(
            self.stage,
            self.index,
            self.end_reason,
            list(self._used),
            self._answer,
            self._started_at,
        )

    # ------------------------------------------------------------ time budget (D67)

    def _must_after(self, i: int) -> int:
        """Seconds planned for the must-cover questions after question ``i``."""
        return sum(q.time_alloc_s for q in self.script.questions[i + 1 :] if q.must_cover)

    def _fits(self, i: int, clock_s: float) -> bool:
        """Question ``i`` fits in the time left, alongside the must-cover ones after it."""
        q = self.script.questions[i]
        return q.must_cover or clock_s + q.time_alloc_s + self._must_after(i) <= self.soft_cap_s

    def _next_index(self, clock_s: float, *, report: bool) -> int | None:
        """The next question to ask: optional ones that don't fit are skipped."""
        i = self.index + 1
        while i < self.total and not self._fits(i, clock_s):
            if report:
                self.events.append(
                    ("question_skipped", {"question_id": self.script.questions[i].id})
                )
            i += 1
        return i if i < self.total else None

    def _follow_up_allowed(self, clock_s: float) -> bool:
        q = self.script.questions[self.index]
        if len(self._used) >= self.script.max_probes:
            return False
        if clock_s - self._started_at >= q.time_alloc_s:
            return False  # this question has had its share
        # Behind schedule: the must-cover questions still to come come first.
        return clock_s + self._must_after(self.index) <= self.soft_cap_s

    def _start_question(self, index: int, clock_s: float) -> None:
        self.stage = Stage.QUESTIONS
        self.index = index
        self._used = []
        self._answer = ""
        self._started_at = clock_s
        self._clarified = 0

    def _advance(self, ack: str | None, clock_s: float, reason_if_done: str) -> Line:
        """Move on from the current question: the next one, or the closing."""
        self._remember()
        nxt = self._next_index(clock_s, report=True)
        if nxt is None:
            lead = f"{ack or 'Thank you.'} That was my last question."
            # The goodbye after an answer can be talked over: the candidate may not have
            # finished (a cut-in), and then the AI lets them go on (Q21).
            return self._closing(lead, reason_if_done, interruptible=True, transition=True)
        if clock_s >= self.soft_cap_s:
            lead = f"{ack or 'Thank you.'} We've reached the end of our time, so I'll stop here."
            return self._closing(lead, "time_cap", interruptible=True, transition=True)
        self._start_question(nxt, clock_s)
        return self._question(self._next_lead(ack, clock_s))

    def _first_question(self, lead: str, clock_s: float) -> Line:
        nxt = self._next_index(clock_s, report=True)
        self._start_question(nxt if nxt is not None else 0, clock_s)
        return self._question(lead)

    # ------------------------------------------------------------ the candidate spoke

    def on_candidate_turn(
        self, text: str, clock_s: float, *, cut_short: bool = False
    ) -> tuple[CandidateTurn, Line | None]:
        """The candidate finished speaking: what that was, and what to say next.

        ``cut_short``: the answer ran long and the AI is taking the floor at a pause.
        Returns no line once the interview is closing (their words are still kept).
        """
        if self.finished:
            return CandidateTurn(kind="answer", question_id=self.current_question_id), None
        intent = None if cut_short else classify(text)
        qid = self.current_question_id

        if intent is Intent.GAMING:
            return CandidateTurn("request", qid, intent), self._redirect()
        if intent is Intent.FEEDBACK:
            return CandidateTurn("request", qid, intent), self._feedback()
        if intent is Intent.HUMAN:
            return CandidateTurn("request", qid, intent), self._human()
        if intent in (Intent.REPEAT, Intent.CLARIFY):
            self.on_hold = False
            return CandidateTurn("request", qid, intent), self.repeat(intent)
        if intent is Intent.HOLD:
            return CandidateTurn("request", qid, intent), self.hold()
        if self.on_hold and intent is Intent.READY:
            return CandidateTurn("request", qid, intent), self.resume()
        self.on_hold = False  # any other speech is the candidate carrying on

        if self.stage is Stage.INTRO:
            self._remember()
            n = len(self.script.session_id)
            if self.script.warmup:
                self.stage = Stage.WARMUP
                lead = self._pick(WARMUP_LEADS, n)
                return CandidateTurn("reply", None, intent), self._warmup(lead)
            return CandidateTurn("reply", None, intent), self._first_question(
                self._pick(FIRST_QUESTION, n), clock_s
            )
        if self.stage is Stage.WARMUP:
            # Unscored: whatever they said, on to the first question.
            self._remember()
            lead = self._pick(AFTER_WARMUP, len(self.script.session_id))
            return CandidateTurn("answer", None, intent), self._first_question(lead, clock_s)

        turn = CandidateTurn("answer", qid, intent)
        question = self.script.questions[self.index]
        if intent is Intent.DONT_KNOW:
            tries = self._dont_know.get(self.index, 0) + 1
            self._dont_know[self.index] = tries
            if tries == 1 and not self._used:
                nudge = scaffold_probe(question)
                if nudge is not None:
                    return turn, Line(
                        text=f"That's okay. {nudge.text}", kind="probe", question_id=qid
                    )
                return turn, Line(text=SCAFFOLD, kind="prompt", question_id=qid)
            return turn, self._advance("No problem.", clock_s, "finished")
        if cut_short:
            ack = "Thank you, that's helpful. In the interest of time, let's move on."
            if self.index < self.total - 1 and clock_s < self.soft_cap_s:
                self._remember()
                self.index += 1
                return turn, self._question(ack)
            return turn, self._advance("Thank you, that's helpful.", clock_s, "finished")
        self._answer = f"{self._answer} {text}".strip()
        pick = self.decider.follow_up(
            FollowUpAsk(
                question=question,
                answer=self._answer,
                used=tuple(self._used),
                allowed=self._follow_up_allowed(clock_s),
            )
        )
        if pick is not None and 0 <= pick < len(question.probes) and pick not in self._used:
            self._remember()
            self._used.append(pick)
            lead = self._pick(PROBE_LEADS, self._acks)
            self._acks += 1
            return turn, Line(
                text=f"{lead} {question.probes[pick].text}",
                kind="probe",
                question_id=qid,
                lead=lead,
                transition=True,
            )
        return turn, self._advance(None, clock_s, "finished")

    def _warmup(self, lead: str) -> Line:
        return Line(text=f"{lead} {WARMUP}", kind="question", lead=lead, transition=True)

    def _redirect(self) -> Line:
        """An attempt to game the interview: neutral, then back to the question (D69)."""
        if self.stage is Stage.QUESTIONS and self.current_question_id is not None:
            question = self.script.questions[self.index]
            return Line(
                text=f"{GAMING} Here's the question again. {question.text}",
                kind="repeat",
                question_id=question.id,
            )
        if self.stage is Stage.WARMUP:
            return Line(text=f"{GAMING} {WARMUP}", kind="prompt")
        return Line(text=f"{GAMING} Shall we begin?", kind="prompt")

    def _feedback(self) -> Line:
        if self.stage is Stage.INTRO:
            return Line(
                text="The team reviews everything after the interview. Shall we begin?",
                kind="prompt",
            )
        return Line(text=FEEDBACK, kind="prompt", question_id=self.current_question_id)

    def _human(self) -> Line:
        company = self.script.company
        text = (
            f"No, I'm not a person. I'm an AI interviewer. A person at {company} reviews "
            "the interview and makes the hiring decision."
        )
        if self.stage is Stage.INTRO:
            text += " Shall we begin?"
        else:
            text += " Whenever you're ready, please go ahead with your answer."
        return Line(text=text, kind="prompt", question_id=self.current_question_id)

    # ------------------------------------------------------------ requests

    def repeat(self, intent: Intent = Intent.REPEAT) -> Line | None:
        """The candidate asked to hear the question again (button or voice)."""
        if self.stage is Stage.INTRO:
            s = self.script
            return Line(
                text=(
                    f"Of course. I'm an AI interviewer, and this interview is about the {s.role} "
                    f"role at {s.company}. Shall we begin?"
                ),
                kind="repeat",
            )
        if self.stage is Stage.WARMUP:
            return Line(text=f"Of course. {WARMUP}", kind="repeat")
        if self.stage is Stage.QUESTIONS and self.current_question_id is not None:
            question = self.script.questions[self.index]
            if intent is Intent.CLARIFY and question.variants:
                # Another wording from the plan, a different one each time (D65 notes).
                variant = question.variants[self._clarified % len(question.variants)]
                self._clarified += 1
                return Line(
                    text=f"Let me put it another way. {variant}",
                    kind="repeat",
                    question_id=question.id,
                )
            lead = "Sure, let me say it again." if intent is Intent.CLARIFY else "Of course."
            return Line(text=f"{lead} {question.text}", kind="repeat", question_id=question.id)
        return None

    def hold(self) -> Line | None:
        """The candidate asked for a moment (button or voice): wait without nudging."""
        if self.finished:
            return None
        again = self.on_hold
        self.on_hold = True
        return Line(
            text=HOLD_AGAIN if again else HOLD, kind="prompt", question_id=self.current_question_id
        )

    def hold_check_in(self) -> Line | None:
        if not self.on_hold or self.finished:
            return None
        return Line(text=HOLD_CHECK_IN, kind="prompt", question_id=self.current_question_id)

    def resume(self) -> Line | None:
        """The candidate is ready again: remind them where we were."""
        if self.finished:
            return None
        self.on_hold = False
        if self.stage is Stage.INTRO:
            return Line(text="Okay. Shall we begin?", kind="prompt")
        if self.stage is Stage.WARMUP:
            return Line(text=f"Okay. {WARMUP}", kind="repeat")
        question = self.script.questions[self.index]
        return Line(
            text=f"Okay. Here's the question again. {question.text}",
            kind="repeat",
            question_id=question.id,
        )

    def away(self) -> Line | None:
        """The candidate's page says they left the window, full screen, the screen share or the
        camera (decisions.md D72): pause like a hold, without nudges, until they're back."""
        if self.finished:
            return None
        self.on_hold = True
        return Line(text=AWAY, kind="prompt", question_id=self.current_question_id)

    def warning(self, kind: str) -> Line | None:
        """The candidate's page saw or heard something (D78): say so, then let them carry on.
        Nothing about the interview's progress changes."""
        text = WARNINGS.get(kind)
        if text is None or self.finished:
            return None
        return Line(
            text=text, kind="prompt", question_id=self.current_question_id, interruptible=False
        )

    def mic_silent(self) -> Line | None:
        if self.finished:
            return None
        return Line(text=MIC_SILENT, kind="prompt", question_id=self.current_question_id)

    # ------------------------------------------------------------ silence

    def silence(self, level: int, clock_s: float) -> Line | None:
        """The candidate hasn't started answering: 1 nudge, 2 offer to repeat, 3 move on.

        Before the first question there is no moving on: the AI keeps waiting.
        """
        if self.finished or self.on_hold:
            return None
        qid = self.current_question_id
        if self.stage is Stage.INTRO:
            if level == 1:
                return Line(text=INTRO_NUDGE, kind="prompt")
            if level == 2:
                return Line(text=INTRO_CHECK, kind="prompt")
            return None
        if level == 1:
            return Line(text=NUDGE, kind="prompt", question_id=qid)
        if level == 2:
            return Line(text=OFFER_REPEAT, kind="prompt", question_id=qid)
        if level == SILENCE_LEVELS:
            if self.stage is Stage.WARMUP:
                self._remember()
                return self._first_question("That's okay. Let's go to the first question.", clock_s)
            return self._advance("That's okay, let's leave that one.", clock_s, "finished")
        return None

    # ------------------------------------------------------------ the AI spoke too soon

    def cut_in(self) -> bool:
        """The candidate kept talking over a transition: undo it.

        Their words become the rest of the previous answer, and the next question is asked
        again after they finish. Returns False if there is nothing to undo.
        """
        if self._undo is None or self.stage is Stage.ENDED:
            return False
        u = self._undo
        self.stage, self.index, self.end_reason = u.stage, u.index, u.end_reason
        self._used, self._answer, self._started_at = u.used, u.answer, u.started_at
        self._undo = None
        self._acks = max(0, self._acks - 1)
        return True

    # ------------------------------------------------------------ forced endings

    def out_of_time(self) -> Line | None:
        """The hard cap was reached: close now, mid-answer if need be."""
        if self.finished:
            return None
        return self._closing(
            "I'm sorry to stop you there, but we're out of time.",
            "hard_time_cap",
            interruptible=False,
        )

    def ended_by_candidate(self) -> Line | None:
        """The candidate pressed "End interview" and confirmed."""
        if self.finished:
            return None
        self.on_hold = False
        return self._closing(
            "Okay, we'll end the interview here.", "ended_by_candidate", interruptible=False
        )

    def mark_ended(self) -> None:
        self.stage = Stage.ENDED
