"""One case per validation rule (decisions.md Q1 to Q4)."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import pytest

from interviewer_common.library import build_plan_from_template
from interviewer_common.plan import InterviewPlan, Severity, validate_plan, validate_report

Mutator = Callable[[dict[str, Any]], None]


def base_plan_dict() -> dict[str, Any]:
    return build_plan_from_template("backend_engineer_sde2").model_dump(mode="json")


def comp(d: dict[str, Any], comp_id: str) -> dict[str, Any]:
    return next(c for c in d["competencies"] if c["id"] == comp_id)


def question(d: dict[str, Any], q_id: str) -> dict[str, Any]:
    return next(q for q in d["questions"] if q["id"] == q_id)


def codes(plan: InterviewPlan) -> dict[str, Severity]:
    return {i.code: i.severity for i in validate_plan(plan)}


def test_base_plan_is_clean() -> None:
    plan = InterviewPlan.model_validate(base_plan_dict())
    assert validate_plan(plan) == []
    assert validate_report(plan).ok


def _set(path: list[str | int], value: Any) -> Mutator:
    def mutate(d: dict[str, Any]) -> None:
        target: Any = d
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value

    return mutate


def _weights_off(d: dict[str, Any]) -> None:
    d["competencies"][0]["weight"] += 5


def _three_must_pass(d: dict[str, Any]) -> None:
    for c in d["competencies"][:3]:
        c["must_pass"] = True


def _two_competencies(d: dict[str, Any]) -> None:
    keep = {"technical_depth", "ownership"}
    d["competencies"] = [c for c in d["competencies"] if c["id"] in keep]
    for c in d["competencies"]:
        c["weight"] = 50
    d["questions"] = [q for q in d["questions"] if q["competency_ids"][0] in keep]


def _debugging_not_covered(d: dict[str, Any]) -> None:
    question(d, "db_hardest_bug")["must_cover"] = False


def _unknown_competency(d: dict[str, Any]) -> None:
    question(d, "db_hardest_bug")["competency_ids"] = ["does_not_exist"]


def _unknown_signal(d: dict[str, Any]) -> None:
    question(d, "db_hardest_bug")["expected_signals"].append("ZZ+1")


def _duplicate_question_id(d: dict[str, Any]) -> None:
    d["questions"].append(copy.deepcopy(d["questions"][0]))
    d["questions"][-1]["must_cover"] = False


def _duplicate_signal_id(d: dict[str, Any]) -> None:
    comp(d, "debugging")["signals"].append(copy.deepcopy(comp(d, "ownership")["signals"][0]))


def _missing_fallback(d: dict[str, Any]) -> None:
    d["resume_slots"] = [
        {
            "id": "resume_td",
            "competency_id": "technical_depth",
            "time_alloc_s": 120,
            "fallback_question_id": "not_in_plan",
        }
    ]


def _fallback_mismatch(d: dict[str, Any]) -> None:
    d["resume_slots"] = [
        {
            "id": "resume_td",
            "competency_id": "technical_depth",
            "time_alloc_s": 240,
            "fallback_question_id": "db_hardest_bug",
        }
    ]


def _banned_name(d: dict[str, Any]) -> None:
    comp(d, "ownership")["name"] = "Culture fit"


def _fluency_without_flag(d: dict[str, Any]) -> None:
    comp(d, "ownership")["definition"] = "Speaks English with fluency during customer calls."


def _language_skill(d: dict[str, Any]) -> None:
    c = comp(d, "ownership")
    c["name"] = "Spoken English comprehensibility"
    c["definition"] = "Can be understood by customers on calls; judged on comprehensibility."
    c["language_skill"] = True


def _vague_anchor(d: dict[str, Any]) -> None:
    comp(d, "ownership")["anchors"]["meets"] = "Gives an excellent answer with lots of detail."


def _short_anchor(d: dict[str, Any]) -> None:
    comp(d, "ownership")["anchors"]["meets"] = "Owns things."


def _identical_anchors(d: dict[str, Any]) -> None:
    anchors = comp(d, "ownership")["anchors"]
    anchors["exceeds"] = anchors["meets"]


def _one_sided_signals(d: dict[str, Any]) -> None:
    comp(d, "debugging")["signals"] = [s for s in comp(d, "debugging")["signals"] if "+" in s["id"]]


def _high_resume_share(d: dict[str, Any]) -> None:
    d["role"]["duration_min"] = 35
    d["resume_slots"] = [
        {
            "id": "resume_td",
            "competency_id": "technical_depth",
            "time_alloc_s": 600,
            "fallback_question_id": "td_tool_internals",
        }
    ]


def _two_resume_slots_short(d: dict[str, Any]) -> None:
    d["resume_slots"] = [
        {
            "id": "resume_td",
            "competency_id": "technical_depth",
            "time_alloc_s": 120,
            "fallback_question_id": "td_tool_internals",
        },
        {
            "id": "resume_ow",
            "competency_id": "ownership",
            "time_alloc_s": 120,
            "fallback_question_id": "ow_something_went_wrong",
        },
    ]


def _protected_question(d: dict[str, Any]) -> None:
    question(d, "db_hardest_bug")["text"] = "How old are you?"


def _optional_question(d: dict[str, Any]) -> None:
    extra = copy.deepcopy(question(d, "db_hardest_bug"))
    extra.update(id="db_extra", must_cover=False)
    d["questions"].append(extra)


def _no_expected_signals(d: dict[str, Any]) -> None:
    question(d, "db_hardest_bug")["expected_signals"] = []


CASES: list[tuple[str, Mutator, str, Severity]] = [
    ("weights must sum to 100", _weights_off, "weights_sum", Severity.ERROR),
    ("at most two must-pass", _three_must_pass, "too_many_must_pass", Severity.ERROR),
    ("3 to 5 competencies recommended", _two_competencies, "competency_count", Severity.WARNING),
    (
        "every competency needs a must-cover question",
        _debugging_not_covered,
        "no_must_cover_question",
        Severity.ERROR,
    ),
    (
        "question references unknown competency",
        _unknown_competency,
        "unknown_competency",
        Severity.ERROR,
    ),
    ("question expects a foreign signal", _unknown_signal, "unknown_signal", Severity.ERROR),
    ("duplicate question id", _duplicate_question_id, "duplicate_id", Severity.ERROR),
    ("duplicate signal id", _duplicate_signal_id, "duplicate_signal_id", Severity.ERROR),
    (
        "résumé slot fallback missing",
        _missing_fallback,
        "missing_fallback_question",
        Severity.ERROR,
    ),
    (
        "résumé fallback assesses another competency",
        _fallback_mismatch,
        "fallback_competency_mismatch",
        Severity.ERROR,
    ),
    (
        "time budget exceeded",
        _set(["role", "duration_min"], 15),
        "time_budget_exceeded",
        Severity.ERROR,
    ),
    ("banned competency name", _banned_name, "banned_competency", Severity.ERROR),
    (
        "fluency without language_skill flag",
        _fluency_without_flag,
        "banned_competency",
        Severity.ERROR,
    ),
    (
        "explicit language skill is high risk",
        _language_skill,
        "language_skill_high_risk",
        Severity.WARNING,
    ),
    (
        "level must belong to family",
        _set(["role", "level"], "support_l1"),
        "level_family_mismatch",
        Severity.ERROR,
    ),
    (
        "unknown consent profile",
        _set(["consent_profile"], "mars_default@1"),
        "unknown_consent_profile",
        Severity.ERROR,
    ),
    ("vague anchor adjective", _vague_anchor, "vague_anchor", Severity.WARNING),
    ("anchor too short", _short_anchor, "anchor_too_short", Severity.WARNING),
    ("identical anchors", _identical_anchors, "anchors_identical", Severity.WARNING),
    ("signals need both polarities", _one_sided_signals, "signals_one_sided", Severity.WARNING),
    ("résumé share above 25%", _high_resume_share, "resume_share_high", Severity.WARNING),
    (
        "two résumé slots in a short interview",
        _two_resume_slots_short,
        "too_many_resume_slots",
        Severity.WARNING,
    ),
    ("protected topic in a question", _protected_question, "protected_topic", Severity.ERROR),
    (
        "optional question may be skipped",
        _optional_question,
        "optional_questions_may_be_skipped",
        Severity.WARNING,
    ),
    (
        "must-cover question without signals",
        _no_expected_signals,
        "no_expected_signals",
        Severity.WARNING,
    ),
]


@pytest.mark.parametrize(("label", "mutate", "code", "severity"), CASES, ids=[c[0] for c in CASES])
def test_rule(label: str, mutate: Mutator, code: str, severity: Severity) -> None:
    d = base_plan_dict()
    mutate(d)
    plan = InterviewPlan.model_validate(d)
    found = codes(plan)
    assert code in found, f"{label}: expected {code}, got {found}"
    assert found[code] is severity


def test_language_skill_flag_suppresses_banned_error() -> None:
    d = base_plan_dict()
    _language_skill(d)
    found = codes(InterviewPlan.model_validate(d))
    assert "banned_competency" not in found


def test_report_ok_only_without_errors() -> None:
    d = base_plan_dict()
    _vague_anchor(d)
    assert validate_report(InterviewPlan.model_validate(d)).ok  # warning only
    _weights_off(d)
    assert not validate_report(InterviewPlan.model_validate(d)).ok


def test_fallback_question_time_is_not_double_counted() -> None:
    d = base_plan_dict()
    d["resume_slots"] = [
        {
            "id": "resume_td",
            "competency_id": "technical_depth",
            "time_alloc_s": 270,
            "fallback_question_id": "td_tool_internals",
        }
    ]
    assert "time_budget_exceeded" not in codes(InterviewPlan.model_validate(d))
