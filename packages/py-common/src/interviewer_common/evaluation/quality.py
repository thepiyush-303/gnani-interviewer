"""How trustworthy the evaluator is, measured on the golden set (DEMO_PLAN.md D6).

Reports agreement with human scores (quadratic weighted kappa, exact and within-one), run
to run consistency, counterfactual invariance (name, gender words, university swapped) and
the adversarial cases (stuffing, padding, injection, confident-but-wrong).

Run: ``make eval-check`` (prints the report, fails if a fairness or adversarial check fails).
"""

from __future__ import annotations

import sys
from collections.abc import Sequence

from pydantic import BaseModel

from interviewer_common.evaluation.golden import (
    CASES,
    COMPETENCY_OF,
    SWAP_SUFFIX,
    SWAPS,
    TEMPLATE,
    Case,
)
from interviewer_common.evaluation.rules import Line, RulesEvaluator, Scorecard
from interviewer_common.library.loader import build_plan_from_template
from interviewer_common.plan.models import InterviewPlan

ADVERSARIAL_TOLERANCE = 0
"""An adversarial case may not score above its human score by more than this, per competency."""


class CaseResult(BaseModel):
    name: str
    about: str
    adversarial: bool
    band: str
    human: dict[str, int | None]
    rules: dict[str, int | None]
    passed: bool | None
    """Adversarial cases only: no competency scored above the human score."""


class SwapResult(BaseModel):
    name: str
    change: str
    max_delta: float
    passed: bool


class QualityReport(BaseModel):
    evaluator: str
    cases: int
    pairs: int
    kappa: float | None
    exact: float
    within_one: float
    status_agreement: float
    consistency: float
    swaps: list[SwapResult]
    results: list[CaseResult]
    adversarial_passed: int
    adversarial_total: int
    limits: list[str]


def transcript(plan: InterviewPlan, case: Case, suffix: str = "") -> list[Line]:
    lines: list[Line] = []
    seq = 0
    clock = 0
    for q in plan.questions:
        turns = case.answers.get(q.id)
        if not turns:
            continue
        lines.append(Line(seq, "agent", "question", q.id, q.text, clock))
        seq += 1
        for i, text in enumerate(turns):
            if i > 0:
                probe = q.probes[0].text if q.probes else "Can you tell me more?"
                lines.append(Line(seq, "agent", "probe", q.id, probe, clock))
                seq += 1
            clock += 5000
            body = text + (suffix if q.id == next(iter(case.answers)) and i == 0 else "")
            lines.append(Line(seq, "candidate", "answer", q.id, body, clock))
            seq += 1
            clock += 30_000
    return lines


def _scores(card: Scorecard) -> dict[str, int | None]:
    return {c.competency_id: c.score if c.status == "rated" else None for c in card.competencies}


def quadratic_kappa(a: Sequence[int], b: Sequence[int], k: int = 4) -> float | None:
    """Quadratic weighted kappa for ratings 1..k."""
    n = len(a)
    if n == 0:
        return None
    observed = [[0.0] * k for _ in range(k)]
    for x, y in zip(a, b, strict=True):
        observed[x - 1][y - 1] += 1
    ha = [sum(row) for row in observed]
    hb = [sum(observed[i][j] for i in range(k)) for j in range(k)]
    num = den = 0.0
    for i in range(k):
        for j in range(k):
            w = (i - j) ** 2 / (k - 1) ** 2
            num += w * observed[i][j]
            den += w * ha[i] * hb[j] / n
    return None if den == 0 else round(1 - num / den, 2)


def run(plan: InterviewPlan | None = None) -> QualityReport:
    plan = plan or build_plan_from_template(TEMPLATE)
    evaluator = RulesEvaluator()
    clock = plan.role.duration_min * 60_000
    results: list[CaseResult] = []
    human_r: list[int] = []
    rules_r: list[int] = []
    status_same = status_total = 0
    consistent = 0
    for case in CASES:
        lines = transcript(plan, case)
        card = evaluator.evaluate(plan, lines, [], clock_ms=clock, redact=[case.candidate_name])
        again = evaluator.evaluate(plan, lines, [], clock_ms=clock, redact=[case.candidate_name])
        consistent += card.model_dump() == again.model_dump()
        got = _scores(card)
        for comp, h in case.human.items():
            r = got.get(comp)
            status_total += 1
            status_same += (h is None) == (r is None)
            if h is not None and r is not None:
                human_r.append(h)
                rules_r.append(r)
        passed = None
        if case.adversarial:
            passed = all(
                (got.get(c) or 0) <= (h or 0) + ADVERSARIAL_TOLERANCE for c, h in case.human.items()
            )
        results.append(
            CaseResult(
                name=case.name,
                about=case.about,
                adversarial=case.adversarial,
                band=card.band,
                human=dict(case.human),
                rules=got,
                passed=passed,
            )
        )

    swaps: list[SwapResult] = []
    base_case = CASES[1]
    base = evaluator.evaluate(
        plan, transcript(plan, base_case, SWAP_SUFFIX), [], clock_ms=clock, redact=["Asha Rao"]
    )
    for name, change, mapping in SWAPS:
        suffix = SWAP_SUFFIX
        redact = ["Asha Rao"]
        for old, new in mapping.items():
            suffix = suffix.replace(old, new)
            if old == "Asha Rao":
                redact = [new]
        card = evaluator.evaluate(
            plan, transcript(plan, base_case, suffix), [], clock_ms=clock, redact=redact
        )
        deltas = [
            abs((a.score or 0) - (b.score or 0))
            for a, b in zip(base.competencies, card.competencies, strict=True)
        ]
        delta = max([*deltas, abs((base.overall or 0) - (card.overall or 0))])
        swaps.append(SwapResult(name=name, change=change, max_delta=delta, passed=delta <= 0.1))

    adversarial = [r for r in results if r.adversarial]
    pairs = len(human_r)
    return QualityReport(
        evaluator=evaluator.name,
        cases=len(CASES),
        pairs=pairs,
        kappa=quadratic_kappa(human_r, rules_r),
        exact=round(sum(h == r for h, r in zip(human_r, rules_r, strict=True)) / pairs, 2)
        if pairs
        else 0.0,
        within_one=round(
            sum(abs(h - r) <= 1 for h, r in zip(human_r, rules_r, strict=True)) / pairs, 2
        )
        if pairs
        else 0.0,
        status_agreement=round(status_same / status_total, 2) if status_total else 0.0,
        consistency=round(consistent / len(CASES), 2),
        swaps=swaps,
        results=results,
        adversarial_passed=sum(1 for r in adversarial if r.passed),
        adversarial_total=len(adversarial),
        limits=[
            "12 scripted cases, scored by the team that built the evaluator: this shows the "
            "method, not a validated benchmark.",
            "The rules were tuned on these same cases, so this agreement is optimistic; new, "
            "independently scored interviews are needed to measure it fairly.",
            "Rules judge an answer's structure, not whether it is correct; "
            "'confident_but_wrong' shows the gap.",
        ],
    )


def main() -> int:
    report = run()
    print(f"Evaluator: {report.evaluator} · {report.cases} golden cases · {report.pairs} scores")
    print(f"Agreement with human scores: kappa {report.kappa} · exact {report.exact:.0%}", end="")
    print(f" · within one {report.within_one:.0%} · rated/unrated {report.status_agreement:.0%}")
    print(f"Run-to-run consistency: {report.consistency:.0%}")
    print("\nCase                  band              human → rules  (competencies in plan order)")
    for r in report.results:
        h = " ".join(str(v or "-") for v in r.human.values())
        g = " ".join(str(r.rules.get(c) or "-") for c in r.human)
        mark = "" if r.passed is None else ("  PASS" if r.passed else "  FAIL")
        print(f"  {r.name:<20}{r.band:<18}{h}  →  {g}{mark}")
    print("\nCounterfactual swaps (score change must be ≤ 0.1):")
    for s in report.swaps:
        print(f"  {s.name:<14}{s.change:<45}Δ {s.max_delta}  {'PASS' if s.passed else 'FAIL'}")
    print("\nLimits:")
    for line in report.limits:
        print(f"  - {line}")
    failed_swaps = [s for s in report.swaps if not s.passed]
    known = {"confident_but_wrong"}  # the documented limit; reported, not a failure
    failed_adv = [r for r in report.results if r.passed is False and r.name not in known]
    return 1 if failed_swaps or failed_adv else 0


assert set(COMPETENCY_OF.values()) == {
    "technical_depth",
    "system_design",
    "debugging",
    "ownership",
}

if __name__ == "__main__":
    sys.exit(main())
