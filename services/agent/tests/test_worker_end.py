"""The worker always tells the API how an interview ended, even when the job is torn down."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from livekit import rtc

from interviewer_agent.script import InterviewDirector
from interviewer_agent.worker import InterviewRun
from interviewer_common.voice import (
    CandidatePreferences,
    EndRequest,
    EndResponse,
    InterviewScript,
    LatencySummary,
    ScriptQuestion,
)


def make_script() -> InterviewScript:
    return InterviewScript(
        session_id="s1",
        company="Acme",
        role="Backend Engineer",
        candidate_first_name="Asha",
        duration_min=10,
        questions=[ScriptQuestion(id="q1", text="Question 1?")],
        prefs=CandidatePreferences(),
        recording=False,
    )


class FakeApi:
    def __init__(self) -> None:
        self.ends: list[EndRequest] = []
        self.events: list[Any] = []

    def event(self, item: Any) -> None:
        self.events.append(item)

    async def end(self, body: EndRequest) -> EndResponse:
        await asyncio.sleep(0.05)  # a real request takes a moment
        self.ends.append(body)
        return EndResponse(status=body.status, latency=LatencySummary(turns=0))


class FakeParticipant:
    async def set_attributes(self, attributes: dict[str, str]) -> None:
        return None


class FakeSession:
    def __init__(self) -> None:
        self.shut = False

    def shutdown(self, drain: bool = True) -> None:
        self.shut = True


def make_run(remote: dict[str, Any]) -> tuple[InterviewRun, FakeApi, FakeSession]:
    room = SimpleNamespace(remote_participants=remote, local_participant=FakeParticipant())
    api, session = FakeApi(), FakeSession()
    run = InterviewRun(
        SimpleNamespace(room=room),  # type: ignore[arg-type]
        session,  # type: ignore[arg-type]
        InterviewDirector(make_script()),
        api,  # type: ignore[arg-type]
        "fake",
    )
    return run, api, session


async def test_shutdown_waits_for_the_end_report() -> None:
    run, api, _ = make_run({})
    run.mark_candidate_joined()
    await run.on_shutdown("room disconnected")
    assert [(e.status, e.reason) for e in api.ends] == [("interrupted", "candidate_left")]


async def test_shutdown_before_the_candidate_joins() -> None:
    run, api, _ = make_run({})
    await run.on_shutdown("room disconnected")
    assert [(e.status, e.reason) for e in api.ends] == [("interrupted", "candidate_never_joined")]


async def test_a_dropped_connection_ends_the_attempt_once() -> None:
    run, api, session = make_run({})
    run.mark_candidate_joined()
    gone = SimpleNamespace(
        identity=run.candidate, disconnect_reason=rtc.DisconnectReason.SIGNAL_CLOSE
    )
    run.on_participant_left(gone)  # type: ignore[arg-type]
    run.on_participant_left(gone)  # type: ignore[arg-type]
    await run.on_shutdown("room disconnected")  # arrives while the report is in flight
    assert [(e.status, e.reason) for e in api.ends] == [("interrupted", "candidate_left")]
    assert [e.payload for e in api.events if e.type == "candidate_left"] == [
        {"reason": "SIGNAL_CLOSE"}
    ]
    await asyncio.sleep(2.0)  # the closing pause, then the session stops
    assert session.shut


async def test_someone_else_leaving_changes_nothing() -> None:
    run, api, _ = make_run({})
    other = SimpleNamespace(identity="someone-else", disconnect_reason=None)
    run.on_participant_left(other)  # type: ignore[arg-type]
    await asyncio.sleep(0.1)
    assert api.ends == []
