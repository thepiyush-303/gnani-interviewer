"""Scorecard, integrity notes and the decision for one attempt (DEMO_PLAN.md D4-D5).

All of it quotes or describes the candidate, so it needs ``sessions.content`` (Admins,
Recruiters, Hiring Managers). The evaluator recommends; a person decides, with a reason
(idea.md principle 3). Integrity notes never change a score (D71).
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from interviewer_api.candidate_ops import db_now, org_cipher
from interviewer_api.deps import Auth, OrgTx, get_settings, org_transaction
from interviewer_api.evaluations import evaluate_attempt
from interviewer_api.interview_ops import api_error
from interviewer_api.models import (
    OPEN_SESSION_STATUSES,
    ScoreOverride,
    SessionEvaluation,
    SessionEvent,
    SessionReview,
    User,
)
from interviewer_api.permissions import Permission
from interviewer_api.routes.interviews import ERRORS
from interviewer_api.routes.sessions import _load
from interviewer_api.security import require_trusted_origin
from interviewer_api.settings import ApiSettings
from interviewer_common.evaluation.rules import Band, Scorecard, apply_overrides
from interviewer_common.integrity import Severity, flags_from

router = APIRouter(
    prefix="/v1/interviews/{interview_id}/sessions/{session_id}",
    tags=["review"],
    dependencies=[Depends(require_trusted_origin)],
)
Settings = Annotated[ApiSettings, Depends(get_settings)]

Decision = Literal["advance", "hold", "reject"]


class EvaluationOut(BaseModel):
    version: int
    evaluator: str
    created_at: dt.datetime
    result: Scorecard


class OverrideOut(BaseModel):
    competency_id: str
    ai_score: int | None
    score: int
    reason: str
    by: str
    created_at: dt.datetime


class DecisionOut(BaseModel):
    decision: Decision
    reason: str
    by: str
    at: dt.datetime


class FlagOut(BaseModel):
    type: str
    label: str
    explanation: str
    innocent_causes: str
    severity: Severity
    clock_ms: int | None
    duration_ms: int | None
    detail: dict[str, str | int | float | bool | None]


class IntegrityOut(BaseModel):
    flags: list[FlagOut]
    acknowledged_by: str | None
    acknowledged_at: dt.datetime | None
    note: str = (
        "Notes for a person to check. They never change a score, and nobody is rejected "
        "because of them."
    )


class ReviewOut(BaseModel):
    evaluation: EvaluationOut | None
    versions: list[int]
    overall: float | None
    """After reviewers' overrides (the evaluator's own is in ``evaluation``)."""
    band: Band | None
    overrides: list[OverrideOut]
    decision: DecisionOut | None
    integrity: IntegrityOut
    finished: bool


class DecisionRequest(BaseModel):
    decision: Decision
    reason: str = Field(min_length=5, max_length=2000)


class OverrideRequest(BaseModel):
    competency_id: str = Field(min_length=1, max_length=80)
    score: int = Field(ge=1, le=4)
    reason: str = Field(min_length=5, max_length=2000)


async def _names(tx: OrgTx, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    rows = (
        await tx.session.execute(select(User.id, User.name, User.email).where(User.id.in_(wanted)))
    ).all()
    return {r.id: r.name or r.email for r in rows}


async def _review(
    tx: OrgTx, interview_id: uuid.UUID, session_id: uuid.UUID, version: int | None
) -> ReviewOut:
    attempt, _ = await _load(tx, interview_id, session_id)
    s = tx.session
    evaluations = (
        await s.scalars(
            select(SessionEvaluation)
            .where(SessionEvaluation.session_id == attempt.id)
            .order_by(SessionEvaluation.version)
        )
    ).all()
    chosen = next((e for e in evaluations if e.version == version), None) if version else None
    chosen = chosen or (evaluations[-1] if evaluations else None)
    overrides = (
        await s.scalars(
            select(ScoreOverride)
            .where(ScoreOverride.session_id == attempt.id)
            .order_by(ScoreOverride.created_at)
        )
    ).all()
    review = await s.scalar(select(SessionReview).where(SessionReview.session_id == attempt.id))
    events = (
        await s.scalars(
            select(SessionEvent)
            .where(SessionEvent.session_id == attempt.id)
            .order_by(SessionEvent.clock_ms.nulls_first(), SessionEvent.created_at)
        )
    ).all()
    names = await _names(
        tx,
        {o.created_by for o in overrides}
        | ({review.decided_by, review.integrity_ack_by} if review else set()),
    )
    card = Scorecard.model_validate(chosen.result) if chosen else None
    latest = {o.competency_id: o.score for o in overrides}
    overall, band = apply_overrides(card, latest) if card else (None, None)
    return ReviewOut(
        evaluation=EvaluationOut(
            version=chosen.version,
            evaluator=chosen.evaluator,
            created_at=chosen.created_at,
            result=card,
        )
        if chosen and card
        else None,
        versions=[e.version for e in evaluations],
        overall=overall,
        band=band,
        overrides=[
            OverrideOut(
                competency_id=o.competency_id,
                ai_score=o.ai_score,
                score=o.score,
                reason=o.reason,
                by=names.get(o.created_by, "Someone"),
                created_at=o.created_at,
            )
            for o in overrides
        ],
        decision=DecisionOut(
            decision=review.decision,
            reason=review.reason or "",
            by=names.get(review.decided_by, "Someone") if review.decided_by else "Someone",
            at=review.decided_at,
        )
        if review and review.decision and review.decided_at
        else None,
        integrity=IntegrityOut(
            flags=[
                FlagOut(
                    **{
                        **f.__dict__,
                        "detail": {
                            k: v
                            for k, v in f.detail.items()
                            if isinstance(v, str | int | float | bool) or v is None
                        },
                    }
                )
                for f in flags_from([(e.type, e.clock_ms, e.payload) for e in events])
            ],
            acknowledged_by=names.get(review.integrity_ack_by)
            if review and review.integrity_ack_by
            else None,
            acknowledged_at=review.integrity_ack_at if review else None,
        ),
        finished=attempt.status not in OPEN_SESSION_STATUSES,
    )


async def _row(tx: OrgTx, session_id: uuid.UUID) -> SessionReview:
    review = await tx.session.scalar(
        select(SessionReview).where(SessionReview.session_id == session_id).with_for_update()
    )
    if review is None:
        review = SessionReview(org_id=tx.org_id, session_id=session_id)
        tx.session.add(review)
    return review


@router.get("/review", response_model=ReviewOut, responses=ERRORS)
async def get_review(
    interview_id: uuid.UUID,
    session_id: uuid.UUID,
    request: Request,
    auth: Auth,
    settings: Settings,
    version: int | None = None,
) -> ReviewOut:
    """The scorecard (evaluated now if a finished attempt has none yet), notes and decision."""
    async with org_transaction(request, auth, Permission.SESSIONS_CONTENT) as tx:
        attempt, _ = await _load(tx, interview_id, session_id)
        if attempt.status not in OPEN_SESSION_STATUSES:
            has = await tx.session.scalar(
                select(SessionEvaluation.id)
                .where(SessionEvaluation.session_id == attempt.id)
                .limit(1)
            )
            if has is None:
                await evaluate_attempt(
                    tx.session, attempt, await org_cipher(tx.session, settings, tx.org_id)
                )
        await tx.audit(
            "interview.scorecard_opened", target_type="interview_session", target_id=attempt.id
        )
        return await _review(tx, interview_id, session_id, version)


@router.post("/evaluate", response_model=ReviewOut, responses=ERRORS)
async def re_evaluate(
    interview_id: uuid.UUID, session_id: uuid.UUID, request: Request, auth: Auth, settings: Settings
) -> ReviewOut:
    """A new evaluation version; earlier ones stay as they were (EVAL-12)."""
    async with org_transaction(request, auth, Permission.SESSIONS_CONTENT) as tx:
        attempt, _ = await _load(tx, interview_id, session_id)
        if attempt.status in OPEN_SESSION_STATUSES:
            raise api_error(409, "not_finished", "The interview hasn't finished yet.")
        row = await evaluate_attempt(
            tx.session,
            attempt,
            await org_cipher(tx.session, settings, tx.org_id),
            created_by=auth.user_id,
        )
        if row is None:
            raise api_error(410, "transcript_deleted", "The transcript was deleted.")
        await tx.audit(
            "interview.re_evaluated",
            target_type="interview_session",
            target_id=attempt.id,
            metadata={"version": row.version, "evaluator": row.evaluator},
        )
        return await _review(tx, interview_id, session_id, row.version)


@router.post("/decision", response_model=ReviewOut, responses=ERRORS)
async def decide(
    interview_id: uuid.UUID,
    session_id: uuid.UUID,
    body: DecisionRequest,
    request: Request,
    auth: Auth,
) -> ReviewOut:
    """A person's decision, with a reason (REV-07). Can be changed; each change is audited."""
    async with org_transaction(request, auth, Permission.SESSIONS_CONTENT) as tx:
        attempt, _ = await _load(tx, interview_id, session_id)
        review = await _row(tx, attempt.id)
        review.decision = body.decision
        review.reason = body.reason
        review.decided_by = auth.user_id
        review.decided_at = await db_now(tx.session)
        await tx.session.flush()
        await tx.audit(
            "interview.decision_made",
            target_type="interview_session",
            target_id=attempt.id,
            metadata={"decision": body.decision},
        )
        return await _review(tx, interview_id, session_id, None)


@router.post("/overrides", response_model=ReviewOut, responses=ERRORS)
async def override_score(
    interview_id: uuid.UUID,
    session_id: uuid.UUID,
    body: OverrideRequest,
    request: Request,
    auth: Auth,
) -> ReviewOut:
    """Change one competency's score, with a reason (REV-08). Kept for calibration."""
    async with org_transaction(request, auth, Permission.SESSIONS_CONTENT) as tx:
        attempt, _ = await _load(tx, interview_id, session_id)
        latest = await tx.session.scalar(
            select(SessionEvaluation)
            .where(SessionEvaluation.session_id == attempt.id)
            .order_by(SessionEvaluation.version.desc())
            .limit(1)
        )
        if latest is None:
            raise api_error(409, "not_evaluated", "There is no scorecard to change yet.")
        card = Scorecard.model_validate(latest.result)
        comp = next((c for c in card.competencies if c.competency_id == body.competency_id), None)
        if comp is None:
            raise api_error(422, "unknown_competency", "No such competency in this scorecard.")
        tx.session.add(
            ScoreOverride(
                org_id=tx.org_id,
                session_id=attempt.id,
                evaluation_version=latest.version,
                competency_id=body.competency_id,
                ai_score=comp.score,
                score=body.score,
                reason=body.reason,
                created_by=auth.user_id,
            )
        )
        await tx.session.flush()
        await tx.audit(
            "interview.score_overridden",
            target_type="interview_session",
            target_id=attempt.id,
            metadata={"competency_id": body.competency_id, "from": comp.score, "to": body.score},
        )
        return await _review(tx, interview_id, session_id, None)


@router.post("/integrity-ack", response_model=ReviewOut, responses=ERRORS)
async def acknowledge_integrity(
    interview_id: uuid.UUID, session_id: uuid.UUID, request: Request, auth: Auth
) -> ReviewOut:
    """The reviewer has read the integrity notes (INT-11)."""
    async with org_transaction(request, auth, Permission.SESSIONS_CONTENT) as tx:
        attempt, _ = await _load(tx, interview_id, session_id)
        review = await _row(tx, attempt.id)
        review.integrity_ack_by = auth.user_id
        review.integrity_ack_at = await db_now(tx.session)
        await tx.session.flush()
        await tx.audit(
            "interview.integrity_acknowledged",
            target_type="interview_session",
            target_id=attempt.id,
        )
        return await _review(tx, interview_id, session_id, None)
