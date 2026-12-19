"""The company and its team (decisions.md Q15: D5, D15 a/d, T5)."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, text, update

from interviewer_api.accounts import normalise_email
from interviewer_api.audit import record_audit
from interviewer_api.db import SessionMaker, platform_session, tenant_session
from interviewer_api.deps import Auth, get_sessions, get_settings, org_transaction
from interviewer_api.mailer import send_email, team_invite_email
from interviewer_api.models import Membership, Organization, TeamInvite, User, UserSession
from interviewer_api.permissions import MemberRole, Permission
from interviewer_api.routes.auth import EMAIL_PATTERN, MeOut, TokenBody, build_me
from interviewer_api.security import (
    INVITE_TTL,
    hash_token,
    new_token,
    require_trusted_origin,
)
from interviewer_api.settings import ApiSettings
from interviewer_common.settings import OrgSettings

router = APIRouter(tags=["team"], dependencies=[Depends(require_trusted_origin)])

Settings = Annotated[ApiSettings, Depends(get_settings)]
Sessions = Annotated[SessionMaker, Depends(get_sessions)]


class OrgOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    settings: OrgSettings
    created_at: dt.datetime


class UpdateOrgRequest(BaseModel):
    name: str = Field(min_length=2, max_length=80)


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    name: str | None
    role: MemberRole
    joined_at: dt.datetime


class ChangeRoleRequest(BaseModel):
    role: MemberRole


class InviteRequest(BaseModel):
    email: str = Field(max_length=254, pattern=EMAIL_PATTERN)
    role: MemberRole


class InviteOut(BaseModel):
    id: uuid.UUID
    email: str
    role: MemberRole
    invited_by_email: str | None
    created_at: dt.datetime
    expires_at: dt.datetime


class InviteInfo(BaseModel):
    status: Literal["valid", "expired", "accepted", "revoked", "unknown"]
    org_name: str | None = None
    email: str | None = None
    role: MemberRole | None = None


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


# ---------------------------------------------------------------- company


@router.get("/v1/org", response_model=OrgOut)
async def get_org(request: Request, auth: Auth) -> OrgOut:
    async with org_transaction(request, auth, Permission.TEAM_READ) as tx:
        org = await tx.session.get(Organization, tx.org_id)
        assert org is not None
        return OrgOut(
            id=org.id,
            name=org.name,
            slug=org.slug,
            settings=OrgSettings.model_validate(org.settings),
            created_at=org.created_at,
        )


@router.patch("/v1/org", response_model=OrgOut)
async def update_org(body: UpdateOrgRequest, request: Request, auth: Auth) -> OrgOut:
    async with org_transaction(request, auth, Permission.ORG_MANAGE) as tx:
        org = await tx.session.get(Organization, tx.org_id)
        assert org is not None
        old = org.name
        org.name = body.name.strip()
        await tx.audit(
            "org.renamed",
            target_type="organization",
            target_id=org.id,
            metadata={"from": old, "to": org.name},
        )
        await tx.session.flush()
        return OrgOut(
            id=org.id,
            name=org.name,
            slug=org.slug,
            settings=OrgSettings.model_validate(org.settings),
            created_at=org.created_at,
        )


# ---------------------------------------------------------------- members


@router.get("/v1/team/members", response_model=list[MemberOut])
async def list_members(request: Request, auth: Auth) -> list[MemberOut]:
    async with org_transaction(request, auth, Permission.TEAM_READ) as tx:
        rows = await tx.session.execute(
            select(
                Membership.user_id, User.email, User.name, Membership.role, Membership.created_at
            )
            .join(User, User.id == Membership.user_id)
            .order_by(Membership.created_at)
        )
        return [
            MemberOut(
                user_id=r.user_id,
                email=r.email,
                name=r.name,
                role=MemberRole(r.role),
                joined_at=r.created_at,
            )
            for r in rows
        ]


async def _admin_count(tx_session: Any) -> int:
    count = await tx_session.scalar(
        select(func.count())
        .select_from(Membership)
        .where(Membership.role == MemberRole.ADMIN.value)
    )
    return int(count or 0)


@router.patch("/v1/team/members/{user_id}", response_model=MemberOut)
async def change_role(
    user_id: uuid.UUID, body: ChangeRoleRequest, request: Request, auth: Auth
) -> MemberOut:
    async with org_transaction(request, auth, Permission.TEAM_MANAGE) as tx:
        # Lock the company's memberships so two admins can't demote each other at once.
        await tx.session.execute(select(Membership.user_id).with_for_update())
        row = (
            await tx.session.execute(
                select(Membership, User.email, User.name)
                .join(User, User.id == Membership.user_id)
                .where(Membership.user_id == user_id)
            )
        ).first()
        if row is None:
            raise _error(404, "not_found", "That person isn't in this company.")
        membership, email, name = row
        old = membership.role
        if (
            old == MemberRole.ADMIN.value
            and body.role != MemberRole.ADMIN
            and await _admin_count(tx.session) <= 1
        ):
            raise _error(409, "last_admin", "A company needs at least one Admin.")
        membership.role = body.role.value
        await tx.audit(
            "team.role_changed",
            target_type="user",
            target_id=user_id,
            metadata={"from": old, "to": body.role.value},
        )
        await tx.session.flush()
        return MemberOut(
            user_id=user_id, email=email, name=name, role=body.role, joined_at=membership.created_at
        )


@router.delete("/v1/team/members/{user_id}", status_code=204)
async def remove_member(
    user_id: uuid.UUID, request: Request, auth: Auth, sessions: Sessions
) -> None:
    async with org_transaction(request, auth, Permission.TEAM_MANAGE) as tx:
        await tx.session.execute(select(Membership.user_id).with_for_update())
        role = await tx.session.scalar(select(Membership.role).where(Membership.user_id == user_id))
        if role is None:
            raise _error(404, "not_found", "That person isn't in this company.")
        if role == MemberRole.ADMIN.value and await _admin_count(tx.session) <= 1:
            raise _error(409, "last_admin", "A company needs at least one Admin.")
        await tx.session.execute(delete(Membership).where(Membership.user_id == user_id))
        await tx.audit(
            "team.member_removed", target_type="user", target_id=user_id, metadata={"role": role}
        )
        org_id = tx.org_id
    # D15 d: their sessions stop pointing at this company. Every request also re-checks
    # membership, so access ends even before this runs.
    async with platform_session(sessions) as s:
        await s.execute(
            update(UserSession)
            .where(UserSession.user_id == user_id, UserSession.active_org_id == org_id)
            .values(active_org_id=None)
        )


# ---------------------------------------------------------------- invites


@router.get("/v1/team/invites", response_model=list[InviteOut])
async def list_invites(request: Request, auth: Auth) -> list[InviteOut]:
    """Pending invitations (not accepted, revoked or expired)."""
    async with org_transaction(request, auth, Permission.TEAM_READ) as tx:
        rows = await tx.session.execute(
            select(TeamInvite, User.email)
            .outerjoin(User, User.id == TeamInvite.invited_by)
            .where(
                TeamInvite.accepted_at.is_(None),
                TeamInvite.revoked_at.is_(None),
                TeamInvite.expires_at > func.now(),
            )
            .order_by(TeamInvite.created_at.desc())
        )
        return [
            InviteOut(
                id=i.id,
                email=i.email,
                role=MemberRole(i.role),
                invited_by_email=inviter,
                created_at=i.created_at,
                expires_at=i.expires_at,
            )
            for i, inviter in rows
        ]


@router.post("/v1/team/invites", response_model=InviteOut, status_code=201)
async def invite(
    body: InviteRequest, request: Request, auth: Auth, settings: Settings
) -> InviteOut:
    email = normalise_email(body.email)
    async with org_transaction(request, auth, Permission.TEAM_MANAGE) as tx:
        already = await tx.session.scalar(
            select(Membership.user_id)
            .join(User, User.id == Membership.user_id)
            .where(User.email == email)
        )
        if already is not None:
            raise _error(409, "already_member", "That person is already in this company.")
        # Re-inviting replaces any earlier pending invitation for the same address.
        await tx.session.execute(
            update(TeamInvite)
            .where(
                TeamInvite.email == email,
                TeamInvite.accepted_at.is_(None),
                TeamInvite.revoked_at.is_(None),
            )
            .values(revoked_at=func.now())
        )
        token, token_hash = new_token()
        row = TeamInvite(
            org_id=tx.org_id,
            email=email,
            role=body.role.value,
            token_hash=token_hash,
            invited_by=auth.user_id,
            expires_at=func.now() + INVITE_TTL,
        )
        tx.session.add(row)
        await tx.session.flush()
        await tx.session.refresh(row, ["created_at", "expires_at"])
        org = await tx.session.get(Organization, tx.org_id)
        assert org is not None
        link = f"{settings.web_base_url.rstrip('/')}/invite?token={token}"
        subject, text_body = team_invite_email(
            org_name=org.name, inviter=auth.name or auth.email, role=body.role.value, link=link
        )
        await send_email(
            tx.session, settings, to=email, subject=subject, body=text_body, kind="team_invite"
        )
        await tx.audit(
            "team.invited",
            target_type="team_invite",
            target_id=row.id,
            metadata={"email": email, "role": body.role.value},
        )
        return InviteOut(
            id=row.id,
            email=email,
            role=body.role,
            invited_by_email=auth.email,
            created_at=row.created_at,
            expires_at=row.expires_at,
        )


@router.delete("/v1/team/invites/{invite_id}", status_code=204)
async def revoke_invite(invite_id: uuid.UUID, request: Request, auth: Auth) -> None:
    async with org_transaction(request, auth, Permission.TEAM_MANAGE) as tx:
        result = await tx.session.execute(
            update(TeamInvite)
            .where(
                TeamInvite.id == invite_id,
                TeamInvite.accepted_at.is_(None),
                TeamInvite.revoked_at.is_(None),
            )
            .values(revoked_at=func.now())
        )
        if result.rowcount == 0:  # type: ignore[attr-defined]
            raise _error(404, "not_found", "No pending invitation with that id.")
        await tx.audit("team.invite_revoked", target_type="team_invite", target_id=invite_id)


async def _find_invite(sessions: SessionMaker, token: str) -> Any:
    """A cross-company lookup by token (migration 0002): the invitee isn't a member yet."""
    async with platform_session(sessions) as s:
        return (
            await s.execute(
                text(
                    "SELECT id, org_id, org_name, email, role, expires_at, accepted_at, "
                    "revoked_at, expires_at > now() AS fresh FROM app_find_team_invite(:h)"
                ),
                {"h": hash_token(token)},
            )
        ).first()


def _invite_status(row: Any) -> Literal["valid", "expired", "accepted", "revoked", "unknown"]:
    if row is None:
        return "unknown"
    if row.accepted_at is not None:
        return "accepted"
    if row.revoked_at is not None:
        return "revoked"
    if not row.fresh:
        return "expired"
    return "valid"


@router.post("/v1/team/invites/inspect", response_model=InviteInfo)
async def inspect_invite(body: TokenBody, sessions: Sessions) -> InviteInfo:
    """For the invitation page: which company, which address, which role. Needs no sign-in."""
    row = await _find_invite(sessions, body.token)
    status = _invite_status(row)
    if row is None:
        return InviteInfo(status=status)
    return InviteInfo(
        status=status, org_name=row.org_name, email=row.email, role=MemberRole(row.role)
    )


@router.post("/v1/team/invites/accept", response_model=MeOut)
async def accept_invite(body: TokenBody, auth: Auth, sessions: Sessions) -> MeOut:
    """Join the company. Only the invited address may accept."""
    row = await _find_invite(sessions, body.token)
    status = _invite_status(row)
    if status != "valid":
        raise _error(400, f"invite_{status}", f"This invitation is {status}.")
    if row.email != auth.email:
        raise _error(
            403,
            "wrong_account",
            f"This invitation is for {row.email}. Sign in with that address to accept it.",
        )
    async with tenant_session(sessions, row.org_id) as s:
        marked = await s.execute(
            update(TeamInvite)
            .where(
                TeamInvite.id == row.id,
                TeamInvite.accepted_at.is_(None),
                TeamInvite.revoked_at.is_(None),
            )
            .values(accepted_at=func.now(), accepted_by=auth.user_id)
        )
        if marked.rowcount == 0:  # type: ignore[attr-defined]  # accepted a moment ago
            raise _error(400, "invite_accepted", "This invitation is accepted.")
        existing = await s.scalar(select(Membership.role).where(Membership.user_id == auth.user_id))
        if existing is None:
            s.add(Membership(org_id=row.org_id, user_id=auth.user_id, role=row.role))
        await record_audit(
            s,
            org_id=row.org_id,
            actor_type="user",
            actor_id=str(auth.user_id),
            action="team.invite_accepted",
            target_type="team_invite",
            target_id=str(row.id),
            metadata={"role": row.role, "already_member": existing is not None},
            ip=auth.ip,
        )
    async with platform_session(sessions) as s:
        await s.execute(
            update(UserSession)
            .where(UserSession.id == auth.session_id)
            .values(active_org_id=row.org_id)
        )
        return await build_me(
            s, user_id=auth.user_id, session_id=auth.session_id, is_demo=auth.is_demo
        )
