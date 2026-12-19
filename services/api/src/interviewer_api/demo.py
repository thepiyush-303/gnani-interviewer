"""The development-only demo company (decisions.md Q15: D3, D4).

"Demo Company" has one user per role and three interviews (draft, published,
closed), so every feature and every role limit can be tried without email
sign-in. It is created the first time a demo button is pressed, inside one
transaction guarded by an advisory lock, so two clicks at once can't create it
twice. The API refuses the demo endpoints unless ENVIRONMENT=dev, and the whole
feature is to be removed later.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select, text, update

from interviewer_api.accounts import get_or_create_user, insert_org
from interviewer_api.audit import record_audit
from interviewer_api.db import SessionMaker, tenant_session
from interviewer_api.interview_ops import close_interview, create_interview, publish_draft
from interviewer_api.models import Membership, Organization
from interviewer_api.permissions import MemberRole
from interviewer_api.settings import ApiSettings
from interviewer_common.library import build_plan_from_template

DEMO_ORG_ID = uuid.UUID("00000000-0000-4000-8000-00000000de30")
DEMO_ORG_NAME = "Demo Company"
DEMO_ORG_SLUG = "demo-company"

DEMO_USERS: dict[MemberRole, tuple[str, str]] = {
    MemberRole.ADMIN: ("admin@demo-company.example", "Asha Admin (demo)"),
    MemberRole.RECRUITER: ("recruiter@demo-company.example", "Ravi Recruiter (demo)"),
    MemberRole.HIRING_MANAGER: ("manager@demo-company.example", "Meera Manager (demo)"),
    MemberRole.VIEWER: ("viewer@demo-company.example", "Vikram Viewer (demo)"),
}

# (template, department, what to do with it)
DEMO_INTERVIEWS = (
    ("backend_engineer_sde2", "Engineering", "publish"),
    ("support_associate_l1", "Customer Support", "draft"),
    ("graduate_engineer_trainee", "Campus Hiring", "close"),
)


async def ensure_demo_company(
    sessions: SessionMaker, settings: ApiSettings
) -> dict[MemberRole, uuid.UUID]:
    """Create the demo company if it doesn't exist yet; return the demo user ids."""
    async with tenant_session(sessions, DEMO_ORG_ID) as s:
        await s.execute(text("SELECT pg_advisory_xact_lock(hashtext('interviewer.demo_seed'))"))
        user_ids = {
            role: await get_or_create_user(s, email, name)
            for role, (email, name) in DEMO_USERS.items()
        }
        exists = await s.scalar(select(Organization.id).where(Organization.id == DEMO_ORG_ID))
        if exists is None:
            await insert_org(
                s,
                settings,
                org_id=DEMO_ORG_ID,
                name=DEMO_ORG_NAME,
                slug=DEMO_ORG_SLUG,
                admin_user_id=user_ids[MemberRole.ADMIN],
            )
            for role in (MemberRole.RECRUITER, MemberRole.HIRING_MANAGER, MemberRole.VIEWER):
                s.add(Membership(org_id=DEMO_ORG_ID, user_id=user_ids[role], role=role.value))
            await s.flush()
            recruiter = user_ids[MemberRole.RECRUITER]
            for template_id, department, outcome in DEMO_INTERVIEWS:
                plan = build_plan_from_template(template_id).model_dump(mode="json")
                interview = await create_interview(
                    s,
                    org_id=DEMO_ORG_ID,
                    user_id=recruiter,
                    plan=plan,
                    department=department,
                    job_description=None,
                )
                if outcome in {"publish", "close"}:
                    await publish_draft(
                        s, interview, user_id=recruiter, revision=0, acknowledged=set()
                    )
                if outcome == "close":
                    await close_interview(s, interview, user_id=recruiter)
            await record_audit(
                s,
                org_id=DEMO_ORG_ID,
                actor_type="system",
                actor_id=None,
                action="demo.seeded",
                target_type="organization",
                target_id=str(DEMO_ORG_ID),
                metadata={"interviews": len(DEMO_INTERVIEWS)},
            )
        else:
            # Someone may have removed a demo user or changed a role while testing.
            have = {m.user_id: m.role for m in (await s.scalars(select(Membership))).all()}
            for role, user_id in user_ids.items():
                if user_id not in have:
                    s.add(Membership(org_id=DEMO_ORG_ID, user_id=user_id, role=role.value))
                elif have[user_id] != role.value:
                    await s.execute(
                        update(Membership)
                        .where(Membership.user_id == user_id)
                        .values(role=role.value)
                    )
    return user_ids
