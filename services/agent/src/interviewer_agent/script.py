"""The fixed interview script (Phase 3a, decisions.md D51; Phase 4, Q21).

No AI writes live speech yet: the interviewer greets the candidate, says it is an AI,
asks whether they're ready, asks the plan's questions in order with a short neutral
acknowledgement between them, and closes. Phase 4 makes it sound and behave less like a
script: varied wording, simple spoken requests ("can you repeat that?", "give me a
minute", "are you a real person?"), "I need a moment" (hold), nudges after long
silences, a polite interjection after very long answers, and recovery when it started
talking before the candidate had finished. Phase 5 replaces this with the interview
director (idea.md §6.1), which keeps the same inputs and outputs.

This module is plain Python (no audio, no network) so it can be tested directly.
Times are seconds on the interview clock, which starts when the interviewer starts
speaking.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from interviewer_agent.intents import Intent, classify
from interviewer_common.voice import InterviewScript, UtteranceKind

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
MIC_SILENT = (
    "I can't hear anything from your microphone. Please check that it's connected and not muted."
)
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
)


class Stage(StrEnum):
    INTRO = "intro"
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


class InterviewDirector:
    def __init__(self, script: InterviewScript) -> None:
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
        self._undo: tuple[Stage, int, str | None] | None = None
        """Where the interview was before the last transition (for cut-in recovery)."""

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

    def _next_lead(self, ack: str | None = None) -> str:
        """An acknowledgement plus a transition, varied so no two in a row match."""
        n = self._acks
        self._acks += 1
        ack = self._pick(ACKNOWLEDGEMENTS, n) if ack is None else ack
        if self.index == self.total - 1:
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
        self._undo = (self.stage, self.index, self.end_reason)

    def _advance(self, ack: str | None, clock_s: float, reason_if_done: str) -> Line:
        """Move on from the current question: the next one, or the closing."""
        self._remember()
        if self.index >= self.total - 1:
            lead = f"{ack or 'Thank you.'} That was my last question."
            # The goodbye after an answer can be talked over: the candidate may not have
            # finished (a cut-in), and then the AI lets them go on (Q21).
            return self._closing(lead, reason_if_done, interruptible=True, transition=True)
        if clock_s >= self.soft_cap_s:
            lead = f"{ack or 'Thank you.'} We've reached the end of our time, so I'll stop here."
            return self._closing(lead, "time_cap", interruptible=True, transition=True)
        self.index += 1
        return self._question(self._next_lead(ack))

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
            self.stage = Stage.QUESTIONS
            self.index = 0
            lead = self._pick(FIRST_QUESTION, len(self.script.session_id))
            return CandidateTurn("reply", None, intent), self._question(lead)

        turn = CandidateTurn("answer", qid, intent)
        if intent is Intent.DONT_KNOW:
            tries = self._dont_know.get(self.index, 0) + 1
            self._dont_know[self.index] = tries
            if tries == 1:
                return turn, Line(text=SCAFFOLD, kind="prompt", question_id=qid)
            return turn, self._advance("No problem.", clock_s, "finished")
        if cut_short:
            ack = "Thank you, that's helpful. In the interest of time, let's move on."
            if self.index < self.total - 1 and clock_s < self.soft_cap_s:
                self._remember()
                self.index += 1
                return turn, self._question(ack)
            return turn, self._advance("Thank you, that's helpful.", clock_s, "finished")
        return turn, self._advance(None, clock_s, "finished")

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
        if self.stage is Stage.QUESTIONS and self.current_question_id is not None:
            question = self.script.questions[self.index]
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
        question = self.script.questions[self.index]
        return Line(
            text=f"Okay. Here's the question again. {question.text}",
            kind="repeat",
            question_id=question.id,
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
        self.stage, self.index, self.end_reason = self._undo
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
