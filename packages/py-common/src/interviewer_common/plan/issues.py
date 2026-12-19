from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class Severity(StrEnum):
    ERROR = "error"
    """Blocks publishing."""
    WARNING = "warning"
    """Allowed after the recruiter acknowledges it."""


class Issue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str
    severity: Severity
    path: str
    """Dotted path into the plan, e.g. ``questions[2].text``."""
    message: str


class ValidationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    """True when there are no errors (warnings are allowed)."""
    issues: list[Issue]

    @classmethod
    def from_issues(cls, issues: list[Issue]) -> ValidationReport:
        return cls(ok=not any(i.severity is Severity.ERROR for i in issues), issues=issues)
