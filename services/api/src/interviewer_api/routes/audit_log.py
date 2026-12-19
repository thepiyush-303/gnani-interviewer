"""The company's audit log (idea.md SEC-03). Admin and Viewer/Auditor only (D12)."""

from __future__ import annotations

import datetime as dt
from typing import Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from sqlalchemy import Text, cast, select

from interviewer_api.deps import Auth, org_transaction
from interviewer_api.models import AuditLog, User
from interviewer_api.permissions import Permission

router = APIRouter(prefix="/v1/audit-logs", tags=["audit"])


class AuditEntry(BaseModel):
    id: int
    created_at: dt.datetime
    actor_type: str
    actor_id: str | None
    actor_email: str | None
    action: str
    target_type: str | None
    target_id: str | None
    metadata: dict[str, Any]
    ip: str | None


class AuditPage(BaseModel):
    entries: list[AuditEntry]
    next_before_id: int | None
    """Pass as ``before_id`` to get the next (older) page; None at the end."""


@router.get("", response_model=AuditPage)
async def list_audit_logs(
    request: Request,
    auth: Auth,
    limit: int = Query(default=50, ge=1, le=200),
    before_id: int | None = Query(default=None, ge=1),
) -> AuditPage:
    """Newest first. Row-level security limits this to the active company's events."""
    async with org_transaction(request, auth, Permission.AUDIT_READ) as tx:
        query = (
            select(AuditLog, User.email)
            .outerjoin(
                User,
                # Compare as text: actor_id is free text, so a cast could fail.
                (AuditLog.actor_type == "user") & (cast(User.id, Text) == AuditLog.actor_id),
            )
            .order_by(AuditLog.id.desc())
            .limit(limit + 1)
        )
        if before_id is not None:
            query = query.where(AuditLog.id < before_id)
        rows = (await tx.session.execute(query)).all()
    page = rows[:limit]
    return AuditPage(
        entries=[
            AuditEntry(
                id=log.id,
                created_at=log.created_at,
                actor_type=log.actor_type,
                actor_id=log.actor_id,
                actor_email=email,
                action=log.action,
                target_type=log.target_type,
                target_id=log.target_id,
                metadata=log.meta,
                ip=str(log.ip) if log.ip is not None else None,
            )
            for log, email in page
        ],
        next_before_id=page[-1][0].id if len(rows) > limit else None,
    )
