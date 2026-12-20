"""Whether to follow up on an answer, and with what (Phase 5a, decisions.md Q22).

The director asks a ``Decider`` after each answer. Today that is ``RulesDecider``: no
language model, only word checks on what the candidate has said for the question so far
(D65, D66). A follow-up is one of the question's prepared probes from the plan, chosen
because the answer seems to lack exactly what that probe asks for: a concrete example,
the candidate's own part, a result, reasons, or trade-offs. A Claude-based decider can
implement the same interface later; the director doesn't change.

Rules are crude on purpose and easy to read: they will sometimes follow up on a complete
answer or let a thin one pass. Plain Python, so it can be tested directly.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from interviewer_common.evaluation.answers import (  # noqa: F401 (re-exported for the director)
    SHORT_ANSWER_WORDS,
    AnswerCheck,
    check_answer,
)
from interviewer_common.voice import ScriptProbe, ScriptQuestion

FOLLOW_UP_TYPES = (
    "specificity",
    "ownership",
    "outcome",
    "reasoning",
    "trade_off",
    "follow_through",
)
"""Probe types used as follow-ups; ``clarify`` and ``scaffold`` serve other moments."""


@dataclass(frozen=True)
class FollowUpAsk:
    """Everything a decider may look at after an answer."""

    question: ScriptQuestion
    answer: str
    """All the candidate has said for this question so far (follow-up answers included)."""
    used: tuple[int, ...]
    """Indexes of the question's probes already asked."""
    allowed: bool
    """False when the limit is reached or there's no time (the director decides that)."""


class Decider(Protocol):
    def follow_up(self, ask: FollowUpAsk) -> int | None:
        """The index of the probe to ask next, or None to move on."""
        ...


class RulesDecider:
    """Follow up only when the answer lacks what a prepared probe asks for (D66)."""

    def follow_up(self, ask: FollowUpAsk) -> int | None:
        if not ask.allowed:
            return None
        gaps = check_answer(ask.answer).missing()
        for i, probe in enumerate(ask.question.probes):
            if i in ask.used or probe.type not in FOLLOW_UP_TYPES:
                continue
            if probe.type in gaps:
                return i
        return None


def scaffold_probe(question: ScriptQuestion) -> ScriptProbe | None:
    """The question's prepared nudge for "I don't know", if it has one."""
    return next((p for p in question.probes if p.type == "scaffold"), None)
