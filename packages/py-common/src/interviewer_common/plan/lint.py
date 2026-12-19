"""Heuristic question linter (decisions.md Q2/Q3, idea.md SET-13).

Keyword rules catch the common, clear-cut problems cheaply and
deterministically. An LLM-based linter is added in Phase 1 on top of this one;
it does not replace it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from interviewer_common.plan.issues import Issue, Severity


@dataclass(frozen=True)
class _Rule:
    category: str
    pattern: re.Pattern[str]
    hint: str


def _rx(*alternatives: str) -> re.Pattern[str]:
    return re.compile("|".join(f"(?:{alt})" for alt in alternatives), re.IGNORECASE)


# Questions that ask about legally protected characteristics (or close proxies).
# Each is an error: such a question can never be published.
PROTECTED_TOPIC_RULES: tuple[_Rule, ...] = (
    _Rule(
        "age",
        _rx(
            r"\bhow old\b",
            r"\byour age\b",
            r"\bdate of birth\b",
            r"\bbirth ?date\b",
            r"\bwhat year were you born\b",
            r"\bwhen were you born\b",
        ),
        "Age is protected. Ask about relevant experience instead.",
    ),
    _Rule(
        "marital_or_family_status",
        _rx(
            r"\bmarri(ed|age)\b",
            r"\bmarital\b",
            r"\bspouse\b",
            r"\bhusband\b",
            r"\bwife\b",
            r"\b(boy|girl)friend\b",
            r"\b(do you have|have you got|any|your|how many) (children|kids)\b",
            r"\bpregnan",
            r"\bfamily plans?\b",
            r"\bplanning (a|to start a) family\b",
            r"\bchildcare\b",
        ),
        "Family and marital status are protected. "
        "Ask about availability for the job's hours instead.",
    ),
    _Rule(
        "religion",
        _rx(
            r"\breligio",
            r"\bchurch\b",
            r"\btemple\b",
            r"\bmosque\b",
            r"\bgurdwara\b",
            r"\bdo you pray\b",
            r"\bwhich god\b",
        ),
        "Religion is protected.",
    ),
    _Rule(
        "caste_or_community",
        _rx(r"\bcastes?\b", r"\bwhich community\b", r"\bsub-?caste\b", r"\bgotra\b"),
        "Caste and community are protected.",
    ),
    _Rule(
        "national_or_ethnic_origin",
        _rx(
            r"\bnationality\b",
            r"\bwhere are you (originally )?from\b",
            r"\bwhere were you born\b",
            r"\bnative place\b",
            r"\bmother tongue\b",
            r"\bethnic",
            r"\byour race\b",
            r"\bcitizen(ship)?\b",
        ),
        "Origin is protected. To check eligibility, ask whether the candidate is "
        "authorised to work where the job is based.",
    ),
    _Rule(
        "health_or_disability",
        _rx(
            r"\bdisabilit(y|ies)\b",
            r"\bare you disabled\b",
            r"\bhandicap",
            r"\bmedical (condition|history)\b",
            r"\bhealth (condition|issues?|problems?)\b",
            r"\billness(es)?\b",
            r"\bmedication\b",
            r"\bmental health\b",
            r"\bsick (days|leave)\b",
        ),
        "Health and disability are protected. Accommodations are handled separately.",
    ),
    _Rule(
        "gender_or_orientation",
        _rx(
            r"\bgender\b",
            r"\bsexual orientation\b",
            r"\btransgender\b",
            r"\bgay\b",
            r"\blesbian\b",
            r"\bare you (a )?(male|female|man|woman)\b",
        ),
        "Gender and sexual orientation are protected.",
    ),
    _Rule(
        "political_opinion",
        _rx(
            r"\bpolitical (party|parties|views?|opinions?|affiliations?|beliefs?)\b",
            r"\bwhich (political )?party\b",
            r"\bwho did you vote\b",
            r"\bdo you vote\b",
        ),
        "Political opinions are protected.",
    ),
    _Rule(
        "union_membership",
        _rx(
            r"\b(trade|labou?r) unions?\b",
            r"\bunion membership\b",
            r"\bmember of a union\b",
            r"\bjoin(ed)? a union\b",
        ),
        "Union membership is protected.",
    ),
)

# Allowed even though they sound close to a protected topic.
ALLOWED_PHRASES = _rx(
    r"\bauthori[sz]ed to work\b",
    r"\bright to work\b",
    r"\bwork permit\b",
    r"\bvisa sponsorship\b",
)

# Jurisdiction-dependent: banned in several US states and cities, common in India.
SALARY_HISTORY = _rx(
    r"\bcurrent (salary|ctc|compensation|pay)\b",
    r"\bsalary history\b",
    r"\b(previous|last) (salary|ctc|compensation)\b",
)

LEADING = _rx(
    r"^\s*(don't|wouldn't|isn't|aren't|won't) you\b",
    r"^\s*surely\b",
    r"\byou would agree\b",
    r"\b(right|correct)\s*\?\s*$",
)

LIST_OR_CODE = _rx(r"```", r"(^|\n)\s*([-*•]|\d+[.)])\s+\S", r"[{};]", r"\b\w+\(\)")

MAX_WORDS = 30


def word_count(text: str) -> int:
    return len(text.split())


def lint_text(text: str, path: str, *, spoken: bool = True) -> list[Issue]:
    """Lint one piece of candidate-facing text.

    ``spoken`` applies the speakability rules (length, single question, no lists
    or code) that matter for text the AI will say aloud.
    """
    issues: list[Issue] = []
    scrubbed = ALLOWED_PHRASES.sub(" ", text)

    for rule in PROTECTED_TOPIC_RULES:
        match = rule.pattern.search(scrubbed)
        if match:
            issues.append(
                Issue(
                    code="protected_topic",
                    severity=Severity.ERROR,
                    path=path,
                    message=f"Mentions a protected topic ({rule.category}: "
                    f"'{match.group(0)}'). {rule.hint}",
                )
            )

    if SALARY_HISTORY.search(text):
        issues.append(
            Issue(
                code="salary_history",
                severity=Severity.WARNING,
                path=path,
                message="Asks about salary history, which is banned in several US jurisdictions. "
                "Ask about expected compensation instead if the role may be outside India.",
            )
        )

    if LEADING.search(text):
        issues.append(
            Issue(
                code="leading_question",
                severity=Severity.WARNING,
                path=path,
                message="Phrasing suggests the expected answer. Ask neutrally.",
            )
        )

    if spoken:
        if text.count("?") > 1:
            issues.append(
                Issue(
                    code="double_barrelled",
                    severity=Severity.WARNING,
                    path=path,
                    message="Contains more than one question. Ask one thing at a time.",
                )
            )
        if word_count(text) > MAX_WORDS:
            issues.append(
                Issue(
                    code="too_long",
                    severity=Severity.WARNING,
                    path=path,
                    message=f"Has {word_count(text)} words; keep spoken questions to "
                    f"{MAX_WORDS} or fewer.",
                )
            )
        if LIST_OR_CODE.search(text):
            issues.append(
                Issue(
                    code="not_speakable",
                    severity=Severity.WARNING,
                    path=path,
                    message="Looks like a list or code, which does not work when read aloud.",
                )
            )

    return issues
