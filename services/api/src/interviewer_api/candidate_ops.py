"""Candidate links, notices and the consent gate (decisions.md Q7, Q18).

Shared by the recruiter's Candidates tab (``routes/candidates.py``) and the
candidate's own pages (``routes/candidate.py``). Everything here runs inside a
tenant transaction for the interview's company (row-level security).
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from fastapi import Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from interviewer_api.keys import (
    blind_index_key_from_settings,
    key_provider_from_settings,
    load_org_cipher,
)
from interviewer_api.models import (
    OPEN_SESSION_STATUSES,
    Candidate,
    CandidateInvite,
    CandidateRequest,
    Consent,
    Interview,
    InterviewSession,
    InterviewVersion,
    NoticeVersion,
    Organization,
)
from interviewer_api.security import new_token
from interviewer_api.settings import ApiSettings
from interviewer_common.consent.profiles import ConsentItemKey, get_profile
from interviewer_common.crypto import FieldCipher, blind_index, normalise_email
from interviewer_common.plan import InterviewPlan
from interviewer_common.settings import OrgSettings

NOTICE_LOCALE = "en-IN"
"""The only notice language so far (Q7 asks for the candidate's language later)."""
PUBLIC_SIGNUPS_PER_IP_PER_HOUR = 10  # D39
REQUESTS_PER_INVITE = 5
"""Each request emails the interview's owner, so a link can't be used to flood them."""
TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


class LinkRules(BaseModel):
    """Per-interview rules for new candidate links (D41)."""

    expiry_days: int = Field(default=14, ge=1, le=90)
    max_attempts: int = Field(default=1, ge=1, le=3)
    resume_hours: int = Field(default=24, ge=1, le=72)


AccommodationOption = Literal["extra_time", "text_interview", "human_interviewer", "schedule"]
"""Q7 Tier 2: things a recruiter approves."""


class CandidatePrefs(BaseModel):
    """Q7 Tier 1: self-serve settings, no reason needed. Used by the voice interview."""

    captions: bool = True
    slower_speech: bool = False
    extra_thinking_time: bool = False


InviteStatus = Literal[
    "invited",
    "opened",
    "consented",
    "ready",
    "started",
    "requested_alternative",
    "under_18",
    "expired",
    "revoked",
]


@dataclass(frozen=True)
class InviteFacts:
    """What decides a link's status, besides the invite row itself."""

    open_other_format: bool
    under_18: bool


def invite_status(invite: CandidateInvite, facts: InviteFacts, now: dt.datetime) -> InviteStatus:
    """The candidate's stage (idea.md INV-05), as recruiters see it."""
    if invite.revoked_at is not None:
        return "revoked"
    if invite.started_at is not None:
        return "started"
    if facts.under_18:
        return "under_18"
    if invite.expires_at <= now:
        return "expired"
    if facts.open_other_format:
        return "requested_alternative"
    if invite.consented_at is not None and invite.preflight_at is not None:
        return "ready"
    if invite.consented_at is not None:
        return "consented"
    if invite.opened_at is not None:
        return "opened"
    return "invited"


async def invite_facts(
    session: AsyncSession, invite_ids: list[uuid.UUID]
) -> dict[uuid.UUID, InviteFacts]:
    rows = await session.execute(
        select(CandidateRequest.invite_id, CandidateRequest.kind, CandidateRequest.status).where(
            CandidateRequest.invite_id.in_(invite_ids)
        )
    )
    other: set[uuid.UUID] = set()
    minors: set[uuid.UUID] = set()
    for invite_id, kind, status in rows:
        if kind == "under_18":
            minors.add(invite_id)
        elif kind == "other_format" and status != "declined":
            other.add(invite_id)
    return {i: InviteFacts(open_other_format=i in other, under_18=i in minors) for i in invite_ids}


# ---------------------------------------------------------------- links


def web_url(settings: ApiSettings, path: str) -> str:
    return f"{settings.web_base_url.rstrip('/')}{path}"


def candidate_link(settings: ApiSettings, token: str) -> str:
    return web_url(settings, f"/i/{token}")


def public_link(settings: ApiSettings, slug: str) -> str:
    return web_url(settings, f"/apply/{slug}")


def link_rules(interview: Interview) -> LinkRules:
    return LinkRules.model_validate(interview.link_rules or {})


async def org_cipher(
    session: AsyncSession, settings: ApiSettings, org_id: uuid.UUID
) -> FieldCipher:
    return await load_org_cipher(session, key_provider_from_settings(settings), org_id)


def email_index(settings: ApiSettings, email: str) -> bytes:
    return blind_index(blind_index_key_from_settings(settings), email, field="candidate.email")


async def find_candidate(
    session: AsyncSession, settings: ApiSettings, email: str
) -> Candidate | None:
    return await session.scalar(
        select(Candidate).where(Candidate.email_bidx == email_index(settings, email))
    )


async def find_or_create_candidate(
    session: AsyncSession,
    settings: ApiSettings,
    cipher: FieldCipher,
    org_id: uuid.UUID,
    *,
    name: str,
    email: str,
) -> Candidate:
    """One candidate row per email per company; the name is updated when given again."""
    email = normalise_email(email)
    existing = await find_candidate(session, settings, email)
    if existing is not None:
        existing.name_enc = cipher.encrypt(name, field="candidate.name")
        return existing
    candidate = Candidate(
        org_id=org_id,
        name_enc=cipher.encrypt(name, field="candidate.name"),
        email_enc=cipher.encrypt(email, field="candidate.email"),
        email_bidx=email_index(settings, email),
    )
    session.add(candidate)
    await session.flush()
    return candidate


@dataclass(frozen=True)
class CandidateIdentity:
    name: str
    email: str


def reveal(cipher: FieldCipher, candidate: Candidate) -> CandidateIdentity:
    name = cipher.decrypt(candidate.name_enc, field="candidate.name") if candidate.name_enc else ""
    return CandidateIdentity(
        name=name, email=cipher.decrypt(candidate.email_enc, field="candidate.email")
    )


async def active_invite(
    session: AsyncSession, interview_id: uuid.UUID, candidate_id: uuid.UUID
) -> CandidateInvite | None:
    """The candidate's link for this interview that still works, if any."""
    return await session.scalar(
        select(CandidateInvite)
        .where(
            CandidateInvite.interview_id == interview_id,
            CandidateInvite.candidate_id == candidate_id,
            CandidateInvite.revoked_at.is_(None),
            CandidateInvite.expires_at > func.now(),
        )
        .order_by(CandidateInvite.created_at.desc())
        .limit(1)
    )


async def create_invite(
    session: AsyncSession,
    cipher: FieldCipher,
    interview: Interview,
    candidate: Candidate,
    *,
    source: Literal["recruiter", "public"],
    created_by: uuid.UUID | None,
    ip: str | None,
) -> tuple[CandidateInvite, str]:
    rules = link_rules(interview)
    token, token_hash = new_token()
    invite = CandidateInvite(
        org_id=interview.org_id,
        interview_id=interview.id,
        candidate_id=candidate.id,
        source=source,
        token_hash=token_hash,
        token_enc=cipher.encrypt(token, field="candidate_invite.token"),
        expires_at=func.now() + dt.timedelta(days=rules.expiry_days),
        max_attempts=rules.max_attempts,
        resume_hours=rules.resume_hours,
        created_by=created_by,
        created_ip=ip,
    )
    session.add(invite)
    await session.flush()
    await session.refresh(invite, ["created_at", "expires_at"])
    return invite, token


def invite_token(cipher: FieldCipher, invite: CandidateInvite) -> str:
    return cipher.decrypt(invite.token_enc, field="candidate_invite.token")


async def find_invite(
    session: AsyncSession, token_hash: bytes
) -> tuple[uuid.UUID, uuid.UUID] | None:
    """(invite id, company id) for a link token: a cross-company lookup (migration 0004)."""
    row = (
        await session.execute(
            text("SELECT id, org_id FROM app_find_candidate_invite(:h)"), {"h": token_hash}
        )
    ).first()
    return (row.id, row.org_id) if row else None


async def find_public_interview(
    session: AsyncSession, slug: str
) -> tuple[uuid.UUID, uuid.UUID] | None:
    row = (
        await session.execute(
            text("SELECT id, org_id FROM app_find_public_interview(:s)"), {"s": slug}
        )
    ).first()
    return (row.id, row.org_id) if row else None


# ---------------------------------------------------------------- what the candidate is told


@dataclass(frozen=True)
class InterviewFacts:
    org_name: str
    role: str
    duration_min: int
    skills: list[str]
    retention_days: int
    consent_profile: str
    version: InterviewVersion
    proctoring: bool = False
    """Camera, screen and full screen during the interview (decisions.md D71)."""


async def interview_facts(session: AsyncSession, interview: Interview) -> InterviewFacts | None:
    """What the notice describes, from the current published version. None if unpublished."""
    if interview.current_version_id is None:
        return None
    version = await session.get(InterviewVersion, interview.current_version_id)
    org = await session.get(Organization, interview.org_id)
    assert version is not None and org is not None
    plan = InterviewPlan.model_validate(version.plan)
    org_settings = OrgSettings.model_validate(org.settings)
    return InterviewFacts(
        org_name=org.name,
        role=plan.role.title,
        duration_min=plan.role.duration_min,
        skills=[c.name for c in plan.competencies],
        retention_days=org_settings.retention.recordings_days,
        consent_profile=plan.consent_profile,
        version=version,
        proctoring=plan.settings.proctoring,
    )


async def current_notice(session: AsyncSession, profile: str) -> NoticeVersion | None:
    """The newest notice for the profile: the company's own wording first, then the platform's."""
    return await session.scalar(
        select(NoticeVersion)
        .where(NoticeVersion.consent_profile == profile, NoticeVersion.locale == NOTICE_LOCALE)
        .order_by(NoticeVersion.org_id.is_(None), NoticeVersion.version.desc())
        .limit(1)
    )


def fill(template: str, facts: InterviewFacts) -> str:
    values = {
        "company": facts.org_name,
        "role": facts.role,
        "duration": str(facts.duration_min),
        "skills": ", ".join(facts.skills),
        "retention_days": str(facts.retention_days),
    }
    for key, value in values.items():
        template = template.replace("{{" + key + "}}", value)
    return template


def notice_items(notice: NoticeVersion, facts: InterviewFacts) -> list[dict[str, Any]]:
    """The tick-boxes, in order, with the wording filled in."""
    profile = get_profile(notice.consent_profile)
    out = []
    for item in notice.items:
        key = ConsentItemKey(item["key"])
        out.append(
            {
                "key": key.value,
                "required": profile.item(key).required,
                "label": fill(item["label"], facts),
            }
        )
    return out


# ---------------------------------------------------------------- consent and the gate


async def latest_consent(session: AsyncSession, invite_id: uuid.UUID) -> Consent | None:
    return await session.scalar(
        select(Consent)
        .where(Consent.invite_id == invite_id)
        .order_by(Consent.created_at.desc(), Consent.id.desc())
        .limit(1)
    )


def consent_is_current(
    consent: Consent | None,
    notice: NoticeVersion | None,
    invite: CandidateInvite,
    facts: InterviewFacts,
) -> bool:
    """A grant, for today's notice and today's published version, with every required item.

    A new notice or a re-published interview (the skills listed may have changed) means
    the candidate consents again (Q7).
    """
    if consent is None or notice is None or consent.kind != "grant":
        return False
    if consent.notice_version_id != notice.id or invite.interview_version_id != facts.version.id:
        return False
    given = {i["key"]: i["value"] for i in consent.items}
    profile = get_profile(notice.consent_profile)
    return not profile.missing_required({ConsentItemKey(k): v for k, v in given.items()})


async def session_count(session: AsyncSession, invite_id: uuid.UUID) -> int:
    count = await session.scalar(
        select(func.count())
        .select_from(InterviewSession)
        .where(InterviewSession.invite_id == invite_id)
    )
    return int(count or 0)


async def latest_session(session: AsyncSession, invite_id: uuid.UUID) -> InterviewSession | None:
    return await session.scalar(
        select(InterviewSession)
        .where(InterviewSession.invite_id == invite_id)
        .order_by(InterviewSession.attempt_no.desc())
        .limit(1)
    )


def can_resume(last: InterviewSession | None, invite: CandidateInvite, now: dt.datetime) -> bool:
    """The latest attempt hasn't ended and is still inside the return window (D41)."""
    return (
        last is not None
        and last.status in OPEN_SESSION_STATUSES
        and last.created_at > now - dt.timedelta(hours=invite.resume_hours)
    )


async def db_now(session: AsyncSession) -> dt.datetime:
    now: dt.datetime | None = await session.scalar(select(func.now()))
    assert now is not None
    return now


# ---------------------------------------------------------------- bot protection (D39)


async def verify_turnstile(
    request: Request, settings: ApiSettings, token: str, ip: str | None
) -> bool:
    """Ask Cloudflare whether the sign-up form's Turnstile token is genuine.

    Tests put a stand-in on ``app.state.turnstile``. Without a secret the check is
    skipped, which the settings allow only outside production.
    """
    stand_in = getattr(request.app.state, "turnstile", None)
    if stand_in is not None:
        return bool(await stand_in(token, ip))
    if settings.turnstile_secret_key is None:
        return settings.environment != "prod"
    data = {"secret": settings.turnstile_secret_key.get_secret_value(), "response": token}
    if ip:
        data["remoteip"] = ip
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            reply = await client.post(TURNSTILE_VERIFY_URL, data=data)
        return reply.status_code == 200 and reply.json().get("success") is True
    except (httpx.HTTPError, ValueError):
        return False
