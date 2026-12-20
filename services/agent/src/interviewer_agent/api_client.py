"""The voice worker's calls to the API's internal endpoints (decisions.md Q19).

``begin`` and ``end`` are awaited. Everything in between (transcript lines, turn
timings, events) goes through a queue that one background task sends in order, with
retries, so a slow API never holds up the conversation.
"""

from __future__ import annotations

import asyncio
import logging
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
        self._queue: asyncio.Queue[tuple[str, BaseModel] | None] = asyncio.Queue()
        self._sender: asyncio.Task[None] | None = None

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

    async def aclose(self) -> None:
        if self._sender is not None:
            self._queue.put_nowait(None)
            await self._sender
            self._sender = None
        await self._http.aclose()
