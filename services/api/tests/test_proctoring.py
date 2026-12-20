"""Proctoring: notes from the candidate's page, camera and screen video (decisions.md Q23)."""

# ruff: noqa: F811  (fixtures are imported and used as arguments)

from __future__ import annotations

import io
from fractions import Fraction

import av
import httpx
import numpy as np
from tests.conftest import ClientFactory, Db
from tests.test_recording import MemoryStore, actions, interview_started, store  # noqa: F401
from tests.test_voice import (  # noqa: F401 (pytest fixtures)
    SPEECH,
    join,
    livekit,
    make,
    voice_app,
    worker,
)

from interviewer_api.recordings import sha256_hex


def webm_video(seconds: float = 3.0, fps: int = 10) -> bytes:
    """A small VP8 WebM, like a browser's recorder makes."""
    buf = io.BytesIO()
    with av.open(buf, "w", format="webm") as out:
        stream = out.add_stream("libvpx", rate=fps)
        ctx = stream.codec_context
        ctx.width, ctx.height, ctx.pix_fmt = 160, 120, "yuv420p"
        for n in range(int(seconds * fps)):
            img = np.full((120, 160, 3), (n * 8) % 255, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(img, format="rgb24")
            frame.pts, frame.time_base = n, Fraction(1, fps)
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)
    return buf.getvalue()


def video_seconds(data: bytes) -> float:
    with av.open(io.BytesIO(data)) as c:
        frames = list(c.decode(video=0))
    return len(frames) / 10


async def put_chunk(
    cand: httpx.AsyncClient, token: str, kind: str, take: int, seq: int, data: bytes
) -> httpx.Response:
    return await cand.put(
        f"/v1/candidate/media/{kind}/{take}/{seq}",
        params={"sha256": sha256_hex(data)},
        content=data,
        headers={"x-candidate-token": token, "content-type": "application/octet-stream"},
    )


async def test_notes_and_video_reach_the_reviewer_only(
    make: ClientFactory, db: Db, worker: httpx.AsyncClient, store: MemoryStore
) -> None:
    team, iv, cand, token = await interview_started(make, db)
    sid = (await join(cand, token))["session"]["id"]
    await worker.post(f"/internal/v1/voice/sessions/{sid}/begin", json={"speech": SPEECH})

    # Notes from the page; unknown kinds are refused.
    events = [
        {
            "type": "focus_lost",
            "clock_ms": 40_000,
            "payload": {"duration_ms": 6000, "reason": "tab_hidden"},
        },
        {
            "type": "looking_away",
            "clock_ms": 70_000,
            "payload": {"duration_ms": 5200, "direction": "down"},
        },
    ]
    r = await cand.post("/v1/candidate/proctor/events", json={"token": token, "events": events})
    assert r.status_code == 200
    r = await cand.post(
        "/v1/candidate/proctor/events",
        json={"token": token, "events": [{"type": "score_me", "payload": {}}]},
    )
    assert r.status_code == 422

    # Camera video in three chunks of one recorder run, cut anywhere.
    video = webm_video()
    cuts = [0, len(video) // 3, 2 * len(video) // 3, len(video)]
    for seq in range(3):
        part = video[cuts[seq] : cuts[seq + 1]]
        assert (await put_chunk(cand, token, "camera", 12_000, seq, part)).status_code == 200
    again = await put_chunk(cand, token, "camera", 12_000, 0, video[: cuts[1]])
    assert again.status_code == 200  # the same chunk twice is fine
    other = await put_chunk(cand, token, "camera", 12_000, 0, b"different")
    assert other.status_code == 409
    bad = await cand.put(
        "/v1/candidate/media/camera/12000/3",
        params={"sha256": "0" * 64},
        content=b"x",
        headers={"x-candidate-token": token},
    )
    assert bad.status_code == 422
    assert all(video[10:60] not in data for data in store.files.values())  # stored encrypted

    url = f"/v1/interviews/{iv}/sessions/{sid}"
    d = (await team["recruiter"].get(url)).json()
    assert d["media"] == [{"kind": "camera", "take": 12_000, "chunks": 3, "size_bytes": len(video)}]
    types = [e["type"] for e in d["health"]["events"]]
    assert "focus_lost" in types and "looking_away" in types
    r = await team["recruiter"].get(f"{url}/media/camera/12000")
    assert r.status_code == 200 and r.headers["content-type"] == "video/webm"
    assert video_seconds(r.content) == 3.0
    assert "interview.video_opened" in actions(db, sid)

    # Viewers see neither the video nor the notes.
    v = (await team["viewer"].get(url)).json()
    assert v["media"] == []
    assert not {"focus_lost", "looking_away"} & {e["type"] for e in v["health"]["events"]}
    assert (await team["viewer"].get(f"{url}/media/camera/12000")).status_code == 403


async def test_video_needs_a_valid_link_and_a_running_interview(
    make: ClientFactory, db: Db, store: MemoryStore
) -> None:
    _, _, cand, token = await interview_started(make, db)
    r = await put_chunk(cand, "not-a-real-token-123", "camera", 0, 0, b"abc")
    assert r.status_code == 404
    # Started, but the room was never joined: still accepted (the attempt is open) ...
    assert (await put_chunk(cand, token, "screen", 0, 0, b"abc")).status_code == 200
