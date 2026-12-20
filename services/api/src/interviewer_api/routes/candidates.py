"""The recruiter's Candidates tab: links, the public link and requests (decisions.md Q18).

Everyone who can see interviews sees candidates and their statuses. Adding
candidates, withdrawing links and answering requests needs ``candidates.manage``,
and so does reading a request's details, which may reveal a disability (Q7).
"""

from __future__ import annotations

import datetime as dt
import secrets
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from interviewer_api.candidate_ops import (
    AccommodationOption,
    InviteStatus,
    LinkRules,
    active_invite,
    candidate_link,
    create_invite,
    db_now,
    find_or_create_candidate,
    interview_facts,
    invite_facts,
    invite_status,
    invite_token,
    link_rules,
    org_cipher,
    public_link,
    reveal,
)
from interviewer_api.deps import Auth, OrgTx, get_settings, org_transaction
from interviewer_api.interview_ops import api_error, load_interview
from interviewer_api.mailer import candidate_invite_email, send_email
from interviewer_api.models import (
    Candidate,
    CandidateInvite,
    CandidateRequest,
    Interview,
    InterviewSession,
    ScoreOverride,
    SessionEvaluation,
    SessionEvent,
    SessionReview,
    User,
)
from interviewer_api.permissions import Permission
from interviewer_api.routes.auth import EMAIL_PATTERN
from interviewer_api.routes.interviews import ERRORS
from interviewer_api.security import require_trusted_origin
from interviewer_api.settings import ApiSettings
from interviewer_common.crypto import FieldCipher, normalise_email
from interviewer_common.evaluation.rules import Scorecard, apply_overrides
from interviewer_common.integrity import FLAG_KINDS

router = APIRouter(
    prefix="/v1/interviews/{interview_id}",
    tags=["candidates"],
    dependencies=[Depends(require_trusted_origin)],
)

Settings = Annotated[ApiSettings, Depends(get_settings)]


class PublicLinkOut(BaseModel):
    url: str | None
    """None until the public link is first opened."""
    open: bool


AttemptStatus = Literal[
    "created", "live", "completed", "ended_by_candidate", "interrupted", "failed"
]


class AttemptSummary(BaseModel):
    """One interview attempt, for the "View interview" link (Phase 3b, D57)."""

    id: uuid.UUID
    attempt_no: int
    status: AttemptStatus
    ended_at: dt.datetime | None
    clock_ms: int | None
    # The scorecard's headline and the integrity note count (DEMO_PLAN.md D5); only for
    # people who may see the interview's content.
    band: str | None = None
    overall: float | None = None
    flags: int | None = None
    decision: Literal["advance", "hold", "reject"] | None = None


class CandidateOut(BaseModel):
    invite_id: uuid.UUID
    candidate_id: uuid.UUID
    name: str
    email: str
    source: Literal["recruiter", "public"]
    status: InviteStatus
    created_at: dt.datetime
    expires_at: dt.datetime
    opened_at: dt.datetime | None
    consented_at: dt.datetime | None
    preflight_at: dt.datetime | None
    started_at: dt.datetime | None
    email_sent_at: dt.datetime | None
    attempts: list[AttemptSummary] = []
    """Oldest first."""


RequestKind = Literal["other_format", "accommodation", "under_18"]
RequestStatus = Literal["open", "approved", "declined"]


class RequestOut(BaseModel):
    id: uuid.UUID
    invite_id: uuid.UUID
    candidate_name: str
    kind: RequestKind
    status: RequestStatus
    created_at: dt.datetime
    options: list[AccommodationOption] | None
    """Details are shown only to people who can manage candidates (Q7)."""
    note: str | None
    decided_by: str | None
    decided_at: dt.datetime | None


class CandidatesOut(BaseModel):
    rules: LinkRules
    public_link: PublicLinkOut
    candidates: list[CandidateOut]
    requests: list[RequestOut]
    can_manage: bool
    accepting: bool
    """Links work only while the interview is published (Q18)."""


class AddCandidateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(max_length=254, pattern=EMAIL_PATTERN)
    send_email: bool = True


class AddCandidateOut(BaseModel):
    candidate: CandidateOut
    link: str


class LinkOut(BaseModel):
    link: str


class PublicLinkRequest(BaseModel):
    open: bool


class DecideRequest(BaseModel):
    decision: Literal["approved", "declined"]


# ---------------------------------------------------------------- helpers


async def _interview(tx: OrgTx, interview_id: uuid.UUID, *, for_update: bool = False) -> Interview:
    return await load_interview(tx.session, interview_id, for_update=for_update)


def _require_published(interview: Interview) -> None:
    if interview.status != "published" or interview.current_version_id is None:
        raise api_error(
            409,
            "not_published",
            "Publish the interview first. Candidate links work only for a published interview.",
        )


async def _candidate_rows(
    tx: OrgTx, cipher: FieldCipher, interview_id: uuid.UUID, invite_id: uuid.UUID | None = None
) -> list[CandidateOut]:
    query = (
        select(CandidateInvite, Candidate)
        .join(Candidate, Candidate.id == CandidateInvite.candidate_id)
        .where(CandidateInvite.interview_id == interview_id)
        .order_by(CandidateInvite.created_at.desc())
    )
    if invite_id is not None:
        query = query.where(CandidateInvite.id == invite_id)
    rows = (await tx.session.execute(query)).all()
    facts = await invite_facts(tx.session, [i.id for i, _ in rows])
    attempts: dict[uuid.UUID, list[AttemptSummary]] = {}
    sessions = (
        await tx.session.scalars(
            select(InterviewSession)
            .where(InterviewSession.invite_id.in_([i.id for i, _ in rows]))
            .order_by(InterviewSession.attempt_no)
        )
    ).all()
    content = tx.can(Permission.SESSIONS_CONTENT)
    ids = [a.id for a in sessions]
    cards: dict[uuid.UUID, dict[str, Any]] = {}
    changed: dict[uuid.UUID, dict[str, int]] = {}
    flags: dict[uuid.UUID, int] = {}
    decisions: dict[uuid.UUID, str | None] = {}
    if content and ids:
        for sid, result in await tx.session.execute(
            select(SessionEvaluation.session_id, SessionEvaluation.result)
            .where(SessionEvaluation.session_id.in_(ids))
            .order_by(SessionEvaluation.version)
        ):
            cards[sid] = result  # the latest version wins
        for sid, competency, score in await tx.session.execute(
            select(ScoreOverride.session_id, ScoreOverride.competency_id, ScoreOverride.score)
            .where(ScoreOverride.session_id.in_(ids))
            .order_by(ScoreOverride.created_at)
        ):
            changed.setdefault(sid, {})[competency] = score
        for sid, n in await tx.session.execute(
            select(SessionEvent.session_id, func.count())
            .where(SessionEvent.session_id.in_(ids), SessionEvent.type.in_(list(FLAG_KINDS)))
            .group_by(SessionEvent.session_id)
        ):
            flags[sid] = int(n)
        for sid, decision in await tx.session.execute(
            select(SessionReview.session_id, SessionReview.decision).where(
                SessionReview.session_id.in_(ids)
            )
        ):
            decisions[sid] = decision
    for a in sessions:
        overall, band = None, None
        if a.id in cards:
            overall, band = apply_overrides(
                Scorecard.model_validate(cards[a.id]), changed.get(a.id, {})
            )
        attempts.setdefault(a.invite_id, []).append(
            AttemptSummary(
                id=a.id,
                attempt_no=a.attempt_no,
                status=a.status,
                ended_at=a.ended_at,
                clock_ms=a.clock_ms,
                band=band,
                overall=overall,
                flags=flags.get(a.id, 0) if content else None,
                decision=decisions.get(a.id),
            )
        )
    now = await tx.session.scalar(select(func.now()))
    assert now is not None
    out = []
    for invite, candidate in rows:
        who = reveal(cipher, candidate)
        out.append(
            CandidateOut(
                invite_id=invite.id,
                candidate_id=candidate.id,
                name=who.name,
                email=who.email,
                source=invite.source,
                status=invite_status(invite, facts[invite.id], now),
                created_at=invite.created_at,
                expires_at=invite.expires_at,
                opened_at=invite.opened_at,
                consented_at=invite.consented_at,
                preflight_at=invite.preflight_at,
                started_at=invite.started_at,
                email_sent_at=invite.email_sent_at,
                attempts=attempts.get(invite.id, []),
            )
        )
    return out


async def _request_rows(
    tx: OrgTx, cipher: FieldCipher, interview_id: uuid.UUID
) -> list[RequestOut]:
    can_manage = tx.can(Permission.CANDIDATES_MANAGE)
    rows = await tx.session.execute(
        select(CandidateRequest, Candidate, User.email)
        .join(CandidateInvite, CandidateInvite.id == CandidateRequest.invite_id)
        .join(Candidate, Candidate.id == CandidateInvite.candidate_id)
        .outerjoin(User, User.id == CandidateRequest.decided_by)
        .where(CandidateInvite.interview_id == interview_id)
        .order_by(CandidateRequest.created_at.desc())
    )
    out = []
    for req, candidate, decider in rows:
        note = None
        if can_manage and req.note_enc is not None:
            note = cipher.decrypt(req.note_enc, field="candidate_request.note")
        out.append(
            RequestOut(
                id=req.id,
                invite_id=req.invite_id,
                candidate_name=reveal(cipher, candidate).name,
                kind=req.kind,
                status=req.status,
                created_at=req.created_at,
                options=list(req.options) if can_manage else None,
                note=note,
                decided_by=decider,
                decided_at=req.decided_at,
            )
        )
    return out


async def _send_invite_email(
    tx: OrgTx,
    settings: ApiSettings,
    interview: Interview,
    invite: CandidateInvite,
    email: str,
    token: str,
) -> None:
    facts = await interview_facts(tx.session, interview)
    assert facts is not None
    subject, body = candidate_invite_email(
        org_name=facts.org_name,
        role=facts.role,
        duration_min=facts.duration_min,
        skills=facts.skills,
        link=candidate_link(settings, token),
        days=max(1, (invite.expires_at - invite.created_at).days),
    )
    await send_email(
        tx.session, settings, to=email, subject=subject, body=body, kind="candidate_invite"
    )
    invite.email_sent_at = await db_now(tx.session)


# ---------------------------------------------------------------- endpoints


@router.get("/candidates", response_model=CandidatesOut, responses=ERRORS)
async def list_candidates(
    interview_id: uuid.UUID, request: Request, auth: Auth, settings: Settings
) -> CandidatesOut:
    async with org_transaction(request, auth, Permission.CANDIDATES_READ) as tx:
        interview = await _interview(tx, interview_id)
        cipher = await org_cipher(tx.session, settings, tx.org_id)
        return CandidatesOut(
            rules=link_rules(interview),
            public_link=PublicLinkOut(
                url=public_link(settings, interview.public_slug) if interview.public_slug else None,
                open=interview.public_link_open,
            ),
            candidates=await _candidate_rows(tx, cipher, interview_id),
            requests=await _request_rows(tx, cipher, interview_id),
            can_manage=tx.can(Permission.CANDIDATES_MANAGE),
            accepting=interview.status == "published",
        )


@router.put("/candidates/rules", response_model=LinkRules, responses=ERRORS)
async def set_rules(
    interview_id: uuid.UUID, body: LinkRules, request: Request, auth: Auth
) -> LinkRules:
    """Applies to links created from now on; existing links keep their rules."""
    async with org_transaction(request, auth, Permission.CANDIDATES_MANAGE) as tx:
        interview = await _interview(tx, interview_id, for_update=True)
        old = link_rules(interview)
        interview.link_rules = body.model_dump()
        await tx.audit(
            "candidates.rules_changed",
            target_type="interview",
            target_id=interview.id,
            metadata={"from": old.model_dump(), "to": body.model_dump()},
        )
        return body


@router.post("/candidates/public-link", response_model=PublicLinkOut, responses=ERRORS)
async def set_public_link(
    interview_id: uuid.UUID,
    body: PublicLinkRequest,
    request: Request,
    auth: Auth,
    settings: Settings,
) -> PublicLinkOut:
    async with org_transaction(request, auth, Permission.CANDIDATES_MANAGE) as tx:
        interview = await _interview(tx, interview_id, for_update=True)
        if body.open:
            _require_published(interview)
        if interview.public_slug is None:
            interview.public_slug = secrets.token_urlsafe(12)
        interview.public_link_open = body.open
        await tx.audit(
            "candidates.public_link_opened" if body.open else "candidates.public_link_closed",
            target_type="interview",
            target_id=interview.id,
        )
        return PublicLinkOut(url=public_link(settings, interview.public_slug), open=body.open)


@router.post("/candidates", response_model=AddCandidateOut, status_code=201, responses=ERRORS)
async def add_candidate(
    interview_id: uuid.UUID,
    body: AddCandidateRequest,
    request: Request,
    auth: Auth,
    settings: Settings,
) -> AddCandidateOut:
    """A unique link for one candidate (D37), emailed unless asked not to (D40)."""
    email = normalise_email(body.email)
    async with org_transaction(request, auth, Permission.CANDIDATES_MANAGE) as tx:
        # Locking the interview stops two clicks from creating two links for one person.
        interview = await _interview(tx, interview_id, for_update=True)
        _require_published(interview)
        cipher = await org_cipher(tx.session, settings, tx.org_id)
        candidate = await find_or_create_candidate(
            tx.session, settings, cipher, tx.org_id, name=body.name.strip(), email=email
        )
        if await active_invite(tx.session, interview.id, candidate.id) is not None:
            raise api_error(
                409,
                "already_invited",
                "This person already has a working link for this interview. "
                "Copy it or send the email again from the list.",
            )
        invite, token = await create_invite(
            tx.session,
            cipher,
            interview,
            candidate,
            source="recruiter",
            created_by=auth.user_id,
            ip=auth.ip,
        )
        if body.send_email:
            await _send_invite_email(tx, settings, interview, invite, email, token)
        await tx.session.flush()
        await tx.audit(
            "candidates.invited",
            target_type="candidate_invite",
            target_id=invite.id,
            metadata={"interview_id": str(interview.id), "emailed": body.send_email},
        )
        rows = await _candidate_rows(tx, cipher, interview.id, invite.id)
        return AddCandidateOut(candidate=rows[0], link=candidate_link(settings, token))


async def _manageable_invite(
    tx: OrgTx, interview_id: uuid.UUID, invite_id: uuid.UUID
) -> CandidateInvite:
    invite = await tx.session.scalar(
        select(CandidateInvite)
        .where(CandidateInvite.id == invite_id, CandidateInvite.interview_id == interview_id)
        .with_for_update()
    )
    if invite is None:
        raise api_error(404, "not_found", "No such candidate link for this interview.")
    return invite


@router.post("/candidates/{invite_id}/link", response_model=LinkOut, responses=ERRORS)
async def copy_link(
    interview_id: uuid.UUID, invite_id: uuid.UUID, request: Request, auth: Auth, settings: Settings
) -> LinkOut:
    """The candidate's link again. Recorded in the audit log: the link is the key."""
    async with org_transaction(request, auth, Permission.CANDIDATES_MANAGE) as tx:
        invite = await _manageable_invite(tx, interview_id, invite_id)
        if invite.revoked_at is not None:
            raise api_error(409, "revoked", "This link was withdrawn.")
        cipher = await org_cipher(tx.session, settings, tx.org_id)
        await tx.audit(
            "candidates.link_copied", target_type="candidate_invite", target_id=invite.id
        )
        return LinkOut(link=candidate_link(settings, invite_token(cipher, invite)))


@router.post("/candidates/{invite_id}/resend", response_model=CandidateOut, responses=ERRORS)
async def resend(
    interview_id: uuid.UUID, invite_id: uuid.UUID, request: Request, auth: Auth, settings: Settings
) -> CandidateOut:
    async with org_transaction(request, auth, Permission.CANDIDATES_MANAGE) as tx:
        interview = await _interview(tx, interview_id)
        _require_published(interview)
        invite = await _manageable_invite(tx, interview_id, invite_id)
        if invite.revoked_at is not None:
            raise api_error(409, "revoked", "This link was withdrawn.")
        cipher = await org_cipher(tx.session, settings, tx.org_id)
        candidate = await tx.session.get(Candidate, invite.candidate_id)
        assert candidate is not None
        await _send_invite_email(
            tx,
            settings,
            interview,
            invite,
            reveal(cipher, candidate).email,
            invite_token(cipher, invite),
        )
        await tx.session.flush()
        await tx.audit(
            "candidates.email_resent", target_type="candidate_invite", target_id=invite.id
        )
        return (await _candidate_rows(tx, cipher, interview.id, invite.id))[0]


@router.post("/candidates/{invite_id}/revoke", response_model=CandidateOut, responses=ERRORS)
async def revoke(
    interview_id: uuid.UUID, invite_id: uuid.UUID, request: Request, auth: Auth, settings: Settings
) -> CandidateOut:
    async with org_transaction(request, auth, Permission.CANDIDATES_MANAGE) as tx:
        invite = await _manageable_invite(tx, interview_id, invite_id)
        if invite.revoked_at is None:
            invite.revoked_at = await db_now(tx.session)
            await tx.session.flush()
            await tx.audit(
                "candidates.link_revoked", target_type="candidate_invite", target_id=invite.id
            )
        cipher = await org_cipher(tx.session, settings, tx.org_id)
        return (await _candidate_rows(tx, cipher, interview_id, invite.id))[0]


@router.post("/requests/{request_id}/decide", response_model=RequestOut, responses=ERRORS)
async def decide_request(
    interview_id: uuid.UUID,
    request_id: uuid.UUID,
    body: DecideRequest,
    request: Request,
    auth: Auth,
    settings: Settings,
) -> RequestOut:
    """Approve or decline (D43). What follows is arranged with the candidate directly for now."""
    async with org_transaction(request, auth, Permission.CANDIDATES_MANAGE) as tx:
        req = await tx.session.scalar(
            select(CandidateRequest)
            .join(CandidateInvite, CandidateInvite.id == CandidateRequest.invite_id)
            .where(CandidateRequest.id == request_id, CandidateInvite.interview_id == interview_id)
            .with_for_update(of=CandidateRequest)
        )
        if req is None:
            raise api_error(404, "not_found", "No such request for this interview.")
        old = req.status
        req.status = body.decision
        req.decided_by = auth.user_id
        req.decided_at = await db_now(tx.session)
        await tx.session.flush()
        await tx.audit(
            "candidates.request_decided",
            target_type="candidate_request",
            target_id=req.id,
            metadata={"kind": req.kind, "from": old, "to": body.decision},
        )
        cipher = await org_cipher(tx.session, settings, tx.org_id)
        rows = await _request_rows(tx, cipher, interview_id)
        return next(r for r in rows if r.id == req.id)
