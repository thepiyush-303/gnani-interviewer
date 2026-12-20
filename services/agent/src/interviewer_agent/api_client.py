"""The voice worker's calls to the API's internal endpoints (decisions.md Q19).

``begin`` and ``end`` are awaited. Everything in between (transcript lines, turn
timings, events, recording pieces) goes through a queue that one background task sends
in order, with retries, so a slow API never holds up the conversation.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import BaseModel

from interviewer_common.voice import (
    BeginRequest,
    EndRequest,
    EndResponse,
    EventIn,
    InterviewScript,
    TurnIn,
    UtteranceIn,
)

log = logging.getLogger("interviewer_agent.api")

RETRIES = 4
"""Attempts per report; then it is dropped and logged (the interview goes on)."""


class SessionEnded(Exception):
    """The API says this attempt is already over."""


@dataclass(frozen=True)
class RecordingPiece:
    """One 30-second Ogg/Opus piece of the recording (decisions.md D55)."""

    segment_no: int
    start_ms: int
    duration_ms: int
    audio: bytes

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.audio).hexdigest()


_Item = tuple[str, BaseModel] | RecordingPiece | None


class ApiClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        session_id: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=f"{base_url.rstrip('/')}/internal/v1/voice/sessions/{session_id}",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            timeout=httpx.Timeout(10.0),
            transport=transport,
        )
        self._queue: asyncio.Queue[_Item] = asyncio.Queue()
        self._sender: asyncio.Task[None] | None = None
        self.on_piece_lost: Callable[[RecordingPiece], None] | None = None
        """Called when a recording piece could not be delivered."""

    async def _post(self, path: str, body: BaseModel) -> dict[str, Any]:
        response = await self._http.post(path, content=body.model_dump_json())
        if response.status_code == 409:
            raise SessionEnded(path)
        response.raise_for_status()
        data: dict[str, Any] = response.json()
        return data

    async def begin(self, body: BeginRequest) -> InterviewScript:
        return InterviewScript.model_validate(await self._post("/begin", body))

    async def end(self, body: EndRequest) -> EndResponse:
        await self.flush()
        return EndResponse.model_validate(await self._post("/end", body))

    # ------------------------------------------------------------ queued reports

    def start(self) -> None:
        if self._sender is None:
            self._sender = asyncio.create_task(self._send_loop(), name="api-reports")

    def utterance(self, body: UtteranceIn) -> None:
        self._queue.put_nowait(("/utterances", body))

    def turn(self, body: TurnIn) -> None:
        self._queue.put_nowait(("/turns", body))

    def event(self, body: EventIn) -> None:
        self._queue.put_nowait(("/events", body))

    def recording_piece(self, piece: RecordingPiece) -> None:
        self._queue.put_nowait(piece)

    async def _put_piece(self, piece: RecordingPiece) -> None:
        response = await self._http.put(
            f"/recording/{piece.segment_no}",
            params={
                "start_ms": piece.start_ms,
                "duration_ms": piece.duration_ms,
                "sha256": piece.sha256,
            },
            content=piece.audio,
            headers={"Content-Type": "audio/ogg"},
        )
        if response.status_code == 409:
            raise SessionEnded(f"recording/{piece.segment_no}: {response.text}")
        response.raise_for_status()

    async def flush(self) -> None:
        """Wait until every queued report has been sent (or given up on)."""
        if self._sender is not None:
            await self._queue.join()

    async def _send_loop(self) -> None:
        while True:
            item = await self._queue.get()
            try:
                if item is None:
                    return
                if isinstance(item, RecordingPiece):
                    await self._send_piece(item)
                else:
                    path, body = item
                    await self._send_with_retries(path, body)
            finally:
                self._queue.task_done()

    async def _send_with_retries(self, path: str, body: BaseModel) -> None:
        for attempt in range(RETRIES):
            try:
                await self._post(path, body)
                return
            except SessionEnded:
                return
            except (httpx.HTTPError, ValueError) as exc:
                if attempt == RETRIES - 1:
                    log.error("dropped %s report after %d tries: %s", path, RETRIES, exc)
                    return
                await asyncio.sleep(0.5 * 2**attempt)

    async def _send_piece(self, piece: RecordingPiece) -> None:
        for attempt in range(RETRIES):
            try:
                await self._put_piece(piece)
                return
            except (SessionEnded, httpx.HTTPError) as exc:
                if isinstance(exc, SessionEnded) or attempt == RETRIES - 1:
                    log.error("recording piece %d not stored: %s", piece.segment_no, exc)
                    if self.on_piece_lost is not None:
                        self.on_piece_lost(piece)
                    return
                await asyncio.sleep(0.5 * 2**attempt)

    async def aclose(self) -> None:
        if self._sender is not None:
            self._queue.put_nowait(None)
            await self._sender
            self._sender = None
        await self._http.aclose()
