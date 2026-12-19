"""People, sign-in sessions and companies (decisions.md Q15: D2, D3, D11, T1, T5)."""

from __future__ import annotations

import re
import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from interviewer_api.audit import record_audit
from interviewer_api.db import SessionMaker, tenant_session
from interviewer_api.keys import create_org_cipher, key_provider_from_settings
from interviewer_api.models import Membership, Organization, User, UserSession
from interviewer_api.permissions import MemberRole
from interviewer_api.security import new_token
from interviewer_api.settings import ApiSettings
from interviewer_common.settings import OrgSettings

_NON_SLUG = re.compile(r"[^a-z0-9]+")


def normalise_email(email: str) -> str:
    return email.strip().lower()


def slugify(name: str) -> str:
    base = _NON_SLUG.sub("-", name.lower()).strip("-")[:40] or "company"
    return f"{base}-{secrets.token_hex(3)}"


async def get_or_create_user(
    session: AsyncSession, email: str, name: str | None = None
) -> uuid.UUID:
    """Self-serve sign-up (D3): the first verified sign-in creates the account."""
    email = normalise_email(email)
    created: uuid.UUID | None = await session.scalar(
        insert(User)
        .values(email=email, name=name)
        .on_conflict_do_nothing(index_elements=[User.email])
        .returning(User.id)
    )
    if created is not None:
        return created
    existing: uuid.UUID | None = await session.scalar(select(User.id).where(User.email == email))
    assert existing is not None
    return existing


async def create_user_session(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    active_org_id: uuid.UUID | None,
    is_demo: bool = False,
    ip: str | None = None,
    user_agent: str | None = None,
) -> tuple[str, uuid.UUID]:
    """Start a signed-in session; returns the cookie value (only its hash is stored)."""
    token, token_hash = new_token()
    row = UserSession(
        user_id=user_id,
        token_hash=token_hash,
        active_org_id=active_org_id,
        is_demo=is_demo,
        ip=ip,
        user_agent=user_agent,
    )
    session.add(row)
    await session.flush()
    return token, row.id


async def insert_org(
    s: AsyncSession,
    settings: ApiSettings,
    *,
    org_id: uuid.UUID,
    name: str,
    admin_user_id: uuid.UUID,
    slug: str | None = None,
    ip: str | None = None,
) -> None:
    """Insert a company, its data key and its first Admin (D3).

    ``s`` must be a tenant session for ``org_id``: row-level security only lets a
    transaction create rows for the company it is scoped to.
    """
    provider = key_provider_from_settings(settings)
    s.add(
        Organization(
            id=org_id,
            name=name,
            slug=slug or slugify(name),
            settings=OrgSettings().model_dump(mode="json"),
        )
    )
    await s.flush()
    s.add(Membership(org_id=org_id, user_id=admin_user_id, role=MemberRole.ADMIN.value))
    await create_org_cipher(s, provider, org_id)
    for action, meta in (
        ("org.created", {"name": name}),
        ("team.member_added", {"user_id": str(admin_user_id), "role": MemberRole.ADMIN.value}),
    ):
        await record_audit(
            s,
            org_id=org_id,
            actor_type="user",
            actor_id=str(admin_user_id),
            action=action,
            target_type="organization",
            target_id=str(org_id),
            metadata=meta,
            ip=ip,
        )


async def create_org(
    sessions: SessionMaker,
    settings: ApiSettings,
    *,
    name: str,
    admin_user_id: uuid.UUID,
    ip: str | None = None,
) -> uuid.UUID:
    org_id = uuid.uuid4()
    async with tenant_session(sessions, org_id) as s:
        await insert_org(s, settings, org_id=org_id, name=name, admin_user_id=admin_user_id, ip=ip)
    return org_id
