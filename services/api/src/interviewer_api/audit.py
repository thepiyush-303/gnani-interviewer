"""Audit trail helper (idea.md SEC-03). Rows are append-only (ADR 0006)."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from interviewer_api.models import AuditLog

ActorType = Literal["user", "candidate", "system"]


async def record_audit(
    session: AsyncSession,
    *,
    org_id: uuid.UUID | None,
    actor_type: ActorType,
    actor_id: str | None,
    action: str,
    target_type: str | None = None,
    target_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    ip: str | None = None,
) -> None:
    """Write an audit row in the current transaction.

    A plain INSERT without RETURNING: Postgres applies the SELECT policy to rows
    returned by ``INSERT ... RETURNING``, and tenants may *write* platform-level
    events (``org_id`` NULL) that they may not *read*.
    """
    await session.execute(
        insert(AuditLog)
        .inline()  # no RETURNING: see docstring
        .values(
            org_id=org_id,
            actor_type=actor_type,
            actor_id=actor_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            meta=metadata or {},
            ip=ip,
        )
    )
