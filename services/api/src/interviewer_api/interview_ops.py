"""Creating, saving, publishing and closing interviews (decisions.md Q15).

All functions run inside a tenant transaction (row-level security) and raise
``HTTPException`` with a ``{"code", "message", ...}`` body that the website shows.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from interviewer_api.models import AuditLog, Interview, InterviewVersion
from interviewer_common.plan import (
    InterviewPlan,
    Severity,
    ValidationReport,
    canonical_plan,
    check_draft,
    parse_draft,
    plan_sha256,
    validate_report,
    warning_key,
)
from interviewer_common.plan.models import RoleFamily, RoleLevel

MAX_DRAFT_BYTES = 256_000
DRAFT_AUDIT_WINDOW = dt.timedelta(minutes=15)  # D10


def api_error(status: int, code: str, message: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


def _plan_size(plan: Any) -> int:
    return len(json.dumps(plan, ensure_ascii=False).encode("utf-8"))


def _role_columns(plan: Any) -> dict[str, str]:
    """Keep the list-view columns in step with the plan's role, when it has valid values."""
    role = plan.get("role") if isinstance(plan, dict) else None
    if not isinstance(role, dict):
        return {}
    out: dict[str, str] = {}
    title = role.get("title")
    if isinstance(title, str) and title.strip():
        out["title"] = title.strip()[:120]
    if role.get("family") in {f.value for f in RoleFamily}:
        out["role_family"] = role["family"]
    if role.get("level") in {lv.value for lv in RoleLevel}:
        out["level"] = role["level"]
    return out


def draft_fingerprint(plan: Any) -> str | None:
    parsed, _ = parse_draft(plan)
    return plan_sha256(parsed) if parsed is not None else None


async def load_interview(
    session: AsyncSession, interview_id: uuid.UUID, *, for_update: bool = False
) -> Interview:
    query = select(Interview).where(Interview.id == interview_id)
    if for_update:
        query = query.with_for_update()
    interview = await session.scalar(query)
    if interview is None:  # another company's interview is invisible, so also 404
        raise api_error(404, "not_found", "Interview not found.")
    return interview


async def current_version(session: AsyncSession, interview: Interview) -> InterviewVersion | None:
    if interview.current_version_id is None:
        return None
    return await session.get(InterviewVersion, interview.current_version_id)


def has_unpublished_changes(interview: Interview, version: InterviewVersion | None) -> bool:
    return version is None or interview.draft_sha256 != version.plan_sha256


async def create_interview(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    plan: dict[str, Any],
    department: str | None,
    job_description: str | None,
) -> Interview:
    role = plan["role"]
    interview = Interview(
        org_id=org_id,
        title=role["title"],
        role_family=role["family"],
        level=role["level"],
        status="draft",
        draft_plan=plan,
        draft_sha256=draft_fingerprint(plan),
        department=department,
        job_description=job_description,
        created_by=user_id,
        updated_by=user_id,
    )
    session.add(interview)
    await session.flush()
    return interview


async def save_draft(
    session: AsyncSession,
    interview: Interview,
    *,
    user_id: uuid.UUID,
    revision: int,
    plan: dict[str, Any],
    department: str | None,
    job_description: str | None,
) -> ValidationReport:
    """Autosave (D10). ``interview`` must be loaded FOR UPDATE."""
    if interview.status == "closed":
        raise api_error(409, "closed", "This interview is closed and can't be edited.")
    if revision != interview.draft_revision:
        raise api_error(
            409,
            "stale_revision",
            "Someone else changed this interview. Reload to see their changes.",
            revision=interview.draft_revision,
        )
    if _plan_size(plan) > MAX_DRAFT_BYTES:
        raise api_error(413, "too_large", "The plan is too large to save.")
    for column, value in _role_columns(plan).items():
        setattr(interview, column, value)
    interview.draft_plan = plan
    interview.draft_sha256 = draft_fingerprint(plan)
    interview.department = department
    interview.job_description = job_description
    interview.draft_revision += 1
    interview.updated_by = user_id
    await session.flush()
    return check_draft(plan)


async def should_audit_draft_edit(
    session: AsyncSession, *, org_id: uuid.UUID, user_id: uuid.UUID, interview_id: uuid.UUID
) -> bool:
    """One 'draft edited' audit entry per person per interview per 15 minutes (D10)."""
    recent = await session.scalar(
        select(AuditLog.id)
        .where(
            AuditLog.org_id == org_id,
            AuditLog.actor_id == str(user_id),
            AuditLog.action == "interview.draft_edited",
            AuditLog.target_id == str(interview_id),
            AuditLog.created_at > func.now() - DRAFT_AUDIT_WINDOW,
        )
        .limit(1)
    )
    return recent is None


async def publish_draft(
    session: AsyncSession,
    interview: Interview,
    *,
    user_id: uuid.UUID,
    revision: int,
    acknowledged: set[str],
) -> tuple[InterviewVersion, list[str]]:
    """Freeze the draft as the next version (D8, D9, D15 b). Load ``interview`` FOR UPDATE.

    Returns the new version and the warning keys that were acknowledged.
    """
    if interview.status == "closed":
        raise api_error(409, "closed", "This interview is closed.")
    if revision != interview.draft_revision:
        raise api_error(
            409,
            "stale_revision",
            "The plan changed since you checked it. Review the latest version first.",
            revision=interview.draft_revision,
        )
    plan, _ = parse_draft(interview.draft_plan)
    report = validate_report(plan) if plan is not None else check_draft(interview.draft_plan)
    if plan is None or not report.ok:
        raise api_error(
            422,
            "plan_has_errors",
            "Fix every error before publishing.",
            report=report.model_dump(mode="json"),
        )
    warnings = sorted({warning_key(i) for i in report.issues if i.severity is Severity.WARNING})
    missing = [w for w in warnings if w not in acknowledged]
    if missing:
        raise api_error(
            422,
            "warnings_not_acknowledged",
            "Tick every warning to confirm you've reviewed it.",
            missing=missing,
            report=report.model_dump(mode="json"),
        )
    sha = plan_sha256(plan)
    latest = await current_version(session, interview)
    if latest is not None and latest.plan_sha256 == sha:
        raise api_error(
            409,
            "no_changes",
            f"Nothing changed since version {latest.version_no}.",
            version_no=latest.version_no,
        )
    last_no = await session.scalar(
        select(func.max(InterviewVersion.version_no)).where(
            InterviewVersion.interview_id == interview.id
        )
    )
    version = InterviewVersion(
        org_id=interview.org_id,
        interview_id=interview.id,
        version_no=(last_no or 0) + 1,
        plan=canonical_plan(plan),
        plan_schema_version=plan.schema_version,
        plan_sha256=sha,
        created_by=user_id,
        job_description=interview.job_description,
        acknowledged_warnings=warnings,
    )
    session.add(version)
    await session.flush()
    interview.current_version_id = version.id
    interview.status = "published"
    interview.draft_sha256 = sha
    interview.updated_by = user_id
    await session.flush()
    return version, warnings


async def close_interview(
    session: AsyncSession, interview: Interview, *, user_id: uuid.UUID
) -> None:
    """Final in Phase 1a (T7). Only published interviews can be closed (D15 c)."""
    if interview.status != "published":
        raise api_error(409, "not_published", "Only published interviews can be closed.")
    interview.status = "closed"
    interview.closed_at = func.now()
    interview.updated_by = user_id
    await session.flush()
    await session.refresh(interview, ["closed_at"])  # set by the database


def frozen_plan(version: InterviewVersion) -> InterviewPlan:
    return InterviewPlan.model_validate(version.plan)
