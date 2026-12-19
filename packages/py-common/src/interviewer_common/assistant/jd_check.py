"""Word-list check of a job description for biased wording (decisions.md D28).

It runs without AI, instantly, on every keystroke if the website wants. When AI is
set up, the draft also returns findings that need context; this list is the floor.
Findings are warnings only: the recruiter decides what to change.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from importlib import resources

import yaml
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class JdTermCategory(StrEnum):
    AGE = "age"
    GENDER = "gender"
    LANGUAGE_ORIGIN = "language_origin"
    DISABILITY_HEALTH = "disability_health"
    FAMILY_STATUS = "family_status"
    APPEARANCE = "appearance"
    PERSONALITY = "personality"


class JdTerm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    category: JdTermCategory
    phrases: list[str] = Field(min_length=1)
    why: str
    suggestion: str


class JdFinding(BaseModel):
    """One place in the job description worth a second look."""

    model_config = ConfigDict(extra="forbid")

    term_id: str
    category: JdTermCategory
    text: str
    """The words as they appear in the job description."""
    start: int
    end: int
    why: str
    suggestion: str


@dataclass(frozen=True)
class _Compiled:
    term: JdTerm
    pattern: re.Pattern[str]


def _phrase_pattern(phrase: str) -> str:
    words = [re.escape(w) for w in re.split(r"[\s-]+", phrase.strip()) if w]
    # Whole words only: "young" must not match "younger". A space in the phrase
    # also matches a hyphen, and a final "s" is allowed for plurals.
    return r"(?<![\w])" + r"[\s-]+".join(words) + r"s?(?![\w])"


@cache
def jd_terms() -> tuple[_Compiled, ...]:
    raw = yaml.safe_load(
        resources.files("interviewer_common.assistant")
        .joinpath("data/jd_terms.yaml")
        .read_text(encoding="utf-8")
    )
    terms = TypeAdapter(list[JdTerm]).validate_python(raw)
    ids = [t.id for t in terms]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate id in jd_terms.yaml")
    compiled = []
    for term in terms:
        # Longest phrases first, so "young and dynamic" wins over "young".
        alternatives = sorted(term.phrases, key=len, reverse=True)
        pattern = "|".join(_phrase_pattern(p) for p in alternatives)
        compiled.append(_Compiled(term, re.compile(pattern, re.IGNORECASE)))
    return tuple(compiled)


def check_jd(text: str) -> list[JdFinding]:
    """Every match, in reading order. Overlapping matches keep the earliest, longest one."""
    found: list[JdFinding] = []
    for item in jd_terms():
        for match in item.pattern.finditer(text):
            found.append(
                JdFinding(
                    term_id=item.term.id,
                    category=item.term.category,
                    text=match.group(0),
                    start=match.start(),
                    end=match.end(),
                    why=item.term.why,
                    suggestion=item.term.suggestion,
                )
            )
    found.sort(key=lambda f: (f.start, -(f.end - f.start)))
    out: list[JdFinding] = []
    for finding in found:
        if out and finding.start < out[-1].end:
            continue
        out.append(finding)
    return out
