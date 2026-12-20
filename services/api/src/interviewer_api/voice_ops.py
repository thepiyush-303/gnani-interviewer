"""The API's side of the voice room (Phase 3a, decisions.md Q19).

The API never carries audio. It asks LiveKit for a room and exactly one interviewer
in it (explicit dispatch, idea.md CONV-01), and gives the candidate's browser a
short-lived pass for that room. Tests put a stand-in on ``app.state.livekit``.
"""

from __future__ import annotations

import datetime as dt
import hmac
import logging
import uuid
from typing import Protocol

from fastapi import Request
from livekit import api as lk
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from interviewer_api.models import SessionTurn
from interviewer_api.settings import ApiSettings
from interviewer_common.voice import DispatchMetadata, LatencySummary, percentile

log = logging.getLogger(__name__)

ROOM_PASS_TTL = dt.timedelta(minutes=10)
"""Only needed to connect; LiveKit refreshes it while the candidate stays connected."""
ROOM_EMPTY_TIMEOUT_S = 120
DISPATCH_GRACE = dt.timedelta(minutes=2)
"""A dispatched room whose interviewer hasn't begun within this is dispatched again,
and a live interview the worker hasn't reported on within this stops counting
towards the live-interview limit."""


class LiveKitError(Exception):
    """LiveKit couldn't be reached or refused the request."""


class LiveKitGateway(Protocol):
    async def open_room(self, room: str, metadata: DispatchMetadata) -> None:
        """Create the room if needed and dispatch one interviewer into it."""
        ...

    def room_pass(self, *, room: str, identity: str, name: str) -> str: ...


class LiveKitServer:
    """The real gateway, using LiveKit's server API."""

    def __init__(self, settings: ApiSettings) -> None:
        self._settings = settings

    def _client(self) -> lk.LiveKitAPI:
        return lk.LiveKitAPI(
            url=self._settings.livekit_url,
            api_key=self._settings.livekit_api_key,
            api_secret=self._settings.livekit_api_secret.get_secret_value(),
        )

    async def open_room(self, room: str, metadata: DispatchMetadata) -> None:
        agent = self._settings.livekit_agent_name
        try:
            async with self._client() as client:
                await client.room.create_room(
                    lk.CreateRoomRequest(
                        name=room, empty_timeout=ROOM_EMPTY_TIMEOUT_S, max_participants=3
                    )
                )
                existing = await client.agent_dispatch.list_dispatch(room_name=room)
                if any(d.agent_name == agent for d in existing):
                    return
                await client.agent_dispatch.create_dispatch(
                    lk.CreateAgentDispatchRequest(
                        agent_name=agent, room=room, metadata=metadata.model_dump_json()
                    )
                )
        except Exception as exc:  # network errors, Twirp errors: all mean "not now"
            log.warning("livekit open_room failed: %s", type(exc).__name__)
            raise LiveKitError(str(exc)) from exc

    def room_pass(self, *, room: str, identity: str, name: str) -> str:
        token = (
            lk.AccessToken(
                self._settings.livekit_api_key,
                self._settings.livekit_api_secret.get_secret_value(),
            )
            .with_identity(identity)
            .with_name(name)
            .with_ttl(ROOM_PASS_TTL)
            .with_grants(
                lk.VideoGrants(
                    room_join=True,
                    room=room,
                    can_publish=True,
                    can_subscribe=True,
                    can_publish_data=True,
                    can_publish_sources=["microphone"],
                )
            )
        )
        return token.to_jwt()


def livekit_gateway(request: Request) -> LiveKitGateway:
    stand_in: LiveKitGateway | None = request.app.state.livekit
    if stand_in is not None:
        return stand_in
    return LiveKitServer(request.app.state.settings)


def public_livekit_url(settings: ApiSettings) -> str:
    return settings.livekit_public_url or settings.livekit_url


def agent_token_ok(settings: ApiSettings, presented: str | None) -> bool:
    """The voice worker's shared secret, compared in constant time. Too short = unset."""
    expected = settings.agent_api_token.get_secret_value() if settings.agent_api_token else ""
    if len(expected) < 32 or not presented:
        return False
    return hmac.compare_digest(expected.encode(), presented.encode())


async def latency_summary(s: AsyncSession, session_id: uuid.UUID) -> LatencySummary:
    """Voice-to-voice and stage timings over an attempt's turns (OBS-01)."""
    rows = (
        await s.execute(
            select(
                SessionTurn.voice_to_voice_ms,
                SessionTurn.end_of_turn_ms,
                SessionTurn.transcription_ms,
                SessionTurn.tts_first_audio_ms,
            ).where(SessionTurn.session_id == session_id)
        )
    ).all()

    def column(i: int) -> list[int]:
        return [value for r in rows if (value := r[i]) is not None]

    v2v = column(0)
    return LatencySummary(
        turns=len(rows),
        voice_to_voice_p50_ms=percentile(v2v, 50),
        voice_to_voice_p95_ms=percentile(v2v, 95),
        end_of_turn_p50_ms=percentile(column(1), 50),
        transcription_p50_ms=percentile(column(2), 50),
        tts_first_audio_p50_ms=percentile(column(3), 50),
    )
