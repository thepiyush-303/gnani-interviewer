"""Per-organisation data keys stored in ``org_keys`` (ADR 0005).

Use inside a ``tenant_session`` for the org: row-level security means an org
can only ever load its own key.
"""

from __future__ import annotations

import uuid

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from interviewer_api.models import OrgKey
from interviewer_api.settings import ApiSettings
from interviewer_common.crypto import (
    FieldCipher,
    KeyNotFoundError,
    KeyProvider,
    LocalKeyProvider,
    decode_key,
    generate_key,
)


def key_provider_from_settings(settings: ApiSettings) -> KeyProvider:
    if settings.kek_b64 is None:
        raise RuntimeError("KEK_B64 is not set (run `make env` to generate local keys)")
    return LocalKeyProvider(decode_key(settings.kek_b64.get_secret_value()))


def blind_index_key_from_settings(settings: ApiSettings) -> bytes:
    if settings.blind_index_key_b64 is None:
        raise RuntimeError("BLIND_INDEX_KEY_B64 is not set (run `make env`)")
    return decode_key(settings.blind_index_key_b64.get_secret_value())


async def create_org_cipher(
    session: AsyncSession, provider: KeyProvider, org_id: uuid.UUID
) -> FieldCipher:
    dek = generate_key()
    session.add(OrgKey(org_id=org_id, wrapped_dek=provider.wrap(dek), kek_id=provider.kek_id))
    await session.flush()
    return FieldCipher(org_id, dek)


async def load_org_cipher(
    session: AsyncSession, provider: KeyProvider, org_id: uuid.UUID
) -> FieldCipher:
    row = await session.get(OrgKey, org_id)
    if row is None:
        raise KeyNotFoundError(f"no data key for org {org_id}")
    return FieldCipher(org_id, provider.unwrap(row.wrapped_dek))


async def shred_org_key(session: AsyncSession, org_id: uuid.UUID) -> None:
    """Crypto-shred: every value encrypted under this org's key becomes unreadable."""
    await session.execute(delete(OrgKey).where(OrgKey.org_id == org_id))
