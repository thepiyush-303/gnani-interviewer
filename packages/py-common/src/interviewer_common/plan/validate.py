"""Cross-field validation of an Interview Plan (decisions.md Q1 to Q4).

``validate_plan`` returns every problem it finds instead of stopping at the
first, so the recruiter UI and the AI assistant can fix them together.
Errors block publishing; warnings need an acknowledgement.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable

from interviewer_common.consent.profiles import PROFILES
from interviewer_common.plan.issues import Issue, Severity, ValidationReport
from interviewer_common.plan.lint import lint_text, word_count
from interviewer_common.plan.models import (
    FAMILY_LEVELS,
    AiOrigin,
    InterviewPlan,
    InterviewSettings,
)

INTRO_S = 120
WARMUP_S = 60
CANDIDATE_QA_S = 180
CLOSE_S = 60

MAX_MUST_PASS = 2
RECOMMENDED_COMPETENCIES = (3, 5)
MAX_RESUME_SHARE = 0.25
MIN_DURATION_FOR_TWO_RESUME_SLOTS_MIN = 35
MIN_ANCHOR_WORDS = 8

# Banned as competencies (decisions.md Q2 rule 4). Names are checked against the
# full list; definitions only against the unambiguous phrases, so a definition
# that says "never the emotion in their voice" does not trip the check.
_BANNED_NAME = re.compile(
    r"\b(personality|culture fit|cultural fit|charisma|likeab|enthusiasm|energy|presence|"
    r"confidence|attitude|emotion|emotional|vibe|gut feel)",
    re.IGNORECASE,
)
_BANNED_DEFINITION = re.compile(
    r"\b(personality|culture fit|cultural fit|charisma|likeab|gut feel)", re.IGNORECASE
)
_LANGUAGE_SKILL = re.compile(
    r"\b(accent|fluency|fluent|pronunciation|native speaker|spoken english)\b", re.IGNORECASE
)
_VAGUE_ANCHOR = re.compile(
    r"\b(excellent|great|good|strong|poor|weak|outstanding|amazing|bad)\b", re.IGNORECASE
)


def overhead_seconds(plan: InterviewPlan) -> int:
    return settings_overhead_seconds(plan.settings)


def settings_overhead_seconds(s: InterviewSettings) -> int:
    """Fixed segments: intro, close, and warm-up and candidate questions when enabled."""
    return (
        INTRO_S
        + CLOSE_S
        + (WARMUP_S if s.warmup else 0)
        + (CANDIDATE_QA_S if s.candidate_qa else 0)
    )


def _issue(code: str, severity: Severity, path: str, message: str) -> Issue:
    return Issue(code=code, severity=severity, path=path, message=message)


def _duplicates(values: Iterable[str]) -> list[str]:
    return sorted(v for v, n in Counter(values).items() if n > 1)


def validate_plan(plan: InterviewPlan) -> list[Issue]:
    issues: list[Issue] = []
    issues += _check_role(plan)
    issues += _check_competencies(plan)
    issues += _check_ids(plan)
    issues += _check_references(plan)
    issues += _check_coverage(plan)
    issues += _check_time(plan)
    issues += _check_resume_slots(plan)
    issues += _check_text(plan)
    issues += _check_ai_review(plan)
    if plan.consent_profile not in PROFILES:
        issues.append(
            _issue(
                "unknown_consent_profile",
                Severity.ERROR,
                "consent_profile",
                f"Unknown consent profile '{plan.consent_profile}'.",
            )
        )
    return issues


def validate_report(plan: InterviewPlan) -> ValidationReport:
    return ValidationReport.from_issues(validate_plan(plan))


def _check_role(plan: InterviewPlan) -> list[Issue]:
    role = plan.role
    if role.level not in FAMILY_LEVELS[role.family]:
        allowed = ", ".join(sorted(FAMILY_LEVELS[role.family]))
        return [
            _issue(
                "level_family_mismatch",
                Severity.ERROR,
                "role.level",
                f"Level '{role.level}' does not belong to family '{role.family}' "
                f"(allowed: {allowed}).",
            )
        ]
    return []


def _check_competencies(plan: InterviewPlan) -> list[Issue]:
    issues: list[Issue] = []
    comps = plan.competencies

    total = sum(c.weight for c in comps)
    if total != 100:
        issues.append(
            _issue(
                "weights_sum",
                Severity.ERROR,
                "competencies",
                f"Competency weights sum to {total}; they must sum to 100.",
            )
        )

    must_pass = [c.id for c in comps if c.must_pass]
    if len(must_pass) > MAX_MUST_PASS:
        issues.append(
            _issue(
                "too_many_must_pass",
                Severity.ERROR,
                "competencies",
                f"{len(must_pass)} must-pass competencies; at most {MAX_MUST_PASS}.",
            )
        )

    low, high = RECOMMENDED_COMPETENCIES
    if not low <= len(comps) <= high:
        issues.append(
            _issue(
                "competency_count",
                Severity.WARNING,
                "competencies",
                f"{len(comps)} competencies; {low} to {high} is recommended for "
                "a 20 to 30 minute interview.",
            )
        )

    for i, comp in enumerate(comps):
        path = f"competencies[{i}]"
        name_hit = _BANNED_NAME.search(comp.name) or _BANNED_DEFINITION.search(comp.definition)
        language_hit = _LANGUAGE_SKILL.search(comp.name) or _LANGUAGE_SKILL.search(comp.definition)
        if name_hit:
            issues.append(
                _issue(
                    "banned_competency",
                    Severity.ERROR,
                    path,
                    f"'{name_hit.group(0)}' is not a job-related, observable "
                    "competency (personality, culture fit and emotion are banned).",
                )
            )
        if language_hit and not comp.language_skill:
            issues.append(
                _issue(
                    "banned_competency",
                    Severity.ERROR,
                    path,
                    f"'{language_hit.group(0)}' must not be scored unless this is "
                    "an explicit language-skill competency (set language_skill).",
                )
            )
        if comp.language_skill:
            issues.append(
                _issue(
                    "language_skill_high_risk",
                    Severity.WARNING,
                    path,
                    "Language-skill competencies carry high bias risk; every "
                    "score requires human review.",
                )
            )

        polarities = {s.positive for s in comp.signals}
        if polarities != {True, False}:
            issues.append(
                _issue(
                    "signals_one_sided",
                    Severity.WARNING,
                    f"{path}.signals",
                    "Add both positive (+) and negative (-) signals.",
                )
            )

        levels = comp.anchors.as_levels()
        if len(set(levels.values())) < len(levels):
            issues.append(
                _issue(
                    "anchors_identical",
                    Severity.WARNING,
                    f"{path}.anchors",
                    "Two or more anchor levels have the same text.",
                )
            )
        # Paths use the field names (``anchors.below_bar``) so the editor can put the
        # issue next to the right box, the same way shape errors are located.
        for field, text in comp.anchors.model_dump().items():
            if word_count(text) < MIN_ANCHOR_WORDS:
                issues.append(
                    _issue(
                        "anchor_too_short",
                        Severity.WARNING,
                        f"{path}.anchors.{field}",
                        "Anchor is too short to describe observable behaviour.",
                    )
                )
            vague = _VAGUE_ANCHOR.search(text)
            if vague:
                issues.append(
                    _issue(
                        "vague_anchor",
                        Severity.WARNING,
                        f"{path}.anchors.{field}",
                        f"'{vague.group(0)}' is an adjective, not behaviour. "
                        "Describe what the candidate says or does.",
                    )
                )
    return issues


def _check_ids(plan: InterviewPlan) -> list[Issue]:
    issues: list[Issue] = []
    for dup in _duplicates(c.id for c in plan.competencies):
        issues.append(
            _issue(
                "duplicate_id",
                Severity.ERROR,
                "competencies",
                f"Competency id '{dup}' is used more than once.",
            )
        )
    flow_ids = (
        [q.id for q in plan.questions]
        + [r.id for r in plan.resume_slots]
        + [s.id for s in plan.screening]
    )
    for dup in _duplicates(flow_ids):
        issues.append(
            _issue(
                "duplicate_id",
                Severity.ERROR,
                "questions",
                f"Id '{dup}' is used by more than one question, slot or screening item.",
            )
        )
    for dup in _duplicates(s.id for c in plan.competencies for s in c.signals):
        issues.append(
            _issue(
                "duplicate_signal_id",
                Severity.ERROR,
                "competencies",
                f"Signal id '{dup}' is used more than once.",
            )
        )
    return issues


def _check_references(plan: InterviewPlan) -> list[Issue]:
    issues: list[Issue] = []
    comps = {c.id: c for c in plan.competencies}
    question_ids = {q.id for q in plan.questions}

    for i, q in enumerate(plan.questions):
        path = f"questions[{i}]"
        known_signals: set[str] = set()
        for cid in q.competency_ids:
            if cid not in comps:
                issues.append(
                    _issue(
                        "unknown_competency",
                        Severity.ERROR,
                        f"{path}.competency_ids",
                        f"Question references unknown competency '{cid}'.",
                    )
                )
            else:
                known_signals |= {s.id for s in comps[cid].signals}
        for sig in q.expected_signals:
            if sig not in known_signals:
                issues.append(
                    _issue(
                        "unknown_signal",
                        Severity.ERROR,
                        f"{path}.expected_signals",
                        f"Signal '{sig}' does not belong to this question's competencies.",
                    )
                )
        if q.must_cover and not q.expected_signals:
            issues.append(
                _issue(
                    "no_expected_signals",
                    Severity.WARNING,
                    path,
                    "Must-cover question has no expected signals, so the "
                    "interviewer can't tell when it has enough evidence.",
                )
            )

    for i, slot in enumerate(plan.resume_slots):
        path = f"resume_slots[{i}]"
        if slot.competency_id not in comps:
            issues.append(
                _issue(
                    "unknown_competency",
                    Severity.ERROR,
                    f"{path}.competency_id",
                    f"Résumé slot references unknown competency '{slot.competency_id}'.",
                )
            )
        if slot.fallback_question_id not in question_ids:
            issues.append(
                _issue(
                    "missing_fallback_question",
                    Severity.ERROR,
                    f"{path}.fallback_question_id",
                    f"Fallback question '{slot.fallback_question_id}' is not in the plan.",
                )
            )
        else:
            fallback = next(q for q in plan.questions if q.id == slot.fallback_question_id)
            if fallback.competency_ids[0] != slot.competency_id:
                issues.append(
                    _issue(
                        "fallback_competency_mismatch",
                        Severity.ERROR,
                        f"{path}.fallback_question_id",
                        "The fallback question must assess the slot's competency "
                        "as its primary competency.",
                    )
                )
    return issues


def _check_coverage(plan: InterviewPlan) -> list[Issue]:
    covered = {cid for q in plan.questions if q.must_cover for cid in q.competency_ids}
    covered |= {slot.competency_id for slot in plan.resume_slots}
    return [
        _issue(
            "no_must_cover_question",
            Severity.ERROR,
            f"competencies[{i}]",
            f"Competency '{c.id}' has no must-cover question, so it may never be assessed.",
        )
        for i, c in enumerate(plan.competencies)
        if c.id not in covered
    ]


def _check_time(plan: InterviewPlan) -> list[Issue]:
    issues: list[Issue] = []
    budget = plan.role.duration_min * 60
    overhead = overhead_seconds(plan)
    slots = sum(s.time_alloc_s for s in plan.resume_slots)
    fallback_ids = {s.fallback_question_id for s in plan.resume_slots}
    # A fallback question is asked *instead of* its slot, never in addition.
    core = [q for q in plan.questions if q.id not in fallback_ids]
    must = sum(q.time_alloc_s for q in core if q.must_cover)
    everything = sum(q.time_alloc_s for q in core)

    required = overhead + must + slots
    if required > budget:
        issues.append(
            _issue(
                "time_budget_exceeded",
                Severity.ERROR,
                "role.duration_min",
                f"Must-cover questions, résumé slots and fixed segments need "
                f"{required // 60} min {required % 60} s; the interview is "
                f"{plan.role.duration_min} min.",
            )
        )
    elif overhead + everything + slots > budget:
        issues.append(
            _issue(
                "optional_questions_may_be_skipped",
                Severity.WARNING,
                "questions",
                "Not every optional question fits; the interviewer will skip "
                "some when time runs short.",
            )
        )
    return issues


def _check_resume_slots(plan: InterviewPlan) -> list[Issue]:
    issues: list[Issue] = []
    if not plan.resume_slots:
        return issues
    if (
        len(plan.resume_slots) > 1
        and plan.role.duration_min < MIN_DURATION_FOR_TWO_RESUME_SLOTS_MIN
    ):
        issues.append(
            _issue(
                "too_many_resume_slots",
                Severity.WARNING,
                "resume_slots",
                f"More than one résumé slot is recommended only for interviews of "
                f"{MIN_DURATION_FOR_TWO_RESUME_SLOTS_MIN}+ minutes.",
            )
        )
    fallback_ids = {s.fallback_question_id for s in plan.resume_slots}
    slot_time = sum(s.time_alloc_s for s in plan.resume_slots)
    question_time = slot_time + sum(
        q.time_alloc_s for q in plan.questions if q.id not in fallback_ids
    )
    if question_time and slot_time / question_time > MAX_RESUME_SHARE:
        issues.append(
            _issue(
                "resume_share_high",
                Severity.WARNING,
                "resume_slots",
                f"Résumé questions take {slot_time / question_time:.0%} of question "
                f"time; keep it at or below {MAX_RESUME_SHARE:.0%} so candidates "
                "stay comparable.",
            )
        )
    return issues


def _check_text(plan: InterviewPlan) -> list[Issue]:
    issues: list[Issue] = []
    for i, q in enumerate(plan.questions):
        issues += lint_text(q.text, f"questions[{i}].text")
        for j, variant in enumerate(q.variants):
            issues += lint_text(variant, f"questions[{i}].variants[{j}]")
        for j, probe in enumerate(q.probes):
            issues += lint_text(probe.text, f"questions[{i}].probes[{j}].text")
    for i, s in enumerate(plan.screening):
        issues += lint_text(s.text, f"screening[{i}].text")
    return issues


def _check_ai_review(plan: InterviewPlan) -> list[Issue]:
    """One warning per AI-written item nobody has marked reviewed yet (D27)."""
    items: list[tuple[str, int, AiOrigin | None]] = [
        *(("competencies", i, c.ai) for i, c in enumerate(plan.competencies)),
        *(("questions", i, q.ai) for i, q in enumerate(plan.questions)),
        *(("screening", i, s.ai) for i, s in enumerate(plan.screening)),
    ]
    return [
        _issue(
            "ai_item_unreviewed",
            Severity.WARNING,
            f"{section}[{i}]",
            "Written by the AI assistant and not reviewed yet. Read it, then mark it reviewed.",
        )
        for section, i, ai in items
        if ai is not None and not ai.reviewed
    ]
