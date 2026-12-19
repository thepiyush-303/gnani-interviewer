"""Sign-in, the current person, their companies (decisions.md Q15: D2, D3, D11, D14, T1-T5)."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from interviewer_api.accounts import (
    create_org,
    create_user_session,
    get_or_create_user,
    normalise_email,
)
from interviewer_api.audit import record_audit
from interviewer_api.db import SessionMaker, platform_session
from interviewer_api.deps import (
    Auth,
    AuthContext,
    OptionalAuth,
    get_sessions,
    get_settings,
    user_memberships,
)
from interviewer_api.mailer import magic_link_email, send_email
from interviewer_api.models import LoginToken, User, UserSession
from interviewer_api.permissions import MemberRole, Permission, permissions_for
from interviewer_api.security import (
    MAGIC_LINK_TTL,
    MAGIC_LINKS_PER_EMAIL_PER_HOUR,
    MAGIC_LINKS_PER_IP_PER_HOUR,
    clear_session_cookie,
    client_ip,
    hash_token,
    new_token,
    require_trusted_origin,
    safe_next_path,
    set_session_cookie,
    user_agent,
)
from interviewer_api.settings import ApiSettings

router = APIRouter(tags=["auth"], dependencies=[Depends(require_trusted_origin)])

Settings = Annotated[ApiSettings, Depends(get_settings)]
Sessions = Annotated[SessionMaker, Depends(get_sessions)]

EMAIL_PATTERN = r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$"


# ---------------------------------------------------------------- response models


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    name: str | None


class OrgMembershipOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    role: MemberRole


class MeOut(BaseModel):
    user: UserOut
    active_org: OrgMembershipOut | None
    """None until the person creates or joins a company."""
    orgs: list[OrgMembershipOut]
    permissions: list[Permission]
    """What the person may do in the active company (D5)."""
    is_demo: bool


class AuthConfigOut(BaseModel):
    demo_login: bool
    """True only when ENVIRONMENT=dev (D4)."""
    dev_outbox: bool
    demo_roles: list[MemberRole]


class MessageOut(BaseModel):
    message: str


class MagicLinkRequest(BaseModel):
    email: str = Field(max_length=254, pattern=EMAIL_PATTERN)
    next: str | None = Field(default=None, max_length=500)
    """Where to go after signing in (a path on our website, e.g. an invite)."""


class TokenBody(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class MagicLinkInfo(BaseModel):
    status: Literal["valid", "expired", "used", "unknown"]
    email: str | None


class VerifyOut(BaseModel):
    me: MeOut
    next_path: str | None


class SwitchOrgRequest(BaseModel):
    org_id: uuid.UUID


class CreateOrgRequest(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    your_name: str | None = Field(default=None, min_length=1, max_length=80)


class UpdateMeRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)


# ---------------------------------------------------------------- helpers


async def build_me(
    s: AsyncSession, *, user_id: uuid.UUID, session_id: uuid.UUID, is_demo: bool
) -> MeOut:
    """The person, their companies and their permissions in the active one."""
    user = await s.get(User, user_id)
    assert user is not None
    active_org_id = await s.scalar(
        select(UserSession.active_org_id).where(UserSession.id == session_id)
    )
    memberships = await user_memberships(s, user_id)
    orgs = [
        OrgMembershipOut(id=m.org_id, name=m.org_name, slug=m.org_slug, role=MemberRole(m.role))
        for m in memberships
    ]
    active = next((o for o in orgs if o.id == active_org_id), None)
    if active is None and active_org_id is not None:
        # Removed from that company (D15 d): forget it on this session.
        await s.execute(
            update(UserSession).where(UserSession.id == session_id).values(active_org_id=None)
        )
    return MeOut(
        user=UserOut(id=user.id, email=user.email, name=user.name),
        active_org=active,
        orgs=orgs,
        permissions=[Permission(p) for p in permissions_for(active.role)] if active else [],
        is_demo=is_demo,
    )


async def me_for(sessions: SessionMaker, auth: AuthContext) -> MeOut:
    async with platform_session(sessions) as s:
        return await build_me(
            s, user_id=auth.user_id, session_id=auth.session_id, is_demo=auth.is_demo
        )


def _link_error(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=400, detail={"code": code, "message": message})


# ---------------------------------------------------------------- endpoints


@router.get("/v1/auth/config", response_model=AuthConfigOut)
async def auth_config(settings: Settings) -> AuthConfigOut:
    return AuthConfigOut(
        demo_login=settings.demo_enabled,
        dev_outbox=settings.demo_enabled,
        demo_roles=list(MemberRole) if settings.demo_enabled else [],
    )


@router.post("/v1/auth/magic-link", response_model=MessageOut, status_code=202)
async def request_magic_link(
    body: MagicLinkRequest, request: Request, settings: Settings, sessions: Sessions
) -> MessageOut:
    """Email a one-time sign-in link (D2). The answer never reveals whether an account exists."""
    email = normalise_email(body.email)
    ip = client_ip(request)
    hour_ago = func.now() - dt.timedelta(hours=1)
    async with platform_session(sessions) as s:
        per_email = await s.scalar(
            select(func.count())
            .select_from(LoginToken)
            .where(LoginToken.email == email, LoginToken.created_at > hour_ago)
        )
        per_ip = (
            await s.scalar(
                select(func.count())
                .select_from(LoginToken)
                .where(LoginToken.requested_ip == ip, LoginToken.created_at > hour_ago)
            )
            if ip
            else 0
        )
        if (per_email or 0) >= MAGIC_LINKS_PER_EMAIL_PER_HOUR or (
            per_ip or 0
        ) >= MAGIC_LINKS_PER_IP_PER_HOUR:
            raise HTTPException(
                status_code=429,
                detail={
                    "code": "too_many_requests",
                    "message": "Too many sign-in links were requested. Try again in an hour.",
                },
            )
        token, token_hash = new_token()
        s.add(
            LoginToken(
                email=email,
                token_hash=token_hash,
                next_path=safe_next_path(body.next),
                requested_ip=ip,
                expires_at=func.now() + MAGIC_LINK_TTL,
            )
        )
        link = f"{settings.web_base_url.rstrip('/')}/auth/verify?token={token}"
        subject, text_body = magic_link_email(link)
        await send_email(s, settings, to=email, subject=subject, body=text_body, kind="magic_link")
    return MessageOut(message="If that address can receive email, a sign-in link is on its way.")


@router.post("/v1/auth/magic-link/inspect", response_model=MagicLinkInfo)
async def inspect_magic_link(body: TokenBody, sessions: Sessions) -> MagicLinkInfo:
    """For the 'Sign in as …' page (D14). Looks only; doesn't use the link up."""
    async with platform_session(sessions) as s:
        row = (
            await s.execute(
                select(
                    LoginToken.email, LoginToken.used_at, LoginToken.expires_at > func.now()
                ).where(LoginToken.token_hash == hash_token(body.token))
            )
        ).first()
    if row is None:
        return MagicLinkInfo(status="unknown", email=None)
    email, used_at, fresh = row
    if used_at is not None:
        return MagicLinkInfo(status="used", email=email)
    if not fresh:
        return MagicLinkInfo(status="expired", email=email)
    return MagicLinkInfo(status="valid", email=email)


@router.post("/v1/auth/verify", response_model=VerifyOut)
async def verify_magic_link(
    body: TokenBody, request: Request, response: Response, settings: Settings, sessions: Sessions
) -> VerifyOut:
    """Use the link once: create the account if new, start a session, set the cookie."""
    async with platform_session(sessions) as s:
        row = (
            await s.execute(
                select(LoginToken, LoginToken.expires_at > func.now())
                .where(LoginToken.token_hash == hash_token(body.token))
                .with_for_update()
            )
        ).first()
        if row is None:
            raise _link_error("invalid_link", "This sign-in link isn't valid.")
        login, fresh = row
        if login.used_at is not None:
            raise _link_error("link_used", "This sign-in link was already used. Ask for a new one.")
        if not fresh:
            raise _link_error("link_expired", "This sign-in link has expired. Ask for a new one.")
        login.used_at = func.now()
        user_id = await get_or_create_user(s, login.email)
        member_of = [m.org_id for m in await user_memberships(s, user_id)]
        previous = await s.scalar(
            select(UserSession.active_org_id)
            .where(UserSession.user_id == user_id, UserSession.active_org_id.is_not(None))
            .order_by(UserSession.created_at.desc())
            .limit(1)
        )
        active = previous if previous in member_of else (member_of[0] if member_of else None)
        ip = client_ip(request)
        token, session_id = await create_user_session(
            s, user_id=user_id, active_org_id=active, ip=ip, user_agent=user_agent(request)
        )
        await record_audit(
            s,
            org_id=None,
            actor_type="user",
            actor_id=str(user_id),
            action="auth.signed_in",
            metadata={"method": "magic_link"},
            ip=ip,
        )
        me = await build_me(s, user_id=user_id, session_id=session_id, is_demo=False)
        next_path = login.next_path
    set_session_cookie(response, settings, token)
    return VerifyOut(me=me, next_path=next_path)


@router.post("/v1/auth/logout", status_code=204)
async def logout(
    auth: OptionalAuth, response: Response, settings: Settings, sessions: Sessions
) -> None:
    """Ends this browser's session only (D11)."""
    if auth is not None:
        async with platform_session(sessions) as s:
            await s.execute(
                update(UserSession)
                .where(UserSession.id == auth.session_id)
                .values(revoked_at=func.now())
            )
    clear_session_cookie(response, settings)


@router.get("/v1/me", response_model=MeOut)
async def get_me(auth: Auth, sessions: Sessions) -> MeOut:
    return await me_for(sessions, auth)


@router.patch("/v1/me", response_model=MeOut)
async def update_me(body: UpdateMeRequest, auth: Auth, sessions: Sessions) -> MeOut:
    async with platform_session(sessions) as s:
        await s.execute(update(User).where(User.id == auth.user_id).values(name=body.name.strip()))
        return await build_me(
            s, user_id=auth.user_id, session_id=auth.session_id, is_demo=auth.is_demo
        )


@router.post("/v1/auth/active-org", response_model=MeOut)
async def switch_org(body: SwitchOrgRequest, auth: Auth, sessions: Sessions) -> MeOut:
    """The company switcher (T5)."""
    async with platform_session(sessions) as s:
        member_of = {m.org_id for m in await user_memberships(s, auth.user_id)}
        if body.org_id not in member_of:
            raise HTTPException(
                status_code=403,
                detail={"code": "not_a_member", "message": "You aren't in that company."},
            )
        await s.execute(
            update(UserSession)
            .where(UserSession.id == auth.session_id)
            .values(active_org_id=body.org_id)
        )
        return await build_me(
            s, user_id=auth.user_id, session_id=auth.session_id, is_demo=auth.is_demo
        )


@router.post("/v1/orgs", response_model=MeOut, status_code=201)
async def create_company(
    body: CreateOrgRequest, request: Request, auth: Auth, settings: Settings, sessions: Sessions
) -> MeOut:
    """Self-serve sign-up (D3): the creator becomes the company's Admin."""
    if body.your_name:
        async with platform_session(sessions) as s:
            await s.execute(
                update(User).where(User.id == auth.user_id).values(name=body.your_name.strip())
            )
    org_id = await create_org(
        sessions,
        settings,
        name=body.name.strip(),
        admin_user_id=auth.user_id,
        ip=client_ip(request),
    )
    async with platform_session(sessions) as s:
        await s.execute(
            update(UserSession)
            .where(UserSession.id == auth.session_id)
            .values(active_org_id=org_id)
        )
        return await build_me(
            s, user_id=auth.user_id, session_id=auth.session_id, is_demo=auth.is_demo
        )
