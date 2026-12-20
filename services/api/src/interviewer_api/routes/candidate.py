"""The candidate's side: link, notice, consent, requests, pre-flight, start (decisions.md Q7, Q18).

Candidates have no account. The link token is the permission: each request names
it, a cross-company lookup finds its company, and the work then happens inside a
tenant transaction for that company (row-level security). Tokens travel in the
request body, not the URL, so they stay out of server logs.

The order the server enforces (Q7, idea.md Phase 2):
notice -> consent -> microphone and pre-flight -> start. The microphone is only
asked for in the browser after consent, and pre-flight results are refused
before it. Starting needs a current consent: the **consent gate**.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi import Path as Path_
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from interviewer_api.audit import record_audit
from interviewer_api.candidate_ops import (
    PUBLIC_SIGNUPS_PER_IP_PER_HOUR,
    REQUESTS_PER_INVITE,
    AccommodationOption,
    CandidatePrefs,
    InterviewFacts,
    active_invite,
    can_resume,
    candidate_link,
    consent_is_current,
    create_invite,
    current_notice,
    db_now,
    fill,
    find_candidate,
    find_invite,
    find_or_create_candidate,
    find_public_interview,
    interview_facts,
    invite_facts,
    invite_token,
    latest_consent,
    latest_session,
    notice_items,
    org_cipher,
    reveal,
    session_count,
    verify_turnstile,
    web_url,
)
from interviewer_api.db import SessionMaker, platform_session, tenant_session
from interviewer_api.deps import get_sessions, get_settings
from interviewer_api.interview_ops import api_error
from interviewer_api.mailer import candidate_invite_email, candidate_notice_email, send_email
from interviewer_api.models import (
    OPEN_SESSION_STATUSES,
    Candidate,
    CandidateInvite,
    CandidateRequest,
    Consent,
    Interview,
    InterviewSession,
    MediaChunk,
    NoticeVersion,
    SessionEvent,
    User,
)
from interviewer_api.recordings import (
    MAX_MEDIA_CHUNK_BYTES,
    RecordingStore,
    media_field,
    media_key,
    recording_store,
    sha256_hex,
)
from interviewer_api.routes.auth import EMAIL_PATTERN
from interviewer_api.routes.interviews import ERRORS
from interviewer_api.security import client_ip, hash_token, require_trusted_origin, user_agent
from interviewer_api.settings import ApiSettings
from interviewer_api.voice_ops import (
    DISPATCH_GRACE,
    LiveKitError,
    LiveKitGateway,
    livekit_gateway,
    public_livekit_url,
)
from interviewer_common.consent.profiles import ConsentItemKey, get_profile
from interviewer_common.crypto import normalise_email
from interviewer_common.integrity import ProctorEventType
from interviewer_common.voice import DispatchMetadata, candidate_identity, room_name

router = APIRouter(tags=["candidate"], dependencies=[Depends(require_trusted_origin)])

Settings = Annotated[ApiSettings, Depends(get_settings)]
Sessions = Annotated[SessionMaker, Depends(get_sessions)]
Store = Annotated[RecordingStore, Depends(recording_store)]

Step = Literal["notice", "preflight", "ready", "started", "finished", "blocked"]
SessionStatus = Literal[
    "created", "live", "completed", "ended_by_candidate", "interrupted", "failed"
]
Blocked = Literal["unknown", "revoked", "expired", "closed", "used", "under_18"]


class TokenRequest(BaseModel):
    token: str = Field(min_length=20, max_length=100)


class NoticeItemOut(BaseModel):
    key: str
    required: bool
    label: str


class NoticeOut(BaseModel):
    id: uuid.UUID
    version: int
    body_md: str
    draft: bool
    """True until a lawyer has reviewed the wording (D38)."""
    items: list[NoticeItemOut]


class CandidateRequestOut(BaseModel):
    kind: Literal["other_format", "accommodation", "under_18"]
    status: Literal["open", "approved", "declined"]
    created_at: dt.datetime


class SessionOut(BaseModel):
    id: uuid.UUID
    attempt_no: int
    created_at: dt.datetime
    status: SessionStatus
    ended_at: dt.datetime | None = None


def _session_out(attempt: InterviewSession) -> SessionOut:
    return SessionOut(
        id=attempt.id,
        attempt_no=attempt.attempt_no,
        created_at=attempt.created_at,
        status=attempt.status,  # checked by the table constraint
        ended_at=attempt.ended_at,
    )


class CandidateView(BaseModel):
    step: Step
    blocked: Blocked | None = None
    company: str | None = None
    role: str | None = None
    duration_min: int | None = None
    skills: list[str] = []
    candidate_name: str | None = None
    expires_at: dt.datetime | None = None
    attempts_left: int | None = None
    notice: NoticeOut | None = None
    consented_at: dt.datetime | None = None
    optional_choices: dict[str, bool] = {}
    prefs: CandidatePrefs = CandidatePrefs()
    preflight_at: dt.datetime | None = None
    requests: list[CandidateRequestOut] = []
    session: SessionOut | None = None
    proctoring: bool = False
    """Camera, entire-screen sharing and full screen are required (decisions.md D71)."""


class ConsentRequest(TokenRequest):
    notice_id: uuid.UUID
    """The notice the candidate read; refused if a newer one exists."""
    items: dict[str, bool]


class AskRequest(TokenRequest):
    kind: Literal["other_format", "accommodation"]
    options: list[AccommodationOption] = Field(default_factory=list, max_length=4)
    note: str | None = Field(default=None, max_length=2000)


class NetworkResult(BaseModel):
    rtt_ms: float = Field(ge=0, le=60_000)
    jitter_ms: float = Field(ge=0, le=60_000)
    failed: int = Field(ge=0, le=100)
    samples: int = Field(ge=1, le=100)


class ProctorCheck(BaseModel):
    """The proctoring part of the device check (decisions.md D71, D75)."""

    camera_ok: bool
    screen_ok: bool
    """The candidate shared their entire screen (not a window or a tab)."""
    display_surface: str | None = Field(default=None, max_length=20)
    extended_display: bool | None = None
    calibrated: bool = False
    """The attention check learned where this candidate looks at the screen."""
    agreed: bool
    """Agreed to camera and screen recording and the attention checks."""


class PreflightRequest(TokenRequest):
    browser_ok: bool
    mic_ok: bool
    speaker_ok: bool
    network: NetworkResult
    headphones: bool | None = None
    prefs: CandidatePrefs = CandidatePrefs()
    proctoring: ProctorCheck | None = None


class ProctorEventIn(BaseModel):
    type: ProctorEventType
    clock_ms: int | None = Field(default=None, ge=0, le=6 * 3600 * 1000)
    """When it started, on the interview clock."""
    payload: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class ProctorEventsRequest(TokenRequest):
    events: list[ProctorEventIn] = Field(min_length=1, max_length=50)


class OkOut(BaseModel):
    ok: bool = True


class StartOut(BaseModel):
    session: SessionOut
    resumed: bool
    message: str


class JoinOut(BaseModel):
    """A short-lived pass into the interview's voice room (Phase 3a, decisions.md Q19)."""

    session: SessionOut
    url: str
    room: str
    identity: str
    token: str


class PublicInterviewOut(BaseModel):
    open: bool
    company: str | None = None
    role: str | None = None
    duration_min: int | None = None


class SlugRequest(BaseModel):
    slug: str = Field(min_length=8, max_length=40)


class RegisterRequest(SlugRequest):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(max_length=254, pattern=EMAIL_PATTERN)
    turnstile_token: str = Field(default="", max_length=4096)


class RegisterOut(BaseModel):
    status: Literal["created", "emailed"]
    token: str | None = None
    """Only for a new link; an existing one is emailed instead (Q18 technical note)."""


class PingOut(BaseModel):
    ok: bool


# ---------------------------------------------------------------- loading a link


@dataclass
class _Ctx:
    """Everything a candidate request needs, inside one tenant transaction."""

    request: Request
    session: AsyncSession
    invite: CandidateInvite
    interview: Interview
    facts: InterviewFacts | None
    notice: NoticeVersion | None
    now: dt.datetime

    @property
    def settings(self) -> ApiSettings:
        settings: ApiSettings = self.request.app.state.settings
        return settings


def _not_usable() -> HTTPException:
    return api_error(404, "link_unknown", "This interview link isn't valid.")


async def _locate(sessions: SessionMaker, token: str) -> tuple[uuid.UUID, uuid.UUID]:
    async with platform_session(sessions) as s:
        found = await find_invite(s, hash_token(token))
    if found is None:
        raise _not_usable()
    return found


async def _audit(ctx: _Ctx, action: str, **metadata: object) -> None:
    await record_audit(
        ctx.session,
        org_id=ctx.invite.org_id,
        actor_type="candidate",
        actor_id=str(ctx.invite.candidate_id),
        action=action,
        target_type="candidate_invite",
        target_id=str(ctx.invite.id),
        metadata=dict(metadata),
        ip=client_ip(ctx.request),
    )


async def _load(request: Request, s: AsyncSession, invite_id: uuid.UUID) -> _Ctx:
    invite = await s.scalar(
        select(CandidateInvite).where(CandidateInvite.id == invite_id).with_for_update()
    )
    if invite is None:
        raise _not_usable()
    interview = await s.get(Interview, invite.interview_id)
    assert interview is not None
    facts = await interview_facts(s, interview)
    notice = await current_notice(s, facts.consent_profile) if facts else None
    return _Ctx(request, s, invite, interview, facts, notice, await db_now(s))


async def _blocked(ctx: _Ctx) -> Blocked | None:
    s = ctx.session
    invite = ctx.invite
    if invite.revoked_at is not None:
        return "revoked"
    facts = (await invite_facts(s, [invite.id]))[invite.id]
    if facts.under_18:
        return "under_18"
    if ctx.interview.status != "published" or ctx.facts is None or ctx.notice is None:
        return "closed"
    last = await latest_session(s, invite.id)
    if invite.started_at is not None:
        used = await session_count(s, invite.id)
        if used >= invite.max_attempts and not can_resume(last, invite, ctx.now):
            return "used"
        return None
    if invite.expires_at <= ctx.now:
        return "expired"
    return None


async def _view(ctx: _Ctx) -> CandidateView:
    s = ctx.session
    invite = ctx.invite
    blocked = await _blocked(ctx)
    if blocked in ("revoked", "closed") or ctx.facts is None:
        # Say nothing about the interview behind a withdrawn or closed link.
        return CandidateView(step="blocked", blocked=blocked or "closed")
    facts = ctx.facts
    cipher = await org_cipher(s, ctx.settings, invite.org_id)
    candidate = await s.get(Candidate, invite.candidate_id)
    requests = (
        await s.scalars(
            select(CandidateRequest)
            .where(CandidateRequest.invite_id == invite.id)
            .order_by(CandidateRequest.created_at)
        )
    ).all()
    consent = await latest_consent(s, invite.id)
    current = consent_is_current(consent, ctx.notice, invite, facts)
    last = await latest_session(s, invite.id)
    used = await session_count(s, invite.id)
    assert ctx.notice is not None
    finished = last is not None and last.status not in OPEN_SESSION_STATUSES
    if finished and blocked == "used":
        # The interview happened: say so, rather than "this link has been used".
        step: Step = "finished"
        blocked = None
    elif blocked is not None:
        step = "blocked"
    elif last is not None and can_resume(last, invite, ctx.now):
        step = "started"
    elif not current:
        step = "notice"
    elif invite.preflight_at is None:
        step = "preflight"
    else:
        step = "ready"
    optional = {}
    if current and consent is not None:
        optional = {i["key"]: i["value"] for i in consent.items if not i["required"]}
    return CandidateView(
        step=step,
        blocked=blocked,
        company=facts.org_name,
        role=facts.role,
        duration_min=facts.duration_min,
        skills=facts.skills,
        candidate_name=reveal(cipher, candidate).name if candidate else None,
        expires_at=invite.expires_at,
        attempts_left=max(0, invite.max_attempts - used),
        notice=NoticeOut(
            id=ctx.notice.id,
            version=ctx.notice.version,
            body_md=fill(ctx.notice.body_md, facts),
            draft=ctx.notice.legal_review != "reviewed",
            items=[NoticeItemOut(**i) for i in notice_items(ctx.notice, facts)],
        ),
        consented_at=invite.consented_at if current else None,
        optional_choices=optional,
        prefs=CandidatePrefs.model_validate(invite.prefs or {}),
        preflight_at=invite.preflight_at if current else None,
        requests=[
            CandidateRequestOut.model_validate(
                {"kind": r.kind, "status": r.status, "created_at": r.created_at}
            )
            for r in requests
        ],
        session=_session_out(last)
        if last is not None and step in ("started", "finished")
        else None,
        proctoring=facts.proctoring,
    )


async def _notify_owner(ctx: _Ctx, settings: ApiSettings, what: str) -> None:
    """Email the interview's owner (D43). Falls back to nobody if they left the company."""
    s = ctx.session
    owner = await s.get(User, ctx.interview.created_by) if ctx.interview.created_by else None
    if owner is None or ctx.facts is None:
        return
    cipher = await org_cipher(s, settings, ctx.invite.org_id)
    candidate = await s.get(Candidate, ctx.invite.candidate_id)
    name = reveal(cipher, candidate).name if candidate else "A candidate"
    subject, body = candidate_notice_email(
        candidate=name or "A candidate",
        role=ctx.facts.role,
        what=what,
        interview_url=web_url(settings, f"/app/interviews/{ctx.interview.id}?tab=candidates"),
    )
    await send_email(
        s, settings, to=owner.email, subject=subject, body=body, kind="candidate_notice"
    )


def _refuse_if_blocked(blocked: Blocked | None) -> None:
    if blocked is None:
        return
    messages = {
        "unknown": "This interview link isn't valid.",
        "revoked": "This link was withdrawn by the company.",
        "expired": "This link has expired. Ask the company for a new one.",
        "closed": "This interview is no longer open.",
        "used": "This link has already been used for the interview.",
        "under_18": "The company will contact you about another format.",
    }
    raise api_error(409, f"link_{blocked}", messages[blocked])


# ---------------------------------------------------------------- endpoints


@router.get("/v1/candidate/ping", response_model=PingOut)
async def ping() -> PingOut:
    """For the pre-flight network check: as small and quick as a request can be."""
    return PingOut(ok=True)


@router.post("/v1/candidate/open", response_model=CandidateView, responses=ERRORS)
async def open_link(body: TokenRequest, request: Request, sessions: Sessions) -> CandidateView:
    invite_id, org_id = await _locate(sessions, body.token)
    async with tenant_session(sessions, org_id) as s:
        ctx = await _load(request, s, invite_id)
        if ctx.invite.opened_at is None and await _blocked(ctx) is None:
            ctx.invite.opened_at = ctx.now
            await s.flush()
            await _audit(ctx, "candidate.link_opened")
        return await _view(ctx)


@router.post("/v1/candidate/consent", response_model=CandidateView, responses=ERRORS)
async def give_consent(
    body: ConsentRequest, request: Request, sessions: Sessions, settings: Settings
) -> CandidateView:
    """Write a consent-ledger row (Q7). Not 18 or older: no consent, a referral instead (D44)."""
    invite_id, org_id = await _locate(sessions, body.token)
    async with tenant_session(sessions, org_id) as s:
        ctx = await _load(request, s, invite_id)
        _refuse_if_blocked(await _blocked(ctx))
        assert ctx.notice is not None and ctx.facts is not None
        if body.notice_id != ctx.notice.id:
            raise api_error(409, "notice_changed", "The notice was updated. Please read it again.")
        profile = get_profile(ctx.notice.consent_profile)
        offered = {i["key"] for i in ctx.notice.items}
        unknown = set(body.items) - offered
        if unknown:
            raise api_error(422, "unknown_items", f"Unknown consent items: {sorted(unknown)}")
        if body.items.get(ConsentItemKey.AGE_18_PLUS.value) is not True:
            s.add(CandidateRequest(org_id=org_id, invite_id=ctx.invite.id, kind="under_18"))
            await s.flush()
            await _audit(ctx, "candidate.under_18")
            await _notify_owner(ctx, settings, "can't confirm they are 18 or older")
            return await _view(ctx)
        given = {ConsentItemKey(k): v for k, v in body.items.items()}
        missing = profile.missing_required(given)
        if missing:
            raise api_error(
                422,
                "consent_incomplete",
                "Please tick every required item, or ask for another format.",
                missing=sorted(k.value for k in missing),
            )
        items = [
            {
                "key": i["key"],
                "required": profile.item(ConsentItemKey(i["key"])).required,
                "value": body.items.get(i["key"], False),
            }
            for i in ctx.notice.items
        ]
        s.add(
            Consent(
                org_id=org_id,
                candidate_id=ctx.invite.candidate_id,
                invite_id=ctx.invite.id,
                notice_version_id=ctx.notice.id,
                kind="grant",
                items=items,
                method="checkbox",
                ip=client_ip(request),
                user_agent=user_agent(request),
                locale=ctx.notice.locale,
            )
        )
        ctx.invite.consented_at = ctx.now
        ctx.invite.interview_version_id = ctx.facts.version.id
        await s.flush()
        await _audit(
            ctx,
            "candidate.consented",
            notice_id=str(ctx.notice.id),
            notice_sha256=ctx.notice.sha256,
            version_no=ctx.facts.version.version_no,
            optional={i["key"]: i["value"] for i in items if not i["required"]},
        )
        return await _view(ctx)


@router.post("/v1/candidate/withdraw", response_model=CandidateView, responses=ERRORS)
async def withdraw_consent(
    body: TokenRequest, request: Request, sessions: Sessions, settings: Settings
) -> CandidateView:
    """As easy as giving it (Q7). A new ledger row; the original is never changed."""
    invite_id, org_id = await _locate(sessions, body.token)
    async with tenant_session(sessions, org_id) as s:
        ctx = await _load(request, s, invite_id)
        consent = await latest_consent(s, ctx.invite.id)
        if consent is None or consent.kind != "grant":
            return await _view(ctx)
        s.add(
            Consent(
                org_id=org_id,
                candidate_id=ctx.invite.candidate_id,
                invite_id=ctx.invite.id,
                notice_version_id=consent.notice_version_id,
                kind="withdraw",
                items=[{**i, "value": False} for i in consent.items],
                method="checkbox",
                ip=client_ip(request),
                user_agent=user_agent(request),
                locale=consent.locale,
            )
        )
        ctx.invite.consented_at = None
        ctx.invite.preflight_at = None
        await s.flush()
        await _audit(ctx, "candidate.consent_withdrawn")
        await _notify_owner(ctx, settings, "withdrew their consent")
        return await _view(ctx)


@router.post("/v1/candidate/request", response_model=CandidateView, responses=ERRORS)
async def ask(
    body: AskRequest, request: Request, sessions: Sessions, settings: Settings
) -> CandidateView:
    """Another format or an accommodation (Q7 Tier 2, D43). Works before consent too."""
    invite_id, org_id = await _locate(sessions, body.token)
    async with tenant_session(sessions, org_id) as s:
        ctx = await _load(request, s, invite_id)
        blocked = await _blocked(ctx)
        if blocked in ("unknown", "revoked", "closed"):
            _refuse_if_blocked(blocked)
        count = await s.scalar(
            select(func.count())
            .select_from(CandidateRequest)
            .where(CandidateRequest.invite_id == ctx.invite.id)
        )
        if int(count or 0) >= REQUESTS_PER_INVITE:
            raise api_error(
                429,
                "too_many_requests",
                "You've sent several requests already. The company will be in touch.",
            )
        cipher = await org_cipher(s, settings, org_id)
        note = (body.note or "").strip()
        s.add(
            CandidateRequest(
                org_id=org_id,
                invite_id=ctx.invite.id,
                kind=body.kind,
                options=sorted(set(body.options)) if body.kind == "accommodation" else [],
                note_enc=cipher.encrypt(note, field="candidate_request.note") if note else None,
            )
        )
        await s.flush()
        # The details may reveal a disability: they stay out of the audit log (Q7).
        await _audit(ctx, "candidate.requested", kind=body.kind)
        what = (
            "asked for another format"
            if body.kind == "other_format"
            else "asked for an accommodation"
        )
        await _notify_owner(ctx, settings, what)
        return await _view(ctx)


@router.post("/v1/candidate/preflight", response_model=CandidateView, responses=ERRORS)
async def save_preflight(
    body: PreflightRequest, request: Request, sessions: Sessions
) -> CandidateView:
    """Device checks and self-serve settings. Only after consent: the microphone comes after it."""
    invite_id, org_id = await _locate(sessions, body.token)
    async with tenant_session(sessions, org_id) as s:
        ctx = await _load(request, s, invite_id)
        _refuse_if_blocked(await _blocked(ctx))
        assert ctx.facts is not None
        consent = await latest_consent(s, ctx.invite.id)
        if not consent_is_current(consent, ctx.notice, ctx.invite, ctx.facts):
            raise api_error(
                409, "consent_required", "Please read the notice and give consent first."
            )
        if not (body.browser_ok and body.mic_ok and body.speaker_ok):
            raise api_error(
                422, "preflight_failed", "Every check needs to pass before you continue."
            )
        check = body.proctoring
        if ctx.facts.proctoring and (
            check is None or not (check.camera_ok and check.screen_ok and check.agreed)
        ):
            raise api_error(
                422,
                "proctoring_required",
                "This interview needs your camera, your entire screen shared, and your agreement.",
            )
        ctx.invite.preflight = body.model_dump(mode="json", exclude={"token", "prefs"})
        ctx.invite.prefs = body.prefs.model_dump()
        ctx.invite.preflight_at = ctx.now
        await s.flush()
        await _audit(
            ctx,
            "candidate.preflight_passed",
            rtt_ms=round(body.network.rtt_ms),
            jitter_ms=round(body.network.jitter_ms),
            proctoring=check.model_dump() if check else None,
        )
        return await _view(ctx)


@router.post("/v1/candidate/start", response_model=StartOut, responses=ERRORS)
async def start(body: TokenRequest, request: Request, sessions: Sessions) -> StartOut:
    """The consent gate (Q7): refused unless consent is current. Retries get the same attempt."""
    invite_id, org_id = await _locate(sessions, body.token)
    async with tenant_session(sessions, org_id) as s:
        ctx = await _load(request, s, invite_id)
        _refuse_if_blocked(await _blocked(ctx))
        assert ctx.facts is not None
        last = await latest_session(s, ctx.invite.id)
        if can_resume(last, ctx.invite, ctx.now):
            assert last is not None
            return StartOut(
                session=_session_out(last),
                resumed=True,
                message="Your interview is already set up.",
            )
        consent = await latest_consent(s, ctx.invite.id)
        if consent is None or not consent_is_current(consent, ctx.notice, ctx.invite, ctx.facts):
            raise api_error(
                409, "consent_required", "Please read the notice and give consent first."
            )
        if ctx.invite.preflight_at is None:
            raise api_error(409, "preflight_required", "Please finish the device checks first.")
        used = await session_count(s, ctx.invite.id)
        if used >= ctx.invite.max_attempts:
            raise api_error(409, "link_used", "This link has already been used for the interview.")
        new = InterviewSession(
            org_id=org_id,
            invite_id=ctx.invite.id,
            interview_version_id=ctx.facts.version.id,
            consent_id=consent.id,
            attempt_no=used + 1,
            ip=client_ip(request),
            user_agent=user_agent(request),
        )
        s.add(new)
        if ctx.invite.started_at is None:
            ctx.invite.started_at = ctx.now
        await s.flush()
        await _audit(
            ctx, "candidate.session_started", session_id=str(new.id), attempt_no=new.attempt_no
        )
        return StartOut(
            session=_session_out(new),
            resumed=False,
            message="Your interview is set up.",
        )


@router.post("/v1/candidate/join", response_model=JoinOut, responses=ERRORS)
async def join(
    body: TokenRequest,
    request: Request,
    sessions: Sessions,
    livekit: Annotated[LiveKitGateway, Depends(livekit_gateway)],
) -> JoinOut:
    """A pass into the voice room of the started attempt (Phase 3a, decisions.md Q19).

    The first join opens the room and asks LiveKit for one interviewer (explicit
    dispatch); a join that comes back before the interviewer arrived asks again only
    after a grace period. At most ``VOICE_MAX_LIVE`` interviews run at once.
    """
    invite_id, org_id = await _locate(sessions, body.token)
    async with tenant_session(sessions, org_id) as s:
        ctx = await _load(request, s, invite_id)
        _refuse_if_blocked(await _blocked(ctx))
        last = await latest_session(s, ctx.invite.id)
        if last is None or not can_resume(last, ctx.invite, ctx.now):
            raise api_error(409, "not_started", "Start the interview first.")
        room = room_name(str(last.id))
        identity = candidate_identity(str(last.id))
        stale = last.dispatched_at is None or last.dispatched_at < ctx.now - DISPATCH_GRACE
        if last.status == "created" and stale:
            live = await s.scalar(select(func.app_count_live_sessions(ctx.now - DISPATCH_GRACE)))
            if int(live or 0) >= ctx.settings.voice_max_live:
                raise api_error(
                    503,
                    "rooms_busy",
                    "All interview rooms are busy. Please try again in a minute.",
                )
            try:
                await livekit.open_room(room, DispatchMetadata(session_id=str(last.id)))
            except LiveKitError as exc:
                raise api_error(
                    503,
                    "voice_unavailable",
                    "The interview room isn't available right now. Please try again shortly.",
                ) from exc
            first = last.dispatched_at is None
            last.room_name = room
            last.dispatched_at = ctx.now
            await _audit(
                ctx,
                "candidate.room_opened" if first else "candidate.room_reopened",
                session_id=str(last.id),
            )
        cipher = await org_cipher(s, ctx.settings, org_id)
        candidate = await s.get(Candidate, ctx.invite.candidate_id)
        name = reveal(cipher, candidate).name if candidate else ""
        return JoinOut(
            session=_session_out(last),
            url=public_livekit_url(ctx.settings),
            room=room,
            identity=identity,
            token=livekit.room_pass(room=room, identity=identity, name=name or "Candidate"),
        )


# ---------------------------------------------------------------- proctoring (D71-D74)


async def _proctored_attempt(ctx: _Ctx) -> InterviewSession:
    """The attempt in progress, when this interview is proctored and the candidate agreed."""
    _refuse_if_blocked(await _blocked(ctx))
    last = await latest_session(ctx.session, ctx.invite.id)
    if last is None or not can_resume(last, ctx.invite, ctx.now):
        raise api_error(409, "not_started", "The interview isn't running.")
    agreed = ((ctx.invite.preflight or {}).get("proctoring") or {}).get("agreed") is True
    if ctx.facts is None or not ctx.facts.proctoring or not agreed:
        raise api_error(409, "not_proctored", "This interview doesn't use the camera or screen.")
    return last


@router.post("/v1/candidate/proctor/events", response_model=OkOut, responses=ERRORS)
async def add_proctor_events(
    body: ProctorEventsRequest, request: Request, sessions: Sessions
) -> OkOut:
    """What the candidate's page noticed: leaving the window, the camera, eye movement.

    Notes for a person to check, never a score (D71). Shown only to people who may see the
    transcript.
    """
    invite_id, org_id = await _locate(sessions, body.token)
    async with tenant_session(sessions, org_id) as s:
        ctx = await _load(request, s, invite_id)
        attempt = await _proctored_attempt(ctx)
        for event in body.events:
            s.add(
                SessionEvent(
                    org_id=org_id,
                    session_id=attempt.id,
                    type=event.type,
                    payload=event.payload,
                    clock_ms=event.clock_ms,
                )
            )
        return OkOut()


@router.put("/v1/candidate/media/{kind}/{take}/{seq}", response_model=OkOut, responses=ERRORS)
async def put_media_chunk(
    kind: Literal["camera", "screen"],
    take: Annotated[int, Path_(ge=0, le=999_999_999)],
    seq: Annotated[int, Path_(ge=0, le=99_999)],
    sha256: Annotated[str, Query(pattern=r"^[0-9a-f]{64}$")],
    request: Request,
    sessions: Sessions,
    store: Store,
    x_candidate_token: Annotated[str, Header(min_length=10, max_length=200)],
) -> OkOut:
    """A few seconds of the camera or the screen, as recorded by the browser (D74).

    ``take`` is the interview clock (ms) when this recorder started; ``seq`` counts its
    chunks. Checked against its SHA-256, encrypted with the company's key and stored.
    Sending the same chunk again changes nothing.
    """
    declared = request.headers.get("content-length")
    if declared is not None and int(declared) > MAX_MEDIA_CHUNK_BYTES:
        raise api_error(413, "chunk_too_large", "Video chunk is too large.")
    data = await request.body()
    if not data or len(data) > MAX_MEDIA_CHUNK_BYTES:
        raise api_error(413, "chunk_too_large", "Video chunk is empty or too large.")
    if sha256_hex(data) != sha256:
        raise api_error(422, "chunk_corrupt", "Video chunk doesn't match its fingerprint.")
    invite_id, org_id = await _locate(sessions, x_candidate_token)
    async with tenant_session(sessions, org_id) as s:
        ctx = await _load(request, s, invite_id)
        attempt = await _proctored_attempt(ctx)
        existing = await s.scalar(
            select(MediaChunk).where(
                MediaChunk.session_id == attempt.id,
                MediaChunk.kind == kind,
                MediaChunk.take == take,
                MediaChunk.seq == seq,
            )
        )
        if existing is not None:
            if existing.sha256 != sha256:
                raise api_error(409, "chunk_conflict", "A different chunk has this number.")
            return OkOut()
        cipher = await org_cipher(s, ctx.settings, org_id)
        key = media_key(org_id, attempt.id, kind, take, seq)
        await store.put(
            key, cipher.encrypt_bytes(data, field=media_field(attempt.id, kind, take, seq))
        )
        s.add(
            MediaChunk(
                org_id=org_id,
                session_id=attempt.id,
                kind=kind,
                take=take,
                seq=seq,
                sha256=sha256,
                size_bytes=len(data),
                storage_key=key,
            )
        )
        return OkOut()


# ---------------------------------------------------------------- the public link (D37, D39)


async def _public_interview(
    sessions: SessionMaker, slug: str
) -> tuple[uuid.UUID, uuid.UUID] | None:
    async with platform_session(sessions) as s:
        return await find_public_interview(s, slug)


@router.post("/v1/public/interview", response_model=PublicInterviewOut)
async def public_interview(body: SlugRequest, sessions: Sessions) -> PublicInterviewOut:
    found = await _public_interview(sessions, body.slug)
    if found is None:
        return PublicInterviewOut(open=False)
    interview_id, org_id = found
    async with tenant_session(sessions, org_id) as s:
        interview = await s.get(Interview, interview_id)
        assert interview is not None
        facts = await interview_facts(s, interview)
        if not interview.public_link_open or interview.status != "published" or facts is None:
            return PublicInterviewOut(open=False)
        return PublicInterviewOut(
            open=True, company=facts.org_name, role=facts.role, duration_min=facts.duration_min
        )


@router.post("/v1/public/register", response_model=RegisterOut, status_code=201, responses=ERRORS)
async def register(
    body: RegisterRequest, request: Request, sessions: Sessions, settings: Settings
) -> RegisterOut:
    ip = client_ip(request)
    found = await _public_interview(sessions, body.slug)
    if found is None:
        raise api_error(404, "link_unknown", "This interview link isn't valid.")
    if not await verify_turnstile(request, settings, body.turnstile_token, ip):
        raise api_error(
            400, "bot_check_failed", "The check that you're a person didn't pass. Please try again."
        )
    interview_id, org_id = found
    email = normalise_email(body.email)
    async with tenant_session(sessions, org_id) as s:
        interview = await s.scalar(
            select(Interview).where(Interview.id == interview_id).with_for_update()
        )
        assert interview is not None
        facts = await interview_facts(s, interview)
        if not interview.public_link_open or interview.status != "published" or facts is None:
            raise api_error(409, "link_closed", "This interview isn't taking sign-ups right now.")
        if ip is not None:
            recent = await s.scalar(
                select(func.count())
                .select_from(CandidateInvite)
                .where(
                    CandidateInvite.source == "public",
                    CandidateInvite.created_ip == ip,
                    CandidateInvite.created_at > func.now() - dt.timedelta(hours=1),
                )
            )
            if int(recent or 0) >= PUBLIC_SIGNUPS_PER_IP_PER_HOUR:
                raise api_error(
                    429, "rate_limited", "Too many sign-ups from this network. Try again later."
                )
        cipher = await org_cipher(s, settings, org_id)
        existing = await find_candidate(s, settings, email)
        invite = await active_invite(s, interview.id, existing.id) if existing else None
        if invite is not None:
            # Someone typing another person's email must not get their link: email it instead.
            assert existing is not None
            subject, text_body = candidate_invite_email(
                org_name=facts.org_name,
                role=facts.role,
                duration_min=facts.duration_min,
                skills=facts.skills,
                link=candidate_link(settings, invite_token(cipher, invite)),
                days=max(1, (invite.expires_at - invite.created_at).days),
            )
            await send_email(
                s, settings, to=email, subject=subject, body=text_body, kind="candidate_invite"
            )
            invite.email_sent_at = await db_now(s)
            await record_audit(
                s,
                org_id=org_id,
                actor_type="candidate",
                actor_id=str(existing.id),
                action="candidate.link_emailed_again",
                target_type="candidate_invite",
                target_id=str(invite.id),
                ip=ip,
            )
            return RegisterOut(status="emailed")
        candidate = await find_or_create_candidate(
            s, settings, cipher, org_id, name=body.name.strip(), email=email
        )
        invite, token = await create_invite(
            s, cipher, interview, candidate, source="public", created_by=None, ip=ip
        )
        await record_audit(
            s,
            org_id=org_id,
            actor_type="candidate",
            actor_id=str(candidate.id),
            action="candidate.registered",
            target_type="candidate_invite",
            target_id=str(invite.id),
            metadata={"interview_id": str(interview.id)},
            ip=ip,
        )
        return RegisterOut(status="created", token=token)
