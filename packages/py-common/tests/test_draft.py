"""Draft checks and plan fingerprints (decisions.md Q15: D8, D10)."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from interviewer_common.library import build_plan_from_template
from interviewer_common.plan import (
    InterviewPlan,
    Severity,
    blank_draft,
    check_draft,
    parse_draft,
    plan_sha256,
    warning_key,
)
from interviewer_common.plan.draft import format_path


def template() -> dict[str, Any]:
    return build_plan_from_template("backend_engineer_sde2").model_dump(mode="json")


@pytest.mark.parametrize(
    ("loc", "expected"),
    [
        (("questions", 0, "text"), "questions[0].text"),
        (("competencies", 2, "anchors", "meets"), "competencies[2].anchors.meets"),
        (("role",), "role"),
        ((), ""),
    ],
)
def test_format_path(loc: tuple[int | str, ...], expected: str) -> None:
    assert format_path(loc) == expected


def test_valid_draft_gets_every_check() -> None:
    report = check_draft(template())
    assert report.ok and report.issues == []


def test_shape_problems_become_located_issues() -> None:
    draft = template()
    draft["questions"][1]["text"] = "Short"
    draft["competencies"][0]["weigth"] = 10
    del draft["competencies"][1]["job_relatedness"]
    report = check_draft(draft)
    assert not report.ok
    assert {(i.code, i.path) for i in report.issues} == {
        ("invalid_value", "questions[1].text"),
        ("unknown_field", "competencies[0].weigth"),
        ("missing_field", "competencies[1].job_relatedness"),
    }
    assert all(i.severity is Severity.ERROR for i in report.issues)


def test_non_object_draft() -> None:
    plan, issues = parse_draft(["not", "a", "plan"])
    assert plan is None and issues[0].path == ""


def test_blank_draft_lists_what_is_missing() -> None:
    draft = blank_draft(title="Data Analyst", family="campus_fresher", level="fresher")
    report = check_draft(draft)
    assert {i.path for i in report.issues} == {"competencies", "questions"}


def test_anchor_issue_paths_use_field_names() -> None:
    draft = template()
    draft["competencies"][0]["anchors"]["meets"] = "Gives an excellent answer to the question."
    report = check_draft(draft)
    assert ("vague_anchor", "competencies[0].anchors.meets") in {
        (i.code, i.path) for i in report.issues
    }


def test_fingerprint_ignores_key_order_and_filled_defaults() -> None:
    plan = InterviewPlan.model_validate(template())
    reordered = dict(reversed(list(template().items())))
    trimmed = copy.deepcopy(template())
    del trimmed["settings"]  # the default settings are filled back in
    assert plan_sha256(plan) == plan_sha256(InterviewPlan.model_validate(reordered))
    assert plan_sha256(plan) == plan_sha256(InterviewPlan.model_validate(trimmed))
    changed = template()
    changed["role"]["duration_min"] = 30
    assert plan_sha256(plan) != plan_sha256(InterviewPlan.model_validate(changed))


def test_warning_key() -> None:
    draft = template()
    draft["questions"][0]["text"] = (
        "Tell me about a technology you know really well and have used a lot in production "
        "at work, such as a database or a framework or a queue, and explain how it works."
    )
    warnings = [i for i in check_draft(draft).issues if i.severity is Severity.WARNING]
    assert [warning_key(i) for i in warnings] == ["too_long@questions[0].text"]
