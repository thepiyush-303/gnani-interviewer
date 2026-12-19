"""Database engine and tenant-scoped sessions (ADR 0004).

Every tenant table has a row-level security policy that compares ``org_id``
with the ``app.org_id`` setting. ``tenant_session`` sets it for exactly one
transaction (``set_config(..., is_local => true)``), so a pooled connection can
never leak one organisation's context into the next request.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

SessionMaker = async_sessionmaker[AsyncSession]


def make_engine(url: str) -> AsyncEngine:
    return create_async_engine(url, pool_pre_ping=True)


def make_sessionmaker(engine: AsyncEngine) -> SessionMaker:
    return async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def tenant_session(sessions: SessionMaker, org_id: uuid.UUID) -> AsyncIterator[AsyncSession]:
    """A transaction in which only ``org_id``'s rows are visible or writable."""
    async with sessions() as session, session.begin():
        await session.execute(
            text("SELECT set_config('app.org_id', :org_id, true)"), {"org_id": str(org_id)}
        )
        yield session


@asynccontextmanager
async def platform_session(sessions: SessionMaker) -> AsyncIterator[AsyncSession]:
    """A transaction with no org context: tenant tables appear empty."""
    async with sessions() as session, session.begin():
        yield session
