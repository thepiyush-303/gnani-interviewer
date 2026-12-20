"""Checks for draft plans, and the fingerprint of a published plan (decisions.md Q15).

A draft is saved while the recruiter types (D10 autosave), so it is often not a
valid ``InterviewPlan`` yet: a question may still be empty, or no competency may
exist. ``check_draft`` never raises. Shape problems become ``Issue`` objects with
the same path format as the cross-field checks (``questions[0].text``), so the
editor can put every problem next to its field. Only a shape-valid draft gets the
cross-field checks and the linter.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import ValidationError

from interviewer_common.plan.issues import Issue, Severity, ValidationReport
from interviewer_common.plan.models import InterviewPlan, InterviewSettings, Scheduling
from interviewer_common.plan.validate import validate_plan

_CODES = {
    "missing": "missing_field",
    "extra_forbidden": "unknown_field",
}


def format_path(loc: tuple[int | str, ...]) -> str:
    """``("questions", 0, "text")`` -> ``questions[0].text``."""
    out = ""
    for part in loc:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}" if out else str(part)
    return out


def shape_issues(error: ValidationError) -> list[Issue]:
    issues = []
    for err in error.errors(include_url=False):
        issues.append(
            Issue(
                code=_CODES.get(err["type"], "invalid_value"),
                severity=Severity.ERROR,
                path=format_path(tuple(err["loc"])),
                message=err["msg"],
            )
        )
    return issues


def parse_draft(data: Any) -> tuple[InterviewPlan | None, list[Issue]]:
    """Return the plan if the draft has a valid shape, else the shape issues."""
    if not isinstance(data, dict):
        return None, [
            Issue(
                code="invalid_value",
                severity=Severity.ERROR,
                path="",
                message="The plan must be a JSON object.",
            )
        ]
    try:
        return InterviewPlan.model_validate(data), []
    except ValidationError as exc:
        return None, shape_issues(exc)


def check_draft(data: Any) -> ValidationReport:
    """Shape issues if the draft can't be parsed; otherwise every plan check."""
    plan, issues = parse_draft(data)
    if plan is None:
        return ValidationReport.from_issues(issues)
    return ValidationReport.from_issues(validate_plan(plan))


_ITEM_SECTIONS = ("competencies", "questions", "screening")


def canonical_plan(plan: InterviewPlan) -> dict[str, Any]:
    """The plan as JSON-compatible data, with every default filled in.

    An empty ``ai`` field (added in Phase 1b) and ``settings.proctoring`` at its default
    (added for the demo track, D71) are left out, so plans published before they existed
    keep the same fingerprint.
    """
    data = plan.model_dump(mode="json")
    if data["settings"].get("proctoring") is True:
        data["settings"].pop("proctoring")
    for section in _ITEM_SECTIONS:
        for item in data[section]:
            if item.get("ai") is None:
                item.pop("ai", None)
    return data


def plan_sha256(plan: InterviewPlan) -> str:
    """Stable fingerprint: sorted keys, no whitespace. Equal plans give equal hashes."""
    encoded = json.dumps(
        canonical_plan(plan), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def warning_key(issue: Issue) -> str:
    """How a warning is acknowledged before publishing (D8): ``code@path``."""
    return f"{issue.code}@{issue.path}"


def blank_draft(
    *, title: str, family: str, level: str, duration_min: int = 25, location: str | None = None
) -> dict[str, Any]:
    """A new plan with no competencies or questions yet ("start from blank").

    Not a valid ``InterviewPlan`` (it needs at least one of each); the checker
    lists what is missing.
    """
    return {
        "schema_version": 1,
        "role": {
            "title": title,
            "family": family,
            "level": level,
            "location": location,
            "languages": ["en-IN"],
            "duration_min": duration_min,
        },
        "competencies": [],
        "questions": [],
        "resume_slots": [],
        "screening": [],
        # Defaults come from the models, so the editor never has to guess them.
        "settings": InterviewSettings().model_dump(mode="json"),
        "scheduling": Scheduling().model_dump(mode="json"),
        "consent_profile": InterviewPlan.model_fields["consent_profile"].default,
    }
