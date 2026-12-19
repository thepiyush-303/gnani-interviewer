"""The interview design assistant (decisions.md Q5, Q16: D19-D28).

Drafts and chat edits run in the background; the browser polls the run until it
finishes, then accepts or rejects each proposed change.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from interviewer_api.assistant.availability import ai_availability
from interviewer_api.assistant.runs import (
    apply_run,
    daily_limit,
    decision_map,
    execute_run,
    mark_interrupted,
    run_changes,
    runs_used,
    start_run,
    usage_totals,
)
from interviewer_api.deps import Auth, OrgTx, get_settings, org_transaction
from interviewer_api.interview_ops import (
    api_error,
    current_version,
    has_unpublished_changes,
    load_interview,
)
from interviewer_api.models import AiRun
from interviewer_api.permissions import Permission
from interviewer_api.security import require_trusted_origin
from interviewer_common.assistant import Change, JdFinding, check_jd
from interviewer_common.plan import ValidationReport, check_draft

router = APIRouter(tags=["assistant"], dependencies=[Depends(require_trusted_origin)])

RunKind = Literal["draft", "chat"]
RunMode = Literal["ai", "library_only", "fake"]
RunStatus = Literal["running", "done", "failed", "refused", "interrupted"]
Decision = Literal["pending", "applied", "stale", "rejected"]
RUN_LIST_LIMIT = 30


class AssistantErrorDetail(BaseModel):
    code: str
    message: str
    revision: int | None = None
    run_id: str | None = None
    limit: int | None = None


class AssistantError(BaseModel):
    detail: AssistantErrorDetail


ERRORS: dict[int | str, dict[str, Any]] = {
    status: {"model": AssistantError} for status in (404, 409, 422, 429, 503)
}


class Allowance(BaseModel):
    used: int
    limit: int
    left: int


class UsageOut(BaseModel):
    runs: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int


class AssistantStatus(BaseModel):
    mode: RunMode
    """``ai``: Claude is called. ``fake``: sample replies (test mode).
    ``library_only``: no AI; drafts come from the library ("Made without AI")."""
    model: str | None
    reason: str
    drafts: Allowance
    chat_edits: Allowance
    usage_24h: UsageOut
    usage_30d: UsageOut


class JdCheckRequest(BaseModel):
    text: str = Field(max_length=20_000)


class JdCheckOut(BaseModel):
    findings: list[JdFinding]


class AiJdFinding(BaseModel):
    """Wording the AI flagged, found in the job description at ``start``-``end``."""

    text: str
    start: int
    end: int
    why: str
    suggestion: str


class JdAnalysis(BaseModel):
    summary: str
    responsibilities: list[str]
    must_have_skills: list[str]
    nice_to_have_skills: list[str]
    level_signals: list[str]


class RunChange(Change):
    decision: Decision = "pending"


class RunUsage(BaseModel):
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int


class AssistantRun(BaseModel):
    id: uuid.UUID
    interview_id: uuid.UUID
    kind: RunKind
    mode: RunMode
    status: RunStatus
    stage: str | None
    """Progress while running, e.g. "Choosing competencies"."""
    message: str | None
    """The recruiter's chat message."""
    reply: str | None
    """The assistant's chat answer."""
    model: str | None
    """The model that answered (or was asked, while running)."""
    prompt_version: str | None
    base_revision: int | None
    """The draft revision the suggestions were made against."""
    changes: list[RunChange]
    notes: list[str]
    jd_findings: list[JdFinding]
    """Word-list warnings on the job description (no AI needed)."""
    ai_findings: list[AiJdFinding]
    analysis: JdAnalysis | None
    error_code: str | None
    error_message: str | None
    usage: RunUsage
    created_at: dt.datetime
    finished_at: dt.datetime | None


class ChatRequest(BaseModel):
    message: str = Field(min_length=2, max_length=2_000)


class ApplyRequest(BaseModel):
    revision: int = Field(ge=0)
    """The draft revision the browser has; a newer one on the server means a conflict."""
    accept: list[str] = Field(default_factory=list, max_length=200)
    reject: list[str] = Field(default_factory=list, max_length=200)


class ApplyOut(BaseModel):
    run: AssistantRun
    applied: int
    stale: int
    """Accepted, but the target had changed since the suggestion, so it was skipped."""
    rejected: int
    draft_plan: dict[str, Any]
    revision: int
    report: ValidationReport
    has_unpublished_changes: bool
    updated_at: dt.datetime


# ---------------------------------------------------------------- helpers


def run_out(run: AiRun) -> AssistantRun:
    result: dict[str, Any] = run.result if isinstance(run.result, dict) else {}
    decisions = decision_map(run)
    changes = [
        RunChange(**c.model_dump(), decision=decisions.get(c.id, "pending"))
        for c in run_changes(run)
    ]
    analysis = result.get("analysis")
    return AssistantRun(
        id=run.id,
        interview_id=run.interview_id,
        kind=run.kind,
        mode=run.mode,
        status=run.status,
        stage=run.stage,
        message=run.message,
        reply=result.get("reply"),
        model=run.model_served or run.model_requested,
        prompt_version=run.prompt_version,
        base_revision=run.base_revision,
        changes=changes,
        notes=[str(n) for n in result.get("notes") or []],
        jd_findings=[JdFinding.model_validate(f) for f in result.get("jd_findings") or []],
        ai_findings=[AiJdFinding.model_validate(f) for f in result.get("ai_findings") or []],
        analysis=JdAnalysis.model_validate(analysis) if isinstance(analysis, dict) else None,
        error_code=run.error_code,
        error_message=run.error_message,
        usage=RunUsage(
            input_tokens=run.input_tokens,
            output_tokens=run.output_tokens,
            cache_read_tokens=run.cache_read_tokens,
            cache_write_tokens=run.cache_write_tokens,
        ),
        created_at=run.created_at,
        finished_at=run.finished_at,
    )


async def _load_run(
    tx: OrgTx, interview_id: uuid.UUID, run_id: uuid.UUID, *, for_update: bool = False
) -> AiRun:
    query = select(AiRun).where(AiRun.id == run_id, AiRun.interview_id == interview_id)
    if for_update:
        query = query.with_for_update()
    run = await tx.session.scalar(query)
    if run is None:
        raise api_error(404, "not_found", "Assistant run not found.")
    return run


async def _start(
    request: Request,
    auth: Auth,
    background: BackgroundTasks,
    interview_id: uuid.UUID,
    *,
    kind: str,
    message: str | None = None,
) -> AssistantRun:
    settings = get_settings(request)
    availability = ai_availability(settings)
    async with org_transaction(request, auth, Permission.INTERVIEWS_WRITE) as tx:
        interview = await load_interview(tx.session, interview_id, for_update=True)
        run = await start_run(
            tx,
            interview,
            kind=kind,
            settings=settings,
            availability=availability,
            message=message,
        )
        await tx.audit(
            f"ai.{kind}_requested",
            target_type="interview",
            target_id=interview.id,
            metadata={"run_id": str(run.id), "mode": run.mode, "model": run.model_requested},
        )
        out = run_out(run)
    if run.status == "running":
        # Runs after the response is sent (and after the commit above).
        background.add_task(execute_run, request.app.state, run.id, tx.org_id)
    return out


# ---------------------------------------------------------------- endpoints


@router.get("/v1/assistant/status", response_model=AssistantStatus)
async def status(request: Request, auth: Auth) -> AssistantStatus:
    """Is AI on, which model, and how much of the daily allowance is left (D21-D23)."""
    settings = get_settings(request)
    availability = ai_availability(settings)
    async with org_transaction(request, auth, Permission.INTERVIEWS_READ) as tx:
        allowances = {}
        for kind in ("draft", "chat"):
            used, limit = await runs_used(tx.session, kind), daily_limit(settings, kind)
            allowances[kind] = Allowance(used=used, limit=limit, left=max(0, limit - used))
        day = await usage_totals(tx.session, dt.timedelta(hours=24))
        month = await usage_totals(tx.session, dt.timedelta(days=30))
    model = {"ai": settings.ai_model, "fake": "sample replies (test mode)"}.get(availability.mode)
    return AssistantStatus(
        mode=availability.mode,
        model=model,
        reason=availability.reason,
        drafts=allowances["draft"],
        chat_edits=allowances["chat"],
        usage_24h=UsageOut(**day.model_dump()),
        usage_30d=UsageOut(**month.model_dump()),
    )


@router.post("/v1/assistant/jd-check", response_model=JdCheckOut)
async def jd_check(body: JdCheckRequest, auth: Auth) -> JdCheckOut:
    """Word-list check of a job description (D28). Instant, no AI, no allowance used."""
    return JdCheckOut(findings=check_jd(body.text))


@router.post(
    "/v1/interviews/{interview_id}/assistant/draft",
    response_model=AssistantRun,
    status_code=202,
    responses=ERRORS,
)
async def start_draft(
    interview_id: uuid.UUID, request: Request, auth: Auth, background: BackgroundTasks
) -> AssistantRun:
    """Draft a plan from the saved job description; every part arrives as a change to review.

    Without AI set up, the draft comes from the library at once ("Made without AI").
    """
    return await _start(request, auth, background, interview_id, kind="draft")


@router.post(
    "/v1/interviews/{interview_id}/assistant/chat",
    response_model=AssistantRun,
    status_code=202,
    responses=ERRORS,
)
async def start_chat(
    interview_id: uuid.UUID,
    body: ChatRequest,
    request: Request,
    auth: Auth,
    background: BackgroundTasks,
) -> AssistantRun:
    """Ask for a change in plain words; the answer comes back as changes to review."""
    return await _start(
        request, auth, background, interview_id, kind="chat", message=body.message.strip()
    )


@router.get(
    "/v1/interviews/{interview_id}/assistant/runs",
    response_model=list[AssistantRun],
    responses=ERRORS,
)
async def list_runs(interview_id: uuid.UUID, request: Request, auth: Auth) -> list[AssistantRun]:
    """This interview's recent assistant runs, newest first."""
    async with org_transaction(request, auth, Permission.INTERVIEWS_READ) as tx:
        await load_interview(tx.session, interview_id)
        await mark_interrupted(tx.session)
        runs = await tx.session.scalars(
            select(AiRun)
            .where(AiRun.interview_id == interview_id)
            .order_by(AiRun.created_at.desc())
            .limit(RUN_LIST_LIMIT)
        )
        return [run_out(r) for r in runs]


@router.get(
    "/v1/interviews/{interview_id}/assistant/runs/{run_id}",
    response_model=AssistantRun,
    responses=ERRORS,
)
async def get_run(
    interview_id: uuid.UUID, run_id: uuid.UUID, request: Request, auth: Auth
) -> AssistantRun:
    """Progress and result; the browser polls this while a run is going."""
    async with org_transaction(request, auth, Permission.INTERVIEWS_READ) as tx:
        await mark_interrupted(tx.session)
        return run_out(await _load_run(tx, interview_id, run_id))


@router.post(
    "/v1/interviews/{interview_id}/assistant/runs/{run_id}/apply",
    response_model=ApplyOut,
    responses=ERRORS,
)
async def apply(
    interview_id: uuid.UUID, run_id: uuid.UUID, body: ApplyRequest, request: Request, auth: Auth
) -> ApplyOut:
    """Accept or reject proposed changes (D26).

    Accepted changes go through the normal save, so an older ``revision`` gets 409.
    A change whose target someone edited meanwhile is skipped and reported stale.
    """
    async with org_transaction(request, auth, Permission.INTERVIEWS_WRITE) as tx:
        interview = await load_interview(tx.session, interview_id, for_update=True)
        run = await _load_run(tx, interview_id, run_id, for_update=True)
        counts = await apply_run(
            tx, interview, run, revision=body.revision, accept=body.accept, reject=body.reject
        )
        if any(counts.values()):
            await tx.audit(
                "ai.changes_applied",
                target_type="interview",
                target_id=interview.id,
                metadata={"run_id": str(run.id), **counts},
            )
        await tx.session.refresh(interview)
        version = await current_version(tx.session, interview)
        return ApplyOut(
            run=run_out(run),
            applied=counts["applied"],
            stale=counts["stale"],
            rejected=counts["rejected"],
            draft_plan=interview.draft_plan or {},
            revision=interview.draft_revision,
            report=check_draft(interview.draft_plan),
            has_unpublished_changes=has_unpublished_changes(interview, version),
            updated_at=interview.updated_at,
        )
