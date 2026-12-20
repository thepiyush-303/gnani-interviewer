"""The stand-in speech (D48), the report queue to the API, and the worker's settings."""

from __future__ import annotations

import json

import httpx
import numpy as np
import pytest
from livekit import rtc
from pydantic import ValidationError

from interviewer_agent.api_client import ApiClient, SessionEnded
from interviewer_agent.fake_speech import (
    SAMPLE_RATE,
    StandInSTT,
    stand_in_audio,
    stand_in_transcript,
)
from interviewer_agent.settings import AgentSettings
from interviewer_agent.speech import describe
from interviewer_common.voice import (
    BeginRequest,
    EndRequest,
    EventIn,
    SpeechSetup,
    TurnIn,
    UtteranceIn,
)

TOKEN = "x" * 64


def test_stand_in_voice_is_quiet_and_speech_paced() -> None:
    pcm = np.frombuffer(
        stand_in_audio("one two three four five six seven eight nine ten"), np.int16
    )
    assert len(pcm) == pytest.approx(SAMPLE_RATE * 3.2, rel=0.01)
    assert 0 < np.abs(pcm).max() < 0.15 * 32767  # soft, never clipping
    assert abs(int(pcm[0])) < 50 and abs(int(pcm[-1])) < 50  # faded in and out
    short = np.frombuffer(stand_in_audio("Hi"), np.int16)
    assert len(short) == pytest.approx(SAMPLE_RATE * 0.6, rel=0.01)


async def test_stand_in_transcript_says_how_long_the_speech_was() -> None:
    assert stand_in_transcript(0.4) == "(stand-in transcript: about 1 second of speech)"
    assert stand_in_transcript(4.6) == "(stand-in transcript: about 5 seconds of speech)"
    frame = rtc.AudioFrame(bytes(16000 * 2 * 3), 16000, 1, 16000 * 3)
    event = await StandInSTT().recognize(frame)
    assert event.alternatives[0].text == "(stand-in transcript: about 3 seconds of speech)"


class Recorder:
    def __init__(self, fail_first: int = 0, status: int = 200) -> None:
        self.calls: list[tuple[str, dict[str, object], str | None]] = []
        self.fail_first = fail_first
        self.status = status

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.fail_first:
            self.fail_first -= 1
            return httpx.Response(502)
        body = json.loads(request.content)
        self.calls.append((request.url.path, body, request.headers.get("authorization")))
        assert request.headers["content-type"] == "application/json"
        if request.url.path.endswith("/end"):
            return httpx.Response(200, json={"status": body["status"], "latency": {"turns": 1}})
        return httpx.Response(self.status, json={"ok": True})


def client(recorder: Recorder) -> ApiClient:
    return ApiClient("http://api.test/", TOKEN, "s1", transport=httpx.MockTransport(recorder))


async def test_reports_are_sent_in_order_then_the_end() -> None:
    rec = Recorder()
    api = client(rec)
    api.start()
    api.utterance(UtteranceIn(seq=0, speaker="agent", kind="intro", text="Hello."))
    api.turn(TurnIn(turn_no=0, voice_to_voice_ms=900))
    api.event(EventIn(type="ready_confirmed", clock_ms=10))
    out = await api.end(EndRequest(status="completed", reason="finished", clock_ms=1000))
    await api.aclose()
    prefix = "/internal/v1/voice/sessions/s1"
    assert [c[0] for c in rec.calls] == [
        f"{prefix}/utterances",
        f"{prefix}/turns",
        f"{prefix}/events",
        f"{prefix}/end",
    ]
    assert all(c[2] == f"Bearer {TOKEN}" for c in rec.calls)
    assert out.status == "completed" and out.latency.turns == 1


async def test_reports_retry_then_go_through(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_wait(_: float) -> None:
        return None

    monkeypatch.setattr("interviewer_agent.api_client.asyncio.sleep", no_wait)
    rec = Recorder(fail_first=2)
    api = client(rec)
    api.start()
    api.event(EventIn(type="heartbeat"))
    await api.flush()
    await api.aclose()
    assert len(rec.calls) == 1


async def test_an_ended_session_is_reported_once_and_not_retried() -> None:
    rec = Recorder(status=409)
    api = client(rec)
    api.start()
    api.event(EventIn(type="heartbeat"))
    await api.flush()
    assert len(rec.calls) == 1
    with pytest.raises(SessionEnded):
        await api.begin(
            BeginRequest(
                speech=SpeechSetup(
                    mode="fake", stt_model="a", tts_model="b", voice="c", language="en-IN"
                )
            )
        )
    await api.aclose()


def test_speech_mode_follows_the_gnani_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GNANI_API_KEY", raising=False)
    plain = AgentSettings(_env_file=None, gnani_api_key=None)  # type: ignore[call-arg]
    assert plain.resolved_speech_mode == "fake"
    assert describe(plain).mode == "fake"
    keyed = AgentSettings(_env_file=None, gnani_api_key="k")  # type: ignore[call-arg]
    assert keyed.resolved_speech_mode == "gnani"
    setup = describe(keyed)
    assert (setup.stt_model, setup.tts_model, setup.voice) == (
        "prisma-v3.0",
        "timbre-v3.0",
        "Avinash",
    )
    forced = AgentSettings(_env_file=None, speech_mode="fake", gnani_api_key="k")  # type: ignore[call-arg]
    assert forced.resolved_speech_mode == "fake"


def test_stand_in_refused_in_production() -> None:
    with pytest.raises(ValidationError, match="GNANI_API_KEY"):
        AgentSettings(_env_file=None, environment="prod", gnani_api_key=None)  # type: ignore[call-arg]
    AgentSettings(_env_file=None, environment="prod", gnani_api_key="k")  # type: ignore[call-arg]


def test_agent_token_must_be_set() -> None:
    with pytest.raises(RuntimeError, match="make env"):
        _ = AgentSettings(_env_file=None, agent_api_token="short").api_token  # type: ignore[call-arg]
    assert AgentSettings(_env_file=None, agent_api_token=TOKEN).api_token == TOKEN  # type: ignore[call-arg]
