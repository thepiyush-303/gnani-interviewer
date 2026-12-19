"""Interviews: create, autosave, publish, close (decisions.md Q15: D6, D8-D10, D15, T6, T7)."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from interviewer_api.deps import Auth, OrgTx, org_transaction
from interviewer_api.interview_ops import (
    api_error,
    close_interview,
    create_interview,
    current_version,
    has_unpublished_changes,
    load_interview,
    publish_draft,
    save_draft,
    should_audit_draft_edit,
)
from interviewer_api.models import Interview, InterviewVersion, User
from interviewer_api.permissions import Permission
from interviewer_api.security import require_trusted_origin
from interviewer_common.library import LibraryError, build_plan_from_template, load_library
from interviewer_common.plan import InterviewPlan, ValidationReport, blank_draft, check_draft
from interviewer_common.plan.models import FAMILY_LEVELS, RoleFamily, RoleLevel

router = APIRouter(
    prefix="/v1/interviews", tags=["interviews"], dependencies=[Depends(require_trusted_origin)]
)

InterviewStatus = Literal["draft", "published", "closed"]


class ApiErrorDetail(BaseModel):
    code: str
    message: str
    report: ValidationReport | None = None
    missing: list[str] | None = None
    """Warning keys (``code@path``) that still need a tick (D8)."""
    revision: int | None = None
    version_no: int | None = None


class ApiError(BaseModel):
    detail: ApiErrorDetail


ERRORS: dict[int | str, dict[str, Any]] = {
    404: {"model": ApiError},
    409: {"model": ApiError},
    413: {"model": ApiError},
}


class InterviewSummary(BaseModel):
    id: uuid.UUID
    title: str
    role_family: str
    level: str
    department: str | None
    status: InterviewStatus
    current_version_no: int | None
    has_unpublished_changes: bool
    """True when the draft differs from the latest published version (or none exists)."""
    created_at: dt.datetime
    updated_at: dt.datetime


class VersionSummary(BaseModel):
    version_no: int
    published_at: dt.datetime
    published_by: str | None
    plan_sha256: str
    acknowledged_warnings: list[str]


class InterviewDetail(InterviewSummary):
    job_description: str | None
    draft_plan: dict[str, Any]
    """The working copy. Often not a valid plan yet while being edited: see ``report``."""
    draft_revision: int
    report: ValidationReport
    versions: list[VersionSummary]
    can_edit: bool
    created_by: str | None
    updated_by: str | None
    closed_at: dt.datetime | None


class CreateInterviewRequest(BaseModel):
    title: str = Field(min_length=3, max_length=120)
    department: str | None = Field(default=None, max_length=120)
    location: str | None = Field(default=None, max_length=120)
    job_description: str | None = Field(default=None, max_length=20_000)
    template_id: str | None = Field(default=None, max_length=64)
    """Start from a library template; otherwise give family and level for a blank plan."""
    family: RoleFamily | None = None
    level: RoleLevel | None = None
    duration_min: int | None = Field(default=None, ge=10, le=45)

    @model_validator(mode="after")
    def _template_or_role(self) -> CreateInterviewRequest:
        if self.template_id is None:
            if self.family is None or self.level is None:
                raise ValueError("give a template_id, or a family and level for a blank plan")
            if self.level not in FAMILY_LEVELS[self.family]:
                raise ValueError(f"level '{self.level}' does not belong to family '{self.family}'")
        return self


class SaveDraftRequest(BaseModel):
    revision: int = Field(ge=0)
    """The revision this edit is based on; a newer one on the server means a conflict."""
    plan: dict[str, Any]
    department: str | None = Field(default=None, max_length=120)
    job_description: str | None = Field(default=None, max_length=20_000)


class SaveDraftOut(BaseModel):
    revision: int
    report: ValidationReport
    has_unpublished_changes: bool
    updated_at: dt.datetime


class PublishRequest(BaseModel):
    revision: int = Field(ge=0)
    acknowledged_warnings: list[str] = Field(default_factory=list, max_length=200)


class VersionDetail(BaseModel):
    version_no: int
    plan: InterviewPlan
    plan_sha256: str
    published_at: dt.datetime
    published_by: str | None
    acknowledged_warnings: list[str]
    job_description: str | None


# ---------------------------------------------------------------- helpers


def _summary(interview: Interview, version: InterviewVersion | None) -> dict[str, Any]:
    return {
        "id": interview.id,
        "title": interview.title,
        "role_family": interview.role_family,
        "level": interview.level,
        "department": interview.department,
        "status": interview.status,
        "current_version_no": version.version_no if version else None,
        "has_unpublished_changes": has_unpublished_changes(interview, version),
        "created_at": interview.created_at,
        "updated_at": interview.updated_at,
    }


async def _email(session: AsyncSession, user_id: uuid.UUID | None) -> str | None:
    if user_id is None:
        return None
    return await session.scalar(select(User.email).where(User.id == user_id))


async def _detail(tx: OrgTx, interview: Interview) -> InterviewDetail:
    publisher = aliased(User)
    rows = await tx.session.execute(
        select(InterviewVersion, publisher.email)
        .outerjoin(publisher, publisher.id == InterviewVersion.created_by)
        .where(InterviewVersion.interview_id == interview.id)
        .order_by(InterviewVersion.version_no.desc())
    )
    versions = [
        VersionSummary(
            version_no=v.version_no,
            published_at=v.published_at,
            published_by=email,
            plan_sha256=v.plan_sha256,
            acknowledged_warnings=list(v.acknowledged_warnings),
        )
        for v, email in rows
    ]
    version = await current_version(tx.session, interview)
    return InterviewDetail(
        **_summary(interview, version),
        job_description=interview.job_description,
        draft_plan=interview.draft_plan or {},
        draft_revision=interview.draft_revision,
        report=check_draft(interview.draft_plan),
        versions=versions,
        can_edit=tx.can(Permission.INTERVIEWS_WRITE) and interview.status != "closed",
        created_by=await _email(tx.session, interview.created_by),
        updated_by=await _email(tx.session, interview.updated_by),
        closed_at=interview.closed_at,
    )


# ---------------------------------------------------------------- endpoints


@router.get("", response_model=list[InterviewSummary])
async def list_interviews(request: Request, auth: Auth) -> list[InterviewSummary]:
    async with org_transaction(request, auth, Permission.INTERVIEWS_READ) as tx:
        rows = await tx.session.execute(
            select(Interview, InterviewVersion)
            .outerjoin(InterviewVersion, InterviewVersion.id == Interview.current_version_id)
            .order_by(Interview.updated_at.desc())
        )
        return [InterviewSummary(**_summary(i, v)) for i, v in rows]


@router.post("", response_model=InterviewDetail, status_code=201, responses=ERRORS)
async def create(body: CreateInterviewRequest, request: Request, auth: Auth) -> InterviewDetail:
    """From a library template, or blank (family and level only)."""
    if body.template_id is not None:
        if body.template_id not in load_library().templates:
            raise api_error(404, "unknown_template", f"Unknown template '{body.template_id}'.")
        try:
            built = build_plan_from_template(body.template_id, duration_min=body.duration_min)
        except LibraryError as exc:  # pragma: no cover - library integrity is tested
            raise api_error(500, "library_error", str(exc)) from exc
        plan = built.model_dump(mode="json")
        plan["role"]["title"] = body.title.strip()
        plan["role"]["location"] = body.location
    else:
        assert body.family is not None and body.level is not None  # checked by the model
        plan = blank_draft(
            title=body.title.strip(),
            family=body.family.value,
            level=body.level.value,
            duration_min=body.duration_min or 25,
            location=body.location,
        )
    async with org_transaction(request, auth, Permission.INTERVIEWS_WRITE) as tx:
        interview = await create_interview(
            tx.session,
            org_id=tx.org_id,
            user_id=auth.user_id,
            plan=plan,
            department=body.department,
            job_description=body.job_description,
        )
        await tx.audit(
            "interview.created",
            target_type="interview",
            target_id=interview.id,
            metadata={"title": interview.title, "template_id": body.template_id},
        )
        return await _detail(tx, interview)


@router.get("/{interview_id}", response_model=InterviewDetail, responses=ERRORS)
async def get_interview(interview_id: uuid.UUID, request: Request, auth: Auth) -> InterviewDetail:
    async with org_transaction(request, auth, Permission.INTERVIEWS_READ) as tx:
        return await _detail(tx, await load_interview(tx.session, interview_id))


@router.put("/{interview_id}/draft", response_model=SaveDraftOut, responses=ERRORS)
async def save(
    interview_id: uuid.UUID, body: SaveDraftRequest, request: Request, auth: Auth
) -> SaveDraftOut:
    """Autosave (D10). A stale ``revision`` gets 409 instead of overwriting a teammate."""
    async with org_transaction(request, auth, Permission.INTERVIEWS_WRITE) as tx:
        interview = await load_interview(tx.session, interview_id, for_update=True)
        report = await save_draft(
            tx.session,
            interview,
            user_id=auth.user_id,
            revision=body.revision,
            plan=body.plan,
            department=body.department,
            job_description=body.job_description,
        )
        if await should_audit_draft_edit(
            tx.session, org_id=tx.org_id, user_id=auth.user_id, interview_id=interview.id
        ):
            await tx.audit(
                "interview.draft_edited", target_type="interview", target_id=interview.id
            )
        version = await current_version(tx.session, interview)
        return SaveDraftOut(
            revision=interview.draft_revision,
            report=report,
            has_unpublished_changes=has_unpublished_changes(interview, version),
            updated_at=interview.updated_at,
        )


@router.post(
    "/{interview_id}/publish",
    response_model=InterviewDetail,
    responses={**ERRORS, 422: {"model": ApiError}},
)
async def publish(
    interview_id: uuid.UUID, body: PublishRequest, request: Request, auth: Auth
) -> InterviewDetail:
    """Freeze the draft as the next version (D8, D9). Errors block; each warning needs a tick."""
    async with org_transaction(request, auth, Permission.INTERVIEWS_WRITE) as tx:
        interview = await load_interview(tx.session, interview_id, for_update=True)
        version, acknowledged = await publish_draft(
            tx.session,
            interview,
            user_id=auth.user_id,
            revision=body.revision,
            acknowledged=set(body.acknowledged_warnings),
        )
        await tx.audit(
            "interview.published",
            target_type="interview",
            target_id=interview.id,
            metadata={
                "version_no": version.version_no,
                "plan_sha256": version.plan_sha256,
                "acknowledged_warnings": acknowledged,
            },
        )
        return await _detail(tx, interview)


@router.post("/{interview_id}/close", response_model=InterviewDetail, responses=ERRORS)
async def close(interview_id: uuid.UUID, request: Request, auth: Auth) -> InterviewDetail:
    """Final in Phase 1a (T7); only published interviews (D15 c)."""
    async with org_transaction(request, auth, Permission.INTERVIEWS_WRITE) as tx:
        interview = await load_interview(tx.session, interview_id, for_update=True)
        await close_interview(tx.session, interview, user_id=auth.user_id)
        await tx.audit("interview.closed", target_type="interview", target_id=interview.id)
        return await _detail(tx, interview)


@router.get("/{interview_id}/versions/{version_no}", response_model=VersionDetail, responses=ERRORS)
async def get_version(
    interview_id: uuid.UUID, version_no: int, request: Request, auth: Auth
) -> VersionDetail:
    async with org_transaction(request, auth, Permission.INTERVIEWS_READ) as tx:
        version = await tx.session.scalar(
            select(InterviewVersion).where(
                InterviewVersion.interview_id == interview_id,
                InterviewVersion.version_no == version_no,
            )
        )
        if version is None:
            raise api_error(404, "not_found", "Version not found.")
        return VersionDetail(
            version_no=version.version_no,
            plan=InterviewPlan.model_validate(version.plan),
            plan_sha256=version.plan_sha256,
            published_at=version.published_at,
            published_by=await _email(tx.session, version.created_by),
            acknowledged_warnings=list(version.acknowledged_warnings),
            job_description=version.job_description,
        )
