"""Request context: who is signed in, and a transaction inside their company.

Every company-scoped endpoint follows the same shape::

    async with org_transaction(request, auth, Permission.INTERVIEWS_WRITE) as tx:
        ...  # tx.session sees only tx.org_id's rows (row-level security)

``org_transaction`` re-reads the person's role *inside* that transaction, so a
teammate removed a second ago is refused straight away (D15 d), and everything
the endpoint writes, audit rows included, commits or rolls back together.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from interviewer_api.audit import record_audit
from interviewer_api.db import SessionMaker, platform_session, tenant_session
from interviewer_api.models import Membership, User, UserSession
from interviewer_api.permissions import ROLE_PERMISSIONS, MemberRole, Permission
from interviewer_api.security import (
    SESSION_IDLE,
    SESSION_MAX,
    SESSION_TOUCH_EVERY,
    client_ip,
    cookie_name,
    hash_token,
)
from interviewer_api.settings import ApiSettings


def get_settings(request: Request) -> ApiSettings:
    settings: ApiSettings = request.app.state.settings
    return settings


def get_sessions(request: Request) -> SessionMaker:
    sessions: SessionMaker = request.app.state.sessions
    return sessions


@dataclass(frozen=True)
class AuthContext:
    session_id: uuid.UUID
    user_id: uuid.UUID
    email: str
    name: str | None
    active_org_id: uuid.UUID | None
    is_demo: bool
    ip: str | None


def _unauthenticated() -> HTTPException:
    return HTTPException(
        status_code=401, detail={"code": "not_signed_in", "message": "Please sign in."}
    )


async def optional_auth(request: Request) -> AuthContext | None:
    """The signed-in person, or None. Expired and revoked sessions count as signed out."""
    token = request.cookies.get(cookie_name(get_settings(request)))
    if not token:
        return None
    async with platform_session(get_sessions(request)) as s:
        row = (
            await s.execute(
                select(
                    UserSession.id,
                    UserSession.user_id,
                    UserSession.active_org_id,
                    UserSession.is_demo,
                    User.email,
                    User.name,
                )
                .join(User, User.id == UserSession.user_id)
                .where(
                    UserSession.token_hash == hash_token(token),
                    UserSession.revoked_at.is_(None),
                    UserSession.last_seen_at > func.now() - SESSION_IDLE,
                    UserSession.created_at > func.now() - SESSION_MAX,
                )
            )
        ).first()
        if row is None:
            return None
        await s.execute(
            update(UserSession)
            .where(
                UserSession.id == row.id,
                UserSession.last_seen_at < func.now() - SESSION_TOUCH_EVERY,
            )
            .values(last_seen_at=func.now())
        )
    return AuthContext(
        session_id=row.id,
        user_id=row.user_id,
        email=row.email,
        name=row.name,
        active_org_id=row.active_org_id,
        is_demo=row.is_demo,
        ip=client_ip(request),
    )


async def current_auth(
    auth: Annotated[AuthContext | None, Depends(optional_auth)],
) -> AuthContext:
    if auth is None:
        raise _unauthenticated()
    return auth


Auth = Annotated[AuthContext, Depends(current_auth)]
OptionalAuth = Annotated[AuthContext | None, Depends(optional_auth)]


@dataclass(frozen=True)
class MembershipRow:
    org_id: uuid.UUID
    org_name: str
    org_slug: str
    role: str


async def user_memberships(session: AsyncSession, user_id: uuid.UUID) -> list[MembershipRow]:
    """Every company the person belongs to (a cross-company lookup, migration 0002)."""
    rows = await session.execute(
        text("SELECT org_id, org_name, org_slug, role FROM app_user_memberships(:uid)"),
        {"uid": user_id},
    )
    return [MembershipRow(r.org_id, r.org_name, r.org_slug, r.role) for r in rows]


@dataclass
class OrgTx:
    session: AsyncSession
    auth: AuthContext
    org_id: uuid.UUID
    role: MemberRole

    def can(self, permission: Permission) -> bool:
        return permission in ROLE_PERMISSIONS[self.role]

    async def audit(
        self,
        action: str,
        *,
        target_type: str | None = None,
        target_id: str | uuid.UUID | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        await record_audit(
            self.session,
            org_id=self.org_id,
            actor_type="user",
            actor_id=str(self.auth.user_id),
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            metadata=metadata,
            ip=self.auth.ip,
        )


def forbidden(message: str = "Your role doesn't allow this.") -> HTTPException:
    return HTTPException(status_code=403, detail={"code": "forbidden", "message": message})


@asynccontextmanager
async def org_transaction(
    request: Request, auth: AuthContext, require: Permission
) -> AsyncIterator[OrgTx]:
    """A transaction scoped to the person's active company, after a permission check."""
    if auth.active_org_id is None:
        raise HTTPException(
            status_code=409,
            detail={"code": "no_active_org", "message": "Create or join a company first."},
        )
    async with tenant_session(get_sessions(request), auth.active_org_id) as session:
        role = await session.scalar(
            select(Membership.role).where(Membership.user_id == auth.user_id)
        )
        if role is None:
            raise HTTPException(
                status_code=403,
                detail={"code": "not_a_member", "message": "You are no longer in this company."},
            )
        tx = OrgTx(session=session, auth=auth, org_id=auth.active_org_id, role=MemberRole(role))
        if not tx.can(require):
            raise forbidden()
        yield tx
