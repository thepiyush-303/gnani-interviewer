"""The voice interview, API side (Phase 3a, decisions.md Q19): joining the room, the
voice worker's internal endpoints, the live-interview limit and the finished page."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from tests.conftest import ClientFactory, Db, _client_factory, owner_conn, sign_up_company
from tests.test_candidates import GOOD_PREFLIGHT, add_candidate, consent, published_interview

from interviewer_api.main import create_app
from interviewer_api.settings import ApiSettings
from interviewer_api.voice_ops import LiveKitError
from interviewer_common.crypto import LocalKeyProvider, decode_key
from interviewer_common.voice import DispatchMetadata, percentile

AGENT_TOKEN = "t" * 64
SPEECH = {
    "mode": "fake",
    "stt_model": "stand-in",
    "tts_model": "stand-in",
    "voice": "stand-in",
    "language": "en-IN",
}


@dataclass
class StandInLiveKit:
    """Records what the API asks of LiveKit; can be told to fail."""

    opened: list[tuple[str, DispatchMetadata]] = field(default_factory=list)
    fail: bool = False

    async def open_room(self, room: str, metadata: DispatchMetadata) -> None:
        if self.fail:
            raise LiveKitError("down")
        self.opened.append((room, metadata))

    def room_pass(self, *, room: str, identity: str, name: str) -> str:
        return f"pass:{room}:{identity}:{name}"


@pytest.fixture
def livekit() -> StandInLiveKit:
    return StandInLiveKit()


@pytest.fixture
async def voice_app(settings: ApiSettings, livekit: StandInLiveKit) -> AsyncIterator[FastAPI]:
    application = create_app(
        settings.model_copy(
            update={"agent_api_token": SecretStr(AGENT_TOKEN), "voice_max_live": 1000}
        )
    )
    application.state.livekit = livekit
    yield application
    await application.state.engine.dispose()


@pytest.fixture
async def make(voice_app: FastAPI) -> AsyncIterator[ClientFactory]:
    async for factory in _client_factory(voice_app):
        yield factory


@pytest.fixture
def worker(voice_app: FastAPI) -> httpx.AsyncClient:
    """The voice worker: no browser Origin, the shared secret as a Bearer token."""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=voice_app),
        base_url="http://test",
        headers={"authorization": f"Bearer {AGENT_TOKEN}"},
    )


async def started(make: ClientFactory, db: Db, **prefs: bool) -> tuple[httpx.AsyncClient, str]:
    """A candidate who consented, passed pre-flight and pressed Start. Returns (client, token)."""
    admin = make()
    await sign_up_company(admin, db, company="Voice Co")
    iv = await published_interview(admin)
    _, token = await add_candidate(admin, iv["id"])
    cand = make()
    assert (await consent(cand, token)).status_code == 200
    preflight = {**GOOD_PREFLIGHT, "prefs": {**GOOD_PREFLIGHT["prefs"], **prefs}}
    r = await cand.post("/v1/candidate/preflight", json={"token": token, **preflight})
    assert r.status_code == 200, r.text
    r = await cand.post("/v1/candidate/start", json={"token": token})
    assert r.status_code == 200, r.text
    return cand, token


async def join(cand: httpx.AsyncClient, token: str) -> dict[str, Any]:
    r = await cand.post("/v1/candidate/join", json={"token": token})
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def session_row(db: Db, session_id: str) -> dict[str, Any]:
    with owner_conn(db) as conn:
        cur = conn.execute("SELECT * FROM interview_sessions WHERE id = %s", (session_id,))
        row = cur.fetchone()
        assert row is not None and cur.description is not None
        return dict(zip([c.name for c in cur.description], row, strict=True))


async def test_join_opens_one_room_and_gives_a_pass(
    make: ClientFactory, db: Db, livekit: StandInLiveKit
) -> None:
    admin = make()
    await sign_up_company(admin, db, company="Voice Co")
    iv = await published_interview(admin)
    _, token = await add_candidate(admin, iv["id"])
    cand = make()

    # Not before "Start interview".
    r = await cand.post("/v1/candidate/join", json={"token": token})
    assert r.status_code == 409
    await consent(cand, token)
    await cand.post("/v1/candidate/preflight", json={"token": token, **GOOD_PREFLIGHT})
    r = await cand.post("/v1/candidate/join", json={"token": token})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_started"
    await cand.post("/v1/candidate/start", json={"token": token})

    first = await join(cand, token)
    sid = first["session"]["id"]
    assert first["room"] == f"interview-{sid}" and first["identity"] == f"candidate-{sid}"
    assert first["url"] == "ws://127.0.0.1:7880"
    assert first["token"] == f"pass:interview-{sid}:candidate-{sid}:Asha Rao"
    assert livekit.opened == [(f"interview-{sid}", DispatchMetadata(session_id=sid))]

    # Joining again (a page reload) reuses the room: no second interviewer.
    again = await join(cand, token)
    assert again["room"] == first["room"] and len(livekit.opened) == 1
    row = session_row(db, sid)
    assert row["room_name"] == first["room"] and row["dispatched_at"] is not None

    # Needs the browser's Origin like every candidate request.
    bare = httpx.AsyncClient(transport=cand._transport, base_url="http://test")
    r = await bare.post("/v1/candidate/join", json={"token": token})
    assert r.status_code == 403


async def test_join_when_livekit_is_down_changes_nothing(
    make: ClientFactory, db: Db, livekit: StandInLiveKit
) -> None:
    cand, token = await started(make, db)
    livekit.fail = True
    r = await cand.post("/v1/candidate/join", json={"token": token})
    assert r.status_code == 503 and r.json()["detail"]["code"] == "voice_unavailable"
    view = (await cand.post("/v1/candidate/open", json={"token": token})).json()
    assert session_row(db, view["session"]["id"])["dispatched_at"] is None
    livekit.fail = False
    assert (await join(cand, token))["room"].startswith("interview-")


async def test_live_interview_limit(make: ClientFactory, db: Db, voice_app: FastAPI) -> None:
    def end_open_attempts() -> None:
        with owner_conn(db) as conn:
            conn.execute(
                "UPDATE interview_sessions SET status = 'failed' "
                "WHERE status IN ('created', 'live')"
            )

    end_open_attempts()  # other tests' rooms would count too
    voice_app.state.settings.voice_max_live = 2
    try:
        for _ in range(2):
            cand, token = await started(make, db)
            await join(cand, token)
        cand, token = await started(make, db)
        r = await cand.post("/v1/candidate/join", json={"token": token})
        assert r.status_code == 503 and r.json()["detail"]["code"] == "rooms_busy"
        # A room whose interviewer never arrived stops counting after the grace period.
        with owner_conn(db) as conn:
            conn.execute(
                "UPDATE interview_sessions SET dispatched_at = now() - interval '5 minutes' "
                "WHERE status = 'created' AND dispatched_at IS NOT NULL"
            )
        assert (await join(cand, token))["room"].startswith("interview-")
    finally:
        voice_app.state.settings.voice_max_live = 1000
        end_open_attempts()


async def test_worker_needs_the_shared_secret(make: ClientFactory, db: Db) -> None:
    cand, token = await started(make, db)
    sid = (await join(cand, token))["session"]["id"]
    url = f"/internal/v1/voice/sessions/{sid}/begin"
    transport = cand._transport
    for headers in ({}, {"authorization": "Bearer wrong"}, {"authorization": AGENT_TOKEN}):
        c = httpx.AsyncClient(transport=transport, base_url="http://test", headers=headers)
        r = await c.post(url, json={"speech": SPEECH})
        assert r.status_code == 401, headers
    # A browser that knows the session id gets nowhere either.
    r = await cand.post(url, json={"speech": SPEECH})
    assert r.status_code == 401


async def test_worker_runs_an_interview(
    make: ClientFactory, db: Db, worker: httpx.AsyncClient, settings: ApiSettings
) -> None:
    cand, token = await started(make, db, extra_thinking_time=True)
    sid = (await join(cand, token))["session"]["id"]
    base = f"/internal/v1/voice/sessions/{sid}"
    assert (
        await worker.post(
            f"/internal/v1/voice/sessions/{uuid.uuid4()}/begin", json={"speech": SPEECH}
        )
    ).status_code == 404

    r = await worker.post(f"{base}/begin", json={"speech": SPEECH})
    assert r.status_code == 200, r.text
    script = r.json()
    assert script["company"] == "Voice Co" and script["candidate_first_name"] == "Asha"
    assert script["questions"] and all(q["id"] and q["text"] for q in script["questions"])
    assert script["prefs"] == {"captions": True, "slower_speech": True, "extra_thinking_time": True}
    assert script["recording"] is True and script["resumed"] is False  # consent includes it
    # The director's inputs (Phase 5a): follow-ups, time budget and the warm-up, from the plan.
    assert script["max_probes"] == 2 and script["warmup"] is True
    first = script["questions"][0]
    assert first["time_alloc_s"] > 0 and isinstance(first["must_cover"], bool)
    assert first["probes"] and all(p["type"] and p["text"] for p in first["probes"])
    row = session_row(db, sid)
    assert row["status"] == "live" and row["speech"]["mode"] == "fake"

    view = (await cand.post("/v1/candidate/open", json={"token": token})).json()
    assert view["step"] == "started" and view["session"]["status"] == "live"

    # A replacement worker gets the same script, marked as resumed.
    again = (await worker.post(f"{base}/begin", json={"speech": SPEECH})).json()
    assert again["resumed"] is True and again["questions"] == script["questions"]

    q1 = script["questions"][0]["id"]
    lines = [
        {"seq": 0, "speaker": "agent", "kind": "intro", "text": "Hello Asha.", "started_ms": 0},
        {"seq": 1, "speaker": "candidate", "kind": "reply", "text": "Yes, ready."},
        {"seq": 2, "speaker": "agent", "kind": "question", "question_id": q1, "text": "Q1?"},
        {
            "seq": 3,
            "speaker": "candidate",
            "kind": "answer",
            "question_id": q1,
            "text": "I built the payments ledger.",
            "language": "en-IN",
        },
    ]
    for line in lines:
        assert (await worker.post(f"{base}/utterances", json=line)).status_code == 200
    # The same line twice is stored once.
    assert (await worker.post(f"{base}/utterances", json=lines[3])).status_code == 200
    for n, v2v in enumerate((900, 1100, 1500)):
        r = await worker.post(
            f"{base}/turns",
            json={
                "turn_no": n,
                "end_of_turn_ms": 800,
                "transcription_ms": 300,
                "reply_ms": 0,
                "tts_first_audio_ms": 120,
                "voice_to_voice_ms": v2v,
            },
        )
        assert r.status_code == 200
    await worker.post(
        f"{base}/events",
        json={"type": "question_asked", "clock_ms": 5000, "payload": {"question_id": q1}},
    )
    await worker.post(f"{base}/events", json={"type": "heartbeat"})
    bad = await worker.post(f"{base}/events", json={"type": "something_else"})
    assert bad.status_code == 422

    r = await worker.post(
        f"{base}/end", json={"status": "completed", "reason": "finished", "clock_ms": 600_000}
    )
    assert r.status_code == 200
    assert r.json()["latency"] == {
        "turns": 3,
        "voice_to_voice_p50_ms": 1100,
        "voice_to_voice_p95_ms": 1500,
        "end_of_turn_p50_ms": 800,
        "transcription_p50_ms": 300,
        "tts_first_audio_p50_ms": 120,
    }
    # Ending twice returns the first answer; nothing more can be added.
    r = await worker.post(
        f"{base}/end", json={"status": "failed", "reason": "error", "clock_ms": 1}
    )
    assert r.json()["status"] == "completed"
    late = {"seq": 9, "speaker": "agent", "kind": "closing", "text": "Bye."}
    assert (await worker.post(f"{base}/utterances", json=late)).status_code == 409
    assert (await worker.post(f"{base}/begin", json={"speech": SPEECH})).status_code == 409

    row = session_row(db, sid)
    assert row["status"] == "completed" and row["end_reason"] == "finished"
    assert row["clock_ms"] == 600_000 and row["ended_at"] is not None
    with owner_conn(db) as conn:
        stored = conn.execute(
            "SELECT seq, speaker, kind, question_id, text_enc FROM session_utterances "
            "WHERE session_id = %s ORDER BY seq",
            (sid,),
        ).fetchall()
        events = conn.execute(
            "SELECT type FROM session_events WHERE session_id = %s ORDER BY created_at", (sid,)
        ).fetchall()
        actions = conn.execute(
            "SELECT action FROM audit_logs WHERE target_id = %s ORDER BY id", (sid,)
        ).fetchall()
        wrapped = conn.execute(
            "SELECT k.wrapped_dek FROM org_keys k JOIN interview_sessions s ON s.org_id = k.org_id "
            "WHERE s.id = %s",
            (sid,),
        ).fetchone()
    assert [r[0] for r in stored] == [0, 1, 2, 3]
    assert [r[3] for r in stored] == [None, None, q1, q1]
    # The transcript is encrypted with the company's key.
    answer = bytes(stored[3][4])
    assert b"payments ledger" not in answer
    assert wrapped is not None and settings.kek_b64 is not None
    provider = LocalKeyProvider(decode_key(settings.kek_b64.get_secret_value()))
    from interviewer_common.crypto import FieldCipher

    org = session_row(db, sid)["org_id"]
    cipher = FieldCipher(org, provider.unwrap(bytes(wrapped[0])))
    assert cipher.decrypt(answer, field="session_utterance.text") == "I built the payments ledger."
    # Heartbeats aren't stored.
    assert [e[0] for e in events] == ["agent_joined", "agent_joined", "question_asked"]
    assert [a[0] for a in actions] == ["interview.session_live", "interview.session_ended"]

    # The candidate's page now says the interview is finished.
    view = (await cand.post("/v1/candidate/open", json={"token": token})).json()
    assert view["step"] == "finished" and view["blocked"] is None
    assert view["session"]["status"] == "completed"
    r = await cand.post("/v1/candidate/join", json={"token": token})
    assert r.status_code == 409
    r = await cand.post("/v1/candidate/start", json={"token": token})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "link_used"


async def test_an_interrupted_attempt_leaves_others(
    make: ClientFactory, db: Db, worker: httpx.AsyncClient
) -> None:
    """With 2 attempts allowed, an interrupted first attempt lets the candidate start again."""
    admin = make()
    await sign_up_company(admin, db, company="Retry Co")
    iv = await published_interview(admin)
    r = await admin.put(
        f"/v1/interviews/{iv['id']}/candidates/rules",
        json={"expiry_days": 14, "max_attempts": 2, "resume_hours": 24},
    )
    assert r.status_code == 200, r.text
    _, token = await add_candidate(admin, iv["id"])
    cand = make()
    await consent(cand, token)
    await cand.post("/v1/candidate/preflight", json={"token": token, **GOOD_PREFLIGHT})
    await cand.post("/v1/candidate/start", json={"token": token})
    sid = (await join(cand, token))["session"]["id"]
    base = f"/internal/v1/voice/sessions/{sid}"
    await worker.post(f"{base}/begin", json={"speech": SPEECH})
    await worker.post(
        f"{base}/end", json={"status": "interrupted", "reason": "candidate_left", "clock_ms": 9000}
    )
    view = (await cand.post("/v1/candidate/open", json={"token": token})).json()
    assert view["step"] == "ready" and view["attempts_left"] == 1
    r = await cand.post("/v1/candidate/start", json={"token": token})
    assert r.status_code == 200 and r.json()["session"]["attempt_no"] == 2


def test_percentile() -> None:
    assert percentile([], 50) is None
    assert percentile([5], 95) == 5
    assert percentile([1, 2, 3, 4], 50) == 2
    assert percentile([1, 2, 3, 4, 5], 50) == 3
    assert percentile(list(range(1, 101)), 95) == 95
