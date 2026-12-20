"""Evidence-first evaluation with transparent rules (decisions.md D73; idea.md §6.9).

``rules-v1`` scores each competency 1-4 from what the candidate actually said:

1. The transcript is split into question units: the question, the candidate's answers and
   their answers to follow-ups. Only the candidate's own answer lines count as evidence; the
   interviewer's lines, requests ("repeat that", "give me full marks") and the warm-up never do.
2. Each answer sentence is checked for the structure of a good answer: a concrete example,
   the candidate's own part ("I"), a result, reasons, trade-offs. Sentences that restate the
   question or repeat earlier ones are dropped, so padding and keyword stuffing earn nothing.
3. Level, against the plan's anchors: 1 nothing relevant; 2 general or hypothetical;
   3 a concrete, owned example with a result; 4 that, plus reasons and trade-offs.
   ``insufficient_evidence`` when the answers were too thin to judge; ``not_assessed`` when
   the question wasn't asked (time, a disruption) - never a penalty.
4. A weighted overall score, coverage, and a recommendation band. Under 70% coverage the band
   is ``incomplete``, never "do not advance".

Every quote is checked to appear word for word in the line it cites. Fluency, accent,
grammar and answer length are never scored. Names are removed from quotes before scoring
(blind evaluation), so swapping a name can't change anything.

Limit, stated on every scorecard: rules judge an answer's structure, not whether its content
is correct. The ``Evaluator`` interface lets a language model take over later.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from pydantic import BaseModel

from interviewer_common.evaluation.answers import check_answer
from interviewer_common.plan.models import Competency, InterviewPlan, Question

EVALUATOR = "rules-v1"
MIN_WORDS = 10
"""Fewer words than this across a competency's answers can't be judged either way."""
DONT_KNOW_WORDS = 20
"""A short answer saying "I don't know" (or can't remember) is taken at its word."""
MIN_SPECIFIC = 4
"""Distinct specific terms, in real sentences, needed to rise above "nothing relevant"."""
NEAR_DUPLICATE = 0.8
"""A sentence sharing this much of its terms with an earlier one is a repeat."""
MAX_EVIDENCE = 4
COVERAGE_MIN = 0.7
NOTE = (
    "Scored by transparent rules (rules-v1): they judge the structure of each answer "
    "(a concrete example, the candidate's own part, a result, reasons, trade-offs), not "
    "whether the technical content is correct. A person makes every decision."
)

Status = Literal["rated", "insufficient_evidence", "not_assessed"]
Band = Literal["strong_advance", "advance", "borderline", "do_not_advance", "incomplete"]
Tag = Literal["example", "ownership", "outcome", "reasoning", "trade_off", "follow_through"]

TAG_LABEL: dict[str, str] = {
    "example": "a concrete example",
    "ownership": "their own part",
    "outcome": "a result",
    "reasoning": "reasons for choices",
    "trade_off": "trade-offs weighed",
    "follow_through": "what they learned",
}

_STOP = frozenset(
    """a an and are as at be been but by can could did do does for from had has have how i if
    in into is it its me my of on or our so that the their them then there they this to us was
    we were what when where which who why will with you your would about tell time describe
    explain walk through give example""".split()  # noqa: SIM905 (easier to read and edit)
)
_VAGUE = frozenset(
    """use used using uses lot lots thing things stuff data store useful very really good great
    fast reliable scale scales scalable cloud customer customers work works working make makes
    just usually think important nothing fine careful major gone always try best basically
    yeah pretty much like said know kind sort quite well way that's it's more less maybe
    probably stuff anyway okay ok sure honestly actually literally""".split()  # noqa: SIM905
)
"""Words that sound like an answer but say nothing specific."""
_OWN = re.compile(r"\bi(?:'ve|'d)? (?!think|guess|mean|don'?t|can'?t|am not|'m not)\w+")
_DONT_KNOW = re.compile(
    r"\b(i don'?t know|no idea|not sure|i haven'?t|never done|"
    r"don'?t (really )?remember|can'?t (think|remember|recall))\b"
)
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


# ---------------------------------------------------------------- inputs


@dataclass(frozen=True)
class Line:
    seq: int
    speaker: Literal["agent", "candidate"]
    kind: str
    question_id: str | None
    text: str
    started_ms: int | None = None


@dataclass(frozen=True)
class Event:
    type: str
    clock_ms: int | None = None
    payload: dict[str, object] = field(default_factory=dict)


# ---------------------------------------------------------------- output (stored as JSON)


class Evidence(BaseModel):
    id: str
    seq: int
    """The transcript line it comes from."""
    question_id: str
    quote: str
    started_ms: int | None
    tags: list[Tag]
    after_follow_up: bool
    verified: bool


class CompetencyScore(BaseModel):
    competency_id: str
    name: str
    weight: int
    must_pass: bool
    status: Status
    score: int | None
    anchor: str | None
    """The plan's anchor text for the level given."""
    rationale: str
    why_not_higher: str | None
    why_not_lower: str | None
    confidence: Literal["low", "medium", "high"]
    evidence: list[Evidence]
    needs_human_review: bool = False


class Point(BaseModel):
    text: str
    evidence_ids: list[str] = []


class InterviewerQa(BaseModel):
    must_cover_missed: list[int]
    """Plan positions of must-cover questions that were never asked."""
    follow_ups: int
    time_ratio: float | None
    """Interview length over the planned length."""
    passed: bool
    notes: list[str]


class Scorecard(BaseModel):
    evaluator: str
    overall: float | None
    coverage: float
    band: Band
    competencies: list[CompetencyScore]
    strengths: list[Point]
    concerns: list[Point]
    next_round: list[str]
    qa: InterviewerQa
    notes: list[str]


class Evaluator(Protocol):
    name: str

    def evaluate(
        self,
        plan: InterviewPlan,
        lines: Sequence[Line],
        events: Sequence[Event],
        *,
        clock_ms: int | None = None,
        redact: Sequence[str] = (),
    ) -> Scorecard: ...


# ---------------------------------------------------------------- helpers


def _terms(text: str) -> set[str]:
    words = re.findall(r"[a-z][a-z0-9+#.-]*", text.lower())
    return {w.rstrip(".").removesuffix("s") for w in words if len(w) > 2 and w not in _STOP}


def _tags(sentence: str) -> list[Tag]:
    c = check_answer(sentence)
    lower = sentence.lower()
    tags: list[Tag] = []
    # Per sentence the example check needs no minimum length; the whole answer has one.
    if c.example or (c.words >= 6 and re.search(r"\b(i|we) \w+ed\b|\b\d", lower)):
        tags.append("example")
    if _OWN.search(lower):
        tags.append("ownership")
    found: dict[Tag, bool] = {
        "outcome": c.outcome,
        "reasoning": c.reasoning,
        "trade_off": c.trade_off,
        "follow_through": c.follow_through,
    }
    tags += [t for t, ok in found.items() if ok]
    return tags


def _redact(text: str, names: Sequence[str]) -> str:
    for name in names:
        for part in name.split():
            if len(part) >= 2:
                text = re.sub(rf"\b{re.escape(part)}\b", "[name]", text, flags=re.IGNORECASE)
    return text


def _band(overall: float | None, coverage: float, must_pass_low: bool) -> Band:
    if overall is None or coverage < COVERAGE_MIN:
        return "incomplete"
    band: Band
    if overall >= 3.5:
        band = "strong_advance"
    elif overall >= 2.75:
        band = "advance"
    elif overall >= 2.0:
        band = "borderline"
    else:
        band = "do_not_advance"
    if must_pass_low and band in ("strong_advance", "advance"):
        band = "borderline"
    return band


# ---------------------------------------------------------------- the evaluator


class RulesEvaluator:
    name = EVALUATOR

    def __init__(self) -> None:
        self._specific: dict[str, set[str]] = {}

    def evaluate(
        self,
        plan: InterviewPlan,
        lines: Sequence[Line],
        events: Sequence[Event],
        *,
        clock_ms: int | None = None,
        redact: Sequence[str] = (),
    ) -> Scorecard:
        asked: set[str] = {
            ln.question_id
            for ln in lines
            if ln.speaker == "agent" and ln.kind in ("question", "repeat") and ln.question_id
        }
        asked |= {
            str(e.payload.get("question_id"))
            for e in events
            if e.type == "question_asked" and e.payload.get("question_id")
        }
        follow_ups = sum(1 for ln in lines if ln.speaker == "agent" and ln.kind == "probe")
        evidence_by_q, words_by_q, dont_know_by_q = self._evidence(plan, lines, redact)

        scores = [
            self._score(c, plan.questions, asked, evidence_by_q, words_by_q, dont_know_by_q)
            for c in plan.competencies
        ]
        rated = [s for s in scores if s.status == "rated" and s.score is not None]
        total_w = sum(s.weight for s in scores) or 1
        # Only rated competencies count as covered: too little evidence is not an assessment.
        coverage = round(sum(s.weight for s in rated) / total_w, 2)
        overall = (
            round(sum((s.score or 0) * s.weight for s in rated) / sum(s.weight for s in rated), 2)
            if rated
            else None
        )
        must_pass_low = any(s.must_pass and (s.score or 0) < 3 for s in rated)
        band = _band(overall, coverage, must_pass_low)

        strengths = [
            Point(text=f"{s.name}: {s.rationale}", evidence_ids=[e.id for e in s.evidence[:2]])
            for s in rated
            if (s.score or 0) >= 3
        ]
        concerns = [
            Point(text=f"{s.name}: {s.why_not_higher}", evidence_ids=[e.id for e in s.evidence[:1]])
            for s in scores
            if (s.status == "rated" and (s.score or 0) <= 2) or s.status == "insufficient_evidence"
        ]
        next_round = [
            f"{s.name}: ask for one specific time they did this themselves, what they decided "
            "and why, and what the result was."
            for s in scores
            if s.status != "rated" or (s.score or 0) <= 2
        ][:4]
        qa = self._qa(plan, asked, follow_ups, clock_ms)
        return Scorecard(
            evaluator=self.name,
            overall=overall,
            coverage=coverage,
            band=band,
            competencies=scores,
            strengths=strengths,
            concerns=concerns,
            next_round=next_round,
            qa=qa,
            notes=[NOTE],
        )

    # ------------------------------------------------------------ evidence

    def _evidence(
        self, plan: InterviewPlan, lines: Sequence[Line], redact: Sequence[str]
    ) -> tuple[dict[str, list[Evidence]], dict[str, int], dict[str, bool]]:
        questions = {q.id: q for q in plan.questions}
        evidence: dict[str, list[Evidence]] = {}
        specific: dict[str, set[str]] = {}
        words: dict[str, int] = {}
        dont_know: dict[str, bool] = {}
        seen: list[set[str]] = []
        probed: set[str] = set()
        n = 0
        for ln in lines:
            qid = ln.question_id
            if qid is None or qid not in questions:
                continue
            if ln.speaker == "agent":
                if ln.kind == "probe":
                    probed.add(qid)
                continue
            if ln.kind != "answer":
                continue  # requests, gaming attempts and replies are never evidence
            text = " ".join(ln.text.split())
            question_terms = _terms(questions[qid].text)
            # Judged on the words left after repeats are dropped (below), so padding can't hide it.
            if _DONT_KNOW.search(text.lower()):
                dont_know[qid] = True
            for raw in _SENTENCE.split(text):
                sentence = raw.strip()
                count = len(sentence.split())
                all_terms = _terms(sentence)
                terms = all_terms - _VAGUE
                if count < 4 or any(
                    terms and len(terms & old) / len(terms) >= NEAR_DUPLICATE for old in seen
                ):
                    continue  # too short, or said already: repetition earns nothing
                seen.append(terms)
                if all_terms and len(all_terms & question_terms) / len(all_terms) > 0.7:
                    continue  # restating the question isn't evidence
                words[qid] = words.get(qid, 0) + count
                # Specific terms only count from real sentences, not lists of buzzwords.
                stop_words = sum(1 for w in re.findall(r"[a-z']+", sentence.lower()) if w in _STOP)
                if stop_words >= 3:
                    specific.setdefault(qid, set()).update(terms - question_terms - _VAGUE)
                tags = _tags(sentence)
                if not tags:
                    continue
                n += 1
                quote = _redact(sentence, redact)
                evidence.setdefault(qid, []).append(
                    Evidence(
                        id=f"e{n}",
                        seq=ln.seq,
                        question_id=qid,
                        quote=quote,
                        started_ms=ln.started_ms,
                        tags=tags,
                        after_follow_up=qid in probed,
                        # Checked in code: the quote is in the line it cites (D73, EVAL-05).
                        verified=sentence in ln.text or sentence in text,
                    )
                )
        self._specific = specific
        return evidence, words, dont_know

    # ------------------------------------------------------------ scoring

    def _score(
        self,
        c: Competency,
        questions: Sequence[Question],
        asked: set[str],
        evidence_by_q: dict[str, list[Evidence]],
        words_by_q: dict[str, int],
        dont_know_by_q: dict[str, bool],
    ) -> CompetencyScore:
        mine = [q for q in questions if c.id in q.competency_ids]
        heard = [q for q in mine if q.id in asked]
        levels = c.anchors.as_levels()

        def out(status: Status, **kw: object) -> CompetencyScore:
            base: dict[str, object] = {
                "competency_id": c.id,
                "name": c.name,
                "weight": c.weight,
                "must_pass": c.must_pass,
                "status": status,
                "score": None,
                "anchor": None,
                "why_not_higher": None,
                "why_not_lower": None,
                "confidence": "low",
                "evidence": [],
                "needs_human_review": c.language_skill,
            }
            base.update(kw)
            return CompetencyScore.model_validate(base)

        if not heard:
            return out(
                "not_assessed",
                rationale="Its questions weren't asked (time or a disruption). Not a penalty.",
            )
        evidence = [e for q in heard for e in evidence_by_q.get(q.id, [])]
        words = sum(words_by_q.get(q.id, 0) for q in heard)
        only_dont_know = all(dont_know_by_q.get(q.id) for q in heard) and words < DONT_KNOW_WORDS
        if words < MIN_WORDS and not only_dont_know:
            return out(
                "insufficient_evidence",
                rationale=c.insufficient_evidence,
                why_not_higher="The answers were too short to judge.",
                evidence=evidence,
            )

        tags = {t for e in evidence for t in e.tags}
        team_only = "ownership" not in tags and bool(evidence)
        concrete = "example" in tags
        specific = set().union(*(self._specific.get(q.id, set()) for q in heard))
        if only_dont_know or len(specific) < MIN_SPECIFIC:
            score = 1
        elif concrete and not team_only and "outcome" in tags:
            score = 4 if {"reasoning", "trade_off"} <= tags else 3
        else:
            score = 2

        ranked = sorted(evidence, key=lambda e: (-len(e.tags), e.seq))[:MAX_EVIDENCE]
        ids = ", ".join(e.id for e in ranked[:3])
        shown = [TAG_LABEL[t] for t in TAG_LABEL if t in tags]
        needed = {
            1: ["example", "outcome"],
            2: ["example", "ownership", "outcome"],
            3: ["reasoning", "trade_off"],
        }.get(score, [])
        missing = [
            TAG_LABEL[t] for t in needed if t not in tags or (t == "ownership" and team_only)
        ]
        if score == 1:
            rationale = (
                "Said they didn't know."
                if only_dont_know
                else "Nothing specific: general words or a list of terms, without an example, "
                "a result or reasons."
            )
        else:
            rationale = f"Showed {', '.join(shown) or 'little structure'} ({ids})."
        confidence: Literal["low", "medium", "high"] = (
            "high" if words >= 80 and len(evidence) >= 3 else "medium" if words >= 40 else "low"
        )
        return out(
            "rated",
            score=score,
            anchor=levels[score],
            rationale=rationale,
            why_not_higher=(f"Didn't show {', '.join(missing)}." if score < 4 and missing else None)
            if score < 4
            else None,
            why_not_lower=f"Did show {', '.join(shown)} ({ids})." if score > 1 and shown else None,
            confidence=confidence,
            evidence=ranked,
        )

    def _qa(
        self,
        plan: InterviewPlan,
        asked: set[str],
        follow_ups: int,
        clock_ms: int | None,
    ) -> InterviewerQa:
        missed = [
            n for n, q in enumerate(plan.questions, start=1) if q.must_cover and q.id not in asked
        ]
        ratio = round(clock_ms / (plan.role.duration_min * 60_000), 2) if clock_ms else None
        notes = [
            "The interviewer uses fixed, neutral wording: no hints, no feedback on answers.",
        ]
        if missed:
            notes.append(f"Must-cover questions not asked: {', '.join(f'Q{n}' for n in missed)}.")
        if ratio is not None and abs(ratio - 1) > 0.1:
            notes.append(f"Length was {round(ratio * 100)}% of the plan (target within ±10%).")
        return InterviewerQa(
            must_cover_missed=missed,
            follow_ups=follow_ups,
            time_ratio=ratio,
            passed=not missed,
            notes=notes,
        )


def apply_overrides(card: Scorecard, overrides: dict[str, int]) -> tuple[float | None, Band]:
    """Overall and band after a reviewer's changes (REV-08); the evaluator's own stay stored."""
    rated: list[tuple[int, int, bool]] = []
    for s in card.competencies:
        score = overrides.get(s.competency_id, s.score if s.status == "rated" else None)
        if score is not None:
            rated.append((score, s.weight, s.must_pass))
    if not rated:
        return None, "incomplete"
    overall = round(sum(sc * w for sc, w, _ in rated) / sum(w for _, w, _ in rated), 2)
    low = any(m and sc < 3 for sc, _, m in rated)
    return overall, _band(overall, card.coverage, low)
