"""The async path the API will use: tenant_session + encrypted candidates + audit."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from interviewer_api.audit import record_audit
from interviewer_api.db import make_engine, make_sessionmaker, platform_session, tenant_session
from interviewer_api.keys import (
    blind_index_key_from_settings,
    create_org_cipher,
    key_provider_from_settings,
    load_org_cipher,
    shred_org_key,
)
from interviewer_api.models import AuditLog, Candidate, Interview, Organization
from interviewer_api.settings import ApiSettings
from interviewer_common.crypto import KeyNotFoundError, blind_index, normalise_email

EMAIL_FIELD = "candidate.email"


async def test_encrypted_candidate_lifecycle(settings: ApiSettings) -> None:
    engine = make_engine(settings.database_url_app)
    sessions = make_sessionmaker(engine)
    provider = key_provider_from_settings(settings)
    bidx_key = blind_index_key_from_settings(settings)
    org = uuid.uuid4()
    email = normalise_email(" Asha@Example.com ")
    bidx = blind_index(bidx_key, email, field=EMAIL_FIELD)

    try:
        async with tenant_session(sessions, org) as s:
            s.add(Organization(id=org, name="Acme", slug=f"acme-{org.hex[:8]}"))
            await s.flush()
            cipher = await create_org_cipher(s, provider, org)
            s.add(
                Candidate(
                    org_id=org,
                    email_enc=cipher.encrypt(email, field=EMAIL_FIELD),
                    email_bidx=bidx,
                )
            )
            await record_audit(
                s, org_id=org, actor_type="system", actor_id=None, action="candidate.created"
            )

        async with tenant_session(sessions, org) as s:
            cand = (
                await s.execute(select(Candidate).where(Candidate.email_bidx == bidx))
            ).scalar_one()
            assert b"asha" not in cand.email_enc
            cipher = await load_org_cipher(s, provider, org)
            assert cipher.decrypt(cand.email_enc, field=EMAIL_FIELD) == "asha@example.com"
            audits = await s.scalar(
                select(func.count()).select_from(AuditLog).where(AuditLog.org_id == org)
            )
            assert audits == 1
            await shred_org_key(s, org)

        async with tenant_session(sessions, org) as s:
            with pytest.raises(KeyNotFoundError):
                await load_org_cipher(s, provider, org)
    finally:
        await engine.dispose()


async def test_tenant_session_isolation(settings: ApiSettings) -> None:
    engine = make_engine(settings.database_url_app)
    sessions = make_sessionmaker(engine)
    a, b = uuid.uuid4(), uuid.uuid4()
    try:
        for org in (a, b):
            async with tenant_session(sessions, org) as s:
                s.add(Organization(id=org, name="Org", slug=f"org-{org.hex[:8]}"))
                await s.flush()
                s.add(
                    Interview(
                        org_id=org, title="Role", role_family="customer_support", level="support_l1"
                    )
                )
        async with tenant_session(sessions, a) as s:
            orgs_seen = set(
                (await s.execute(select(Interview.org_id).where(Interview.org_id.in_([a, b]))))
                .scalars()
                .all()
            )
            assert orgs_seen == {a}
        async with platform_session(sessions) as s:
            assert (await s.execute(select(Interview).where(Interview.org_id == a))).first() is None
        # The setting is transaction-local: a pooled connection carries no org context afterwards.
        async with platform_session(sessions) as s:
            setting = await s.scalar(select(func.current_setting("app.org_id", True)))
            assert setting in (None, "")
    finally:
        await engine.dispose()


async def test_platform_audit_event_is_allowed(settings: ApiSettings) -> None:
    engine = make_engine(settings.database_url_app)
    sessions = make_sessionmaker(engine)
    try:
        async with platform_session(sessions) as s:
            await record_audit(
                s, org_id=None, actor_type="system", actor_id=None, action="login.failed"
            )
    finally:
        await engine.dispose()
