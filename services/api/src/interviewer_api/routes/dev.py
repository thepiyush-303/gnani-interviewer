"""Development-only helpers (decisions.md Q15: D4, T3). To be removed later.

Every endpoint here answers 404 unless ENVIRONMENT=dev, so they don't exist in
test, staging or production deployments.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import select

from interviewer_api.accounts import create_user_session
from interviewer_api.audit import record_audit
from interviewer_api.db import SessionMaker, platform_session
from interviewer_api.demo import DEMO_ORG_ID, ensure_demo_company
from interviewer_api.deps import get_sessions, get_settings
from interviewer_api.models import EmailOutbox
from interviewer_api.permissions import MemberRole
from interviewer_api.routes.auth import MeOut, build_me
from interviewer_api.security import (
    client_ip,
    require_trusted_origin,
    set_session_cookie,
    user_agent,
)
from interviewer_api.settings import ApiSettings


def require_dev(request: Request) -> None:
    settings: ApiSettings = request.app.state.settings
    if not settings.demo_enabled:
        raise HTTPException(status_code=404, detail="Not Found")


router = APIRouter(
    prefix="/v1/dev",
    tags=["dev"],
    dependencies=[Depends(require_dev), Depends(require_trusted_origin)],
)

Settings = Annotated[ApiSettings, Depends(get_settings)]
Sessions = Annotated[SessionMaker, Depends(get_sessions)]


class DemoLoginRequest(BaseModel):
    role: MemberRole


class OutboxEmail(BaseModel):
    id: uuid.UUID
    to_email: str
    subject: str
    body_text: str
    kind: str
    created_at: dt.datetime


@router.post("/demo-login", response_model=MeOut)
async def demo_login(
    body: DemoLoginRequest,
    request: Request,
    response: Response,
    settings: Settings,
    sessions: Sessions,
) -> MeOut:
    """Sign in as a demo user of the given role, creating the demo company if needed."""
    user_ids = await ensure_demo_company(sessions, settings)
    user_id = user_ids[body.role]
    ip = client_ip(request)
    async with platform_session(sessions) as s:
        token, session_id = await create_user_session(
            s,
            user_id=user_id,
            active_org_id=DEMO_ORG_ID,
            is_demo=True,
            ip=ip,
            user_agent=user_agent(request),
        )
        await record_audit(
            s,
            org_id=None,
            actor_type="user",
            actor_id=str(user_id),
            action="auth.signed_in",
            metadata={"method": "demo", "role": body.role.value},
            ip=ip,
        )
        me = await build_me(s, user_id=user_id, session_id=session_id, is_demo=True)
    set_session_cookie(response, settings, token)
    return me


@router.get("/outbox", response_model=list[OutboxEmail])
async def outbox(sessions: Sessions) -> list[OutboxEmail]:
    """The latest 50 emails 'sent' (T3): this is how magic links arrive in development."""
    async with platform_session(sessions) as s:
        rows = (
            await s.scalars(select(EmailOutbox).order_by(EmailOutbox.created_at.desc()).limit(50))
        ).all()
    return [
        OutboxEmail(
            id=r.id,
            to_email=r.to_email,
            subject=r.subject,
            body_text=r.body_text,
            kind=r.kind,
            created_at=r.created_at,
        )
        for r in rows
    ]
