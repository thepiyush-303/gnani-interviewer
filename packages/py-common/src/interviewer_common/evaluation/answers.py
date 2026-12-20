"""What an answer contains, judged from its words alone (Phase 5a D66; demo track D73).

Shared by the interview director (whether to follow up) and the rules evaluator (how to
score). Word checks, no language model: they find the *structure* of an answer (a concrete
example, the candidate's own part, a result, reasons, trade-offs), not whether it is right.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

SHORT_ANSWER_WORDS = 15
"""An answer shorter than this hasn't given a concrete example, whatever it says."""


def _any(patterns: tuple[str, ...]) -> re.Pattern[str]:
    return re.compile("|".join(rf"(?:{p})" for p in patterns))


_EXAMPLE = _any(
    (
        r"\b\d",
        r"\b(last|this|previous|that) (year|month|week|quarter|sprint|summer|winter|job|"
        r"role|team|company)\b",
        r"\b(once|recently|yesterday|one time|at the time|back then)\b",
        r"\b(for example|for instance|e\.?g\.?|such as)\b",
        r"\b(at|in) my (last|previous|current|first|old) "
        r"(job|role|team|company|project|internship)\b",
        r"\bwhen i (was|worked|joined|led|built|ran)\b",
        r"\bi (\w+ed|built|wrote|led|ran|made|took|found|chose|set|did|had|was|went|got|saw|"
        r"gave|kept|broke|fixed|began|brought|caught|drove|held|knew|lost|paid|sent|spent|"
        r"taught|thought|told|understood|won)\b",
    )
)
_FIRST_PERSON = _any((r"\b(i|my|me|myself|i'm|i've|i'd|i'll|mine)\b",))
_TEAM = _any((r"\b(we|our|us|ours|we're|we've|we'd|the team)\b",))
_OUTCOME = _any(
    (
        r"\bresult(s|ed)?\b",
        r"\b(reduc|improv|increas|decreas|sav|cut|lower|rais|doubl|halv|grew|grow)\w*\b",
        r"\b(faster|slower|cheaper|fewer|more reliable|less)\b",
        r"%|\bpercent\b",
        r"\b(so that|which (meant|led|helped)|led to|in the end|eventually|finally|as a result)\b",
        r"\b(outcome|impact|success|successful|shipped|launched|resolved|fixed|delivered)\b",
    )
)
_REASONING = _any(
    (
        r"\b(because|since|therefore|hence|reason|why)\b",
        r"\b(decided|chose|choose|picked|opted|preferred)\b",
        r"\b(so that|in order to|that's why|which is why|the idea was|the goal was)\b",
    )
)
_TRADE_OFF = _any(
    (
        r"\b(but|however|instead|although|though|whereas|versus|vs)\b",
        r"\btrade ?-?offs?\b",
        r"\b(downside|drawback|cost|risk|on the other hand|alternative|compared)\b",
    )
)
_FOLLOW_THROUGH = _any(
    (
        r"\b(learn(ed|t)?|lesson|next time|since then|afterwards|going forward)\b",
        r"\b(would do differently|changed how|now we|now i)\b",
    )
)


@dataclass(frozen=True)
class AnswerCheck:
    """What an answer seems to contain, judged from its words alone."""

    words: int
    example: bool
    ownership: bool
    outcome: bool
    reasoning: bool
    trade_off: bool
    follow_through: bool

    def missing(self) -> set[str]:
        """Probe types this answer seems to lack."""
        gaps: set[str] = set()
        if not self.example:
            gaps.add("specificity")
        if not self.ownership:
            gaps.add("ownership")
        if not self.outcome:
            gaps.add("outcome")
        if not self.reasoning:
            gaps.add("reasoning")
        if not self.trade_off:
            gaps.add("trade_off")
        if not self.follow_through:
            gaps.add("follow_through")
        return gaps


def check_answer(text: str) -> AnswerCheck:
    lower = " ".join(text.lower().split())
    count = len(re.findall(r"[a-z0-9']+", lower))
    team_only = bool(_TEAM.search(lower)) and not _FIRST_PERSON.search(lower)
    return AnswerCheck(
        words=count,
        example=count >= SHORT_ANSWER_WORDS and bool(_EXAMPLE.search(lower)),
        # Ownership is only in doubt when the candidate speaks for a group and never for
        # themselves ("we did..., we decided..."); D66.
        ownership=not team_only,
        outcome=bool(_OUTCOME.search(lower)),
        reasoning=bool(_REASONING.search(lower)),
        trade_off=bool(_TRADE_OFF.search(lower)),
        follow_through=bool(_FOLLOW_THROUGH.search(lower)),
    )
