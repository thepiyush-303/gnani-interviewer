"""The fixed interview script (Phase 3a, decisions.md D51).

No AI writes live speech yet: the interviewer greets the candidate, says it is an AI,
asks whether they're ready, asks the plan's questions in order with a short neutral
acknowledgement between them, and closes. Phase 5 replaces this with the interview
director (idea.md §6.1), which keeps the same inputs and outputs.

This module is plain Python (no audio, no network) so it can be tested directly.
Times are seconds on the interview clock, which starts when the interviewer starts
speaking.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from interviewer_common.voice import InterviewScript, UtteranceKind

ACKNOWLEDGEMENTS = ("Thank you.", "Okay, got it.", "Thanks, that's helpful.")
"""Neutral only: no praise, criticism or hints (idea.md §6.1)."""
HARD_CAP_FACTOR = 1.1
"""The interview closes at once at the planned length plus 10% (idea.md §6.7)."""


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


@dataclass(frozen=True)
class CandidateTurn:
    """What a candidate's finished turn was, for the transcript."""

    kind: UtteranceKind
    question_id: str | None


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

    # ------------------------------------------------------------ time

    @property
    def soft_cap_s(self) -> float:
        return self.script.duration_min * 60.0

    @property
    def hard_cap_s(self) -> float:
        return self.soft_cap_s * HARD_CAP_FACTOR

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

    # ------------------------------------------------------------ lines

    def _hello(self) -> str:
        name = self.script.candidate_first_name
        return f"Hello {name}." if name else "Hello."

    def opening(self) -> Line:
        s = self.script
        captured = "recorded and transcribed" if s.recording else "transcribed"
        count = f"{self.total} question" + ("" if self.total == 1 else "s")
        text = (
            f"{self._hello()} I'm an AI interviewer, and I'll be interviewing you for the "
            f"{s.role} role at {s.company}. This conversation is {captured}, and a person "
            f"at {s.company} makes the hiring decision. It takes about {s.duration_min} "
            f"minutes, with {count}. Take your time with each answer. When you've "
            "finished, pause, and I'll move on. Are you ready to begin?"
        )
        return Line(text=text, kind="intro")

    def _ask(self, lead: str) -> Line:
        question = self.script.questions[self.index]
        prefix = "Here is the last question." if self.index == self.total - 1 else ""
        if self.index == 0:
            prefix = "Here is the first question."
        elif not prefix:
            prefix = "Next question."
        text = " ".join(part for part in (lead, prefix, question.text) if part)
        return Line(text=text, kind="question", question_id=question.id)

    def _closing(self, lead: str, reason: str) -> Line:
        self.stage = Stage.CLOSING
        self.end_reason = reason
        name = self.script.candidate_first_name
        thanks = f"Thank you for your time, {name}." if name else "Thank you for your time."
        text = (
            f"{lead} {thanks} The team at {self.script.company} will review the interview "
            "and contact you about next steps. You can close this window now."
        )
        return Line(text=text, kind="closing", final=True)

    def _ack(self) -> str:
        ack = ACKNOWLEDGEMENTS[self._acks % len(ACKNOWLEDGEMENTS)]
        self._acks += 1
        return ack

    # ------------------------------------------------------------ events

    def on_candidate_turn(self, clock_s: float) -> tuple[CandidateTurn, Line | None]:
        """The candidate finished speaking: what that was, and what to say next.

        Returns no line once the interview is closing (their words are still kept).
        """
        if self.finished:
            return CandidateTurn(kind="answer", question_id=self.current_question_id), None
        if self.stage is Stage.INTRO:
            turn = CandidateTurn(kind="reply", question_id=None)
            self.stage = Stage.QUESTIONS
            self.index = 0
            return turn, self._ask("Thank you.")
        turn = CandidateTurn(kind="answer", question_id=self.current_question_id)
        if self.index >= self.total - 1:
            return turn, self._closing("Thank you, that was the last question.", "finished")
        if clock_s >= self.soft_cap_s:
            return turn, self._closing(
                "Thank you. We've reached the time for this interview, so I'll stop here.",
                "time_cap",
            )
        self.index += 1
        return turn, self._ask(self._ack())

    def repeat(self) -> Line | None:
        """The candidate asked to hear the question again."""
        if self.stage is Stage.INTRO:
            return Line(text="Of course. Are you ready to begin?", kind="repeat")
        if self.stage is Stage.QUESTIONS and self.current_question_id is not None:
            question = self.script.questions[self.index]
            return Line(text=f"Of course. {question.text}", kind="repeat", question_id=question.id)
        return None

    def out_of_time(self) -> Line | None:
        """The hard cap was reached: close now, mid-answer if need be."""
        if self.finished:
            return None
        return self._closing("We're out of time, so I'll stop here.", "hard_time_cap")

    def ended_by_candidate(self) -> Line | None:
        """The candidate pressed "End interview" and confirmed."""
        if self.finished:
            return None
        return self._closing("Okay, we'll end the interview here.", "ended_by_candidate")

    def mark_ended(self) -> None:
        self.stage = Stage.ENDED
