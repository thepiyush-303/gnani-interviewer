"""Recording, the review page and clean-up, API side (Phase 3b, decisions.md Q20)."""

# ruff: noqa: F811  (the voice fixtures are imported from test_voice and used as arguments)

from __future__ import annotations

import io
from typing import Any

import av
import httpx
import numpy as np
import pytest
from fastapi import FastAPI
from tests.conftest import ClientFactory, Db, company_with_roles, owner_conn, sign_up_company
from tests.test_candidates import GOOD_PREFLIGHT, add_candidate, consent, published_interview
from tests.test_voice import (  # noqa: F401 (pytest fixtures)
    SPEECH,
    join,
    livekit,
    make,
    session_row,
    voice_app,
    worker,
)

from interviewer_agent.recorder import encode_piece
from interviewer_api.housekeeping import purge_expired_content, sweep_stale_sessions
from interviewer_api.recordings import join_pieces, sha256_hex

SR = 48_000


class MemoryStore:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    async def put(self, key: str, data: bytes) -> None:
        self.files[key] = data

    async def get(self, key: str) -> bytes:
        if key not in self.files:
            raise FileNotFoundError(key)
        return self.files[key]

    async def delete(self, key: str) -> None:
        self.files.pop(key, None)


@pytest.fixture
def store(voice_app: FastAPI) -> MemoryStore:
    s = MemoryStore()
    voice_app.state.recordings = s
    return s


def stereo(seconds: float, left: int = 4000, right: int = -4000) -> np.ndarray:
    n = round(seconds * SR)
    t = np.arange(n) / SR
    return np.stack(
        [
            (np.sin(2 * np.pi * 220 * t) * left).astype(np.int16),
            (np.sin(2 * np.pi * 330 * t) * right).astype(np.int16),
        ],
        axis=1,
    )


def decode(webm: bytes) -> np.ndarray:
    """The file as (samples, 2) int16."""
    to_s16 = av.AudioResampler(format="s16", layout="stereo", rate=SR)
    with av.open(io.BytesIO(webm)) as c:
        frames = [out for f in c.decode(audio=0) for out in to_s16.resample(f)]
    frames += to_s16.resample(None)
    return np.concatenate([f.to_ndarray().reshape(-1, 2) for f in frames])


def duration_s(webm: bytes) -> float:
    return len(decode(webm)) / SR


async def interview_started(
    make: ClientFactory, db: Db
) -> tuple[dict[str, httpx.AsyncClient], str, httpx.AsyncClient, str]:
    team = await company_with_roles(make, db)
    iv = await published_interview(team["admin"])
    _, token = await add_candidate(team["admin"], iv["id"])
    cand = make()
    assert (await consent(cand, token)).status_code == 200
    await cand.post("/v1/candidate/preflight", json={"token": token, **GOOD_PREFLIGHT})
    assert (await cand.post("/v1/candidate/start", json={"token": token})).status_code == 200
    return team, iv["id"], cand, token


async def put_piece(
    worker: httpx.AsyncClient, base: str, n: int, start_ms: int, audio: bytes, **params: Any
) -> httpx.Response:
    query = {"start_ms": start_ms, "duration_ms": 30_000, "sha256": sha256_hex(audio), **params}
    return await worker.put(f"{base}/recording/{n}", params=query, content=audio)


def actions(db: Db, sid: str) -> list[str]:
    with owner_conn(db) as conn:
        rows = conn.execute(
            "SELECT action FROM audit_logs WHERE target_id = %s ORDER BY id", (sid,)
        ).fetchall()
    return [r[0] for r in rows]


async def test_recording_is_stored_encrypted_reviewed_and_played(
    make: ClientFactory, db: Db, worker: httpx.AsyncClient, store: MemoryStore
) -> None:
    team, iv, cand, token = await interview_started(make, db)
    sid = (await join(cand, token))["session"]["id"]
    base = f"/internal/v1/voice/sessions/{sid}"
    script = (await worker.post(f"{base}/begin", json={"speech": SPEECH})).json()
    assert script["recording"] is True  # the candidate's consent includes recording
    q1 = script["questions"][0]["id"]

    full, short = encode_piece(stereo(30)), encode_piece(stereo(5))
    # A piece that doesn't match its fingerprint is refused.
    r = await put_piece(worker, base, 0, 0, full, sha256="0" * 64)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "piece_corrupt"
    assert (await put_piece(worker, base, 0, 0, full)).status_code == 200
    assert (await put_piece(worker, base, 0, 0, full)).status_code == 200  # same piece again
    r = await put_piece(worker, base, 0, 0, short)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "piece_conflict"
    # Piece 1 is lost on the way; piece 2 arrives.
    assert (await put_piece(worker, base, 2, 60_000, short, duration_ms=5_000)).status_code == 200
    # Stored encrypted, bound to this attempt and position.
    assert len(store.files) == 2
    assert all(full[100:200] not in data for data in store.files.values())

    lines = [
        {"seq": 0, "speaker": "agent", "kind": "intro", "text": "Hello Asha.", "started_ms": 0},
        {"seq": 1, "speaker": "candidate", "kind": "reply", "text": "Ready.", "started_ms": 9000},
        {"seq": 2, "speaker": "agent", "kind": "question", "question_id": q1, "text": "Q1?"},
        {
            "seq": 3,
            "speaker": "candidate",
            "kind": "answer",
            "question_id": q1,
            "text": "I built the payments ledger.",
            "started_ms": 20_000,
            "ended_ms": 50_000,
        },
    ]
    for line in lines:
        assert (await worker.post(f"{base}/utterances", json=line)).status_code == 200
    probe = {"seq": 4, "speaker": "agent", "kind": "probe", "question_id": q1, "text": "Why?"}
    assert (await worker.post(f"{base}/utterances", json=probe)).status_code == 200
    for event in ("question_asked", "repeat_requested", "integrity_flag"):
        await worker.post(
            f"{base}/events",
            json={"type": event, "clock_ms": 15_000, "payload": {"question_id": q1}},
        )
    await worker.post(f"{base}/events", json={"type": "recording_error", "payload": {"where": "x"}})
    r = await worker.post(
        f"{base}/end", json={"status": "completed", "reason": "finished", "clock_ms": 65_000}
    )
    assert r.status_code == 200

    # The Candidates tab links to the attempt.
    cands = (await team["admin"].get(f"/v1/interviews/{iv}/candidates")).json()["candidates"]
    assert [(a["id"], a["status"]) for a in cands[0]["attempts"]] == [(sid, "completed")]

    url = f"/v1/interviews/{iv}/sessions/{sid}"
    d = (await team["recruiter"].get(url)).json()
    assert d["can_view_content"] is True and d["candidate_name"] == "Asha Rao"
    assert [line["text"] for line in d["transcript"]] == [
        "Hello Asha.",
        "Ready.",
        "Q1?",
        "I built the payments ledger.",
        "Why?",
    ]
    assert [line["question_no"] for line in d["transcript"]] == [None, None, 1, 1, 1]
    assert "integrity_flag" in [e["type"] for e in d["health"]["events"]]
    assert d["status"] == "completed" and d["clock_ms"] == 65_000
    assert d["questions_asked"] == 1 and d["repeats"] == 1
    assert d["recording"] == {
        "recorded": True,
        "pieces": 2,
        "duration_ms": 65_000,
        "size_bytes": len(full) + len(short),
        "missing_pieces": [1],
        "deleted_at": None,
    }
    assert d["health"]["problems"] == ["recording_error"]
    assert [a["attempt_no"] for a in d["attempts"]] == [1]

    # One file: piece 0, 30 s of silence for the lost piece, then piece 2.
    r = await team["hiring_manager"].get(f"{url}/recording")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/webm"
    assert r.headers["cache-control"] == "private, no-store"
    assert duration_s(r.content) == pytest.approx(65, abs=0.1)

    # Viewers see the facts, not what was said.
    v = (await team["viewer"].get(url)).json()
    assert v["can_view_content"] is False and v["transcript"] is None
    # Integrity notes are about the candidate, so they follow the transcript's access.
    assert "integrity_flag" not in [e["type"] for e in v["health"]["events"]]
    assert v["recording"]["pieces"] == 2 and v["status"] == "completed"
    r = await team["viewer"].get(f"{url}/recording")
    assert r.status_code == 403

    # Another company sees nothing.
    other = make()
    await sign_up_company(other, db, company="Other Co")
    assert (await other.get(url)).status_code == 404
    assert (await other.get(f"{url}/recording")).status_code == 404

    # Every opening is audited.
    opened = [a for a in actions(db, sid) if a.endswith("_opened")]
    assert opened == ["interview.transcript_opened", "interview.recording_opened"]


async def test_no_recording_without_recording_consent(
    make: ClientFactory, db: Db, worker: httpx.AsyncClient, store: MemoryStore
) -> None:
    team, iv, cand, token = await interview_started(make, db)
    sid = (await join(cand, token))["session"]["id"]
    # The candidate withdrew consent after pressing Start (the latest record counts).
    with owner_conn(db) as conn:
        conn.execute(
            "CREATE TEMP TABLE w AS SELECT c.* FROM consents c "
            "JOIN interview_sessions s ON s.invite_id = c.invite_id WHERE s.id = %s",
            (sid,),
        )
        conn.execute(
            "UPDATE w SET id = gen_random_uuid(), kind = 'withdraw', "
            "created_at = now() + interval '1 second'"
        )
        conn.execute("INSERT INTO consents SELECT * FROM w")
    base = f"/internal/v1/voice/sessions/{sid}"
    script = (await worker.post(f"{base}/begin", json={"speech": SPEECH})).json()
    assert script["recording"] is False
    r = await put_piece(worker, base, 0, 0, encode_piece(stereo(1)))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "recording_not_allowed"
    assert store.files == {}
    d = (await team["admin"].get(f"/v1/interviews/{iv}/sessions/{sid}")).json()
    assert d["recording"]["recorded"] is False
    r = await team["admin"].get(f"/v1/interviews/{iv}/sessions/{sid}/recording")
    assert r.status_code == 404


async def test_stuck_attempts_are_marked_interrupted(
    make: ClientFactory, db: Db, worker: httpx.AsyncClient, voice_app: FastAPI
) -> None:
    sids = []
    for _ in range(2):
        _, _, cand, token = await interview_started(make, db)
        sid = (await join(cand, token))["session"]["id"]
        await worker.post(f"/internal/v1/voice/sessions/{sid}/begin", json={"speech": SPEECH})
        sids.append(sid)
    stuck, fine = sids
    with owner_conn(db) as conn:
        conn.execute(
            "UPDATE interview_sessions SET agent_seen_at = now() - interval '5 minutes', "
            "live_at = now() - interval '10 minutes' WHERE id = %s",
            (stuck,),
        )
    assert await sweep_stale_sessions(voice_app.state.sessions) >= 1
    row = session_row(db, stuck)
    assert row["status"] == "interrupted" and row["end_reason"] == "worker_lost"
    assert row["clock_ms"] == 300_000 and row["ended_at"] is not None
    assert session_row(db, fine)["status"] == "live"
    assert "interview.session_ended" in actions(db, stuck)
    # The worker coming back late can't reopen it.
    r = await worker.post(f"/internal/v1/voice/sessions/{stuck}/begin", json={"speech": SPEECH})
    assert r.status_code == 409


async def test_content_is_deleted_after_the_retention_periods(
    make: ClientFactory,
    db: Db,
    worker: httpx.AsyncClient,
    store: MemoryStore,
    voice_app: FastAPI,
) -> None:
    team, iv, cand, token = await interview_started(make, db)
    sid = (await join(cand, token))["session"]["id"]
    base = f"/internal/v1/voice/sessions/{sid}"
    await worker.post(f"{base}/begin", json={"speech": SPEECH})
    await put_piece(worker, base, 0, 0, encode_piece(stereo(2)))
    line = {"seq": 0, "speaker": "candidate", "kind": "reply", "text": "Ready."}
    await worker.post(f"{base}/utterances", json=line)
    await worker.post(f"{base}/end", json={"status": "completed", "reason": "x", "clock_ms": 2000})
    sessions = voice_app.state.sessions

    # Recordings kept 30 days, transcripts 365; the attempt ended 40 days ago.
    with owner_conn(db) as conn:
        conn.execute(
            "UPDATE organizations SET settings = jsonb_set(settings, '{retention}', "
            '\'{"recordings_days": 30, "transcripts_days": 365}\'::jsonb, true) '
            "WHERE id = (SELECT org_id FROM interview_sessions WHERE id = %s)",
            (sid,),
        )
        conn.execute(
            "UPDATE interview_sessions SET ended_at = now() - interval '40 days' WHERE id = %s",
            (sid,),
        )
    result = await purge_expired_content(sessions, store)
    assert result.recordings >= 1 and result.pieces >= 1
    assert store.files == {}
    row = session_row(db, sid)
    assert row["recording_deleted_at"] is not None and row["transcript_deleted_at"] is None
    url = f"/v1/interviews/{iv}/sessions/{sid}"
    assert (await team["admin"].get(f"{url}/recording")).status_code == 410
    d = (await team["admin"].get(url)).json()
    assert [t["text"] for t in d["transcript"]] == ["Ready."]
    assert d["recording"]["deleted_at"] is not None and d["recording"]["pieces"] == 0

    # A year later the transcript goes too; running again changes nothing more.
    with owner_conn(db) as conn:
        conn.execute(
            "UPDATE interview_sessions SET ended_at = now() - interval '400 days' WHERE id = %s",
            (sid,),
        )
    await purge_expired_content(sessions, store)
    d = (await team["admin"].get(url)).json()
    assert d["transcript"] is None and d["transcript_deleted_at"] is not None
    assert d["status"] == "completed" and d["clock_ms"] == 2000  # the facts stay
    deletions = [a for a in actions(db, sid) if a == "retention.content_deleted"]
    assert len(deletions) == 2
    await purge_expired_content(sessions, store)
    assert len([a for a in actions(db, sid) if a == "retention.content_deleted"]) == 2


def test_pieces_join_on_the_interview_clock() -> None:
    first, second = encode_piece(stereo(30)), encode_piece(stereo(2, left=0))
    joined = join_pieces([(0, first), (45_000, second)])
    assert duration_s(joined) == pytest.approx(47, abs=0.1)
    audio = decode(joined)
    left, right = audio[:, 0], audio[:, 1]
    assert np.abs(left[SR : 2 * SR]).max() > 1000 and np.abs(right[SR : 2 * SR]).max() > 1000
    assert np.abs(audio[35 * SR : 44 * SR]).max() < 50  # the gap is silent
    assert np.abs(left[46 * SR : int(46.5 * SR)]).max() < 200  # piece 2: AI only
    assert np.abs(right[46 * SR : int(46.5 * SR)]).max() > 1000


def test_joined_pieces_do_not_drift() -> None:
    """Copying pieces must not shift later audio: a click 1 s into each piece stays put."""
    pcm = np.zeros((30 * SR, 2), np.int16)
    pcm[SR : SR + 480, 0] = 20_000
    piece = encode_piece(pcm)
    starts = [n * 30_000 for n in range(12) if n != 5]  # piece 5 was lost
    audio = decode(join_pieces([(s, piece) for s in starts]))
    assert len(audio) / SR == pytest.approx(360, abs=0.03)
    left = np.abs(audio[:, 0].astype(np.int32))
    for start in starts:
        expected = start * SR // 1000 + SR
        window = left[expected - 2400 : expected + 2400]
        found = expected - 2400 + int(np.argmax(window > 5000))
        assert abs(found - expected) < 0.02 * SR  # within 20 ms
