"""The recording (decisions.md Q20, D55) and the speech-to-text renewal, worker side."""

from __future__ import annotations

import hashlib
import io
from typing import Any

import av
import httpx
import numpy as np
import pytest
from livekit import api as lk_api
from pydantic import SecretStr

from interviewer_agent.api_client import ApiClient, RecordingPiece
from interviewer_agent.recorder import (
    AGENT,
    CANDIDATE,
    GRACE_SAMPLES,
    PIECE_SAMPLES,
    SAMPLE_RATE,
    Timeline,
    encode_piece,
    recorder_pass,
)
from interviewer_agent.settings import AgentSettings
from interviewer_agent.speech import SttRenewal

SECOND = SAMPLE_RATE


def tone(seconds: float, value: int) -> np.ndarray:
    return np.full(round(seconds * SAMPLE_RATE), value, dtype=np.int16)


def test_both_voices_land_on_their_channel_and_time() -> None:
    t = Timeline()
    t.write(CANDIDATE, tone(1, 100), expected_at=0)
    t.write(AGENT, tone(1, 200), expected_at=SECOND // 2)
    t.write(CANDIDATE, tone(1, 101), expected_at=SECOND + 50)  # small jitter: stays contiguous
    assert t.ready(now_at=PIECE_SAMPLES) == []  # not until the grace period has passed
    [(n, pcm)] = t.ready(now_at=PIECE_SAMPLES + GRACE_SAMPLES)
    assert n == 0 and pcm.shape == (PIECE_SAMPLES, 2)
    assert pcm[0, 0] == 100 and pcm[SECOND, 0] == 101 and pcm[2 * SECOND, 0] == 0
    assert pcm[0, 1] == 0 and pcm[SECOND // 2, 1] == 200 and pcm[SECOND * 3 // 2, 1] == 0


def test_a_channel_that_drifts_is_put_back_in_place() -> None:
    t = Timeline()
    t.write(CANDIDATE, tone(1, 7), expected_at=0)
    t.write(CANDIDATE, tone(1, 8), expected_at=5 * SECOND)  # 4 s later: resynced, gap stays silent
    [(_, pcm)] = t.ready(now_at=PIECE_SAMPLES + GRACE_SAMPLES)
    assert pcm[SECOND + 10, 0] == 0 and pcm[5 * SECOND, 0] == 8


def test_audio_across_a_piece_boundary_and_the_last_piece() -> None:
    t = Timeline()
    t.write(AGENT, tone(2, 5), expected_at=PIECE_SAMPLES - SECOND)
    [(n, first)] = t.ready(now_at=PIECE_SAMPLES + GRACE_SAMPLES)
    assert n == 0 and first[-1, 1] == 5
    # Late audio for a piece already shipped is dropped, not misplaced.
    t.write(CANDIDATE, tone(0.5, 9), expected_at=10 * SECOND)
    [(n, last)] = t.rest()
    assert n == 1 and len(last) == SECOND  # cut at the last sample written
    assert last[0, 1] == 5 and not last[:, 0].any()
    assert t.rest() == []


def test_pieces_decode_to_two_channels_of_the_right_length() -> None:
    pcm = np.stack([tone(3, 3000), tone(3, -3000)], axis=1)
    data = encode_piece(pcm)
    assert data[:4] == b"OggS" and len(data) < 60_000
    with av.open(io.BytesIO(data)) as c:
        frames = [f for f in c.decode(audio=0)]
    assert frames[0].layout.name == "stereo"
    assert sum(f.samples for f in frames) == pytest.approx(3 * SAMPLE_RATE, abs=SAMPLE_RATE // 50)


def test_the_recorder_can_only_listen_and_is_hidden() -> None:
    secret = "s" * 40
    settings = AgentSettings(  # type: ignore[call-arg]
        _env_file=None, livekit_api_key="key", livekit_api_secret=SecretStr(secret)
    )
    jwt = recorder_pass(settings, "interview-s1", "s1")
    claims = lk_api.TokenVerifier("key", secret).verify(jwt)
    assert claims.identity == "recorder-s1"
    video = claims.video
    assert video is not None and video.room == "interview-s1"
    assert video.hidden and video.can_subscribe and not video.can_publish
    assert not video.can_publish_data


async def test_pieces_are_uploaded_with_their_fingerprint() -> None:
    calls: list[httpx.Request] = []
    lost: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path.endswith("/recording/1"):
            return httpx.Response(409, json={"detail": {"code": "recording_not_allowed"}})
        return httpx.Response(200, json={"ok": True})

    api = ApiClient("http://api.test", "x" * 64, "s1", transport=httpx.MockTransport(handler))
    api.on_piece_lost = lambda piece: lost.append(piece.segment_no)
    api.start()
    api.recording_piece(RecordingPiece(0, 0, 30_000, b"OggS-piece-0"))
    api.recording_piece(RecordingPiece(1, 30_000, 4_000, b"OggS-piece-1"))
    await api.flush()
    await api.aclose()
    first = calls[0]
    assert first.method == "PUT" and first.url.path.endswith("/s1/recording/0")
    assert first.url.params["sha256"] == hashlib.sha256(b"OggS-piece-0").hexdigest()
    assert first.url.params["duration_ms"] == "30000" and first.content == b"OggS-piece-0"
    assert first.headers["content-type"] == "audio/ogg"
    assert lost == [1]  # refused, reported, not retried
    assert len(calls) == 2


class FakeStream:
    def __init__(self) -> None:
        self._ws: Any = object()
        self.renewals = 0

    def _reconnect_for_new_handshake(self) -> None:
        self.renewals += 1


def test_stt_connection_renewed_only_while_the_ai_speaks() -> None:
    now = [0.0]
    stream = FakeStream()
    engine: Any = type("Engine", (), {"_streams": {stream}})()
    renewal = SttRenewal(engine, after_s=13 * 60, clock=lambda: now[0])
    assert renewal.check(renew_now_allowed=True) == 0  # first seen now
    now[0] = 13 * 60 + 1
    assert renewal.check(renew_now_allowed=False) == 0  # the candidate may be talking
    assert renewal.check(renew_now_allowed=True) == 1 and stream.renewals == 1
    now[0] += 60
    assert renewal.check(renew_now_allowed=True) == 0  # the clock restarted
    stream._ws = None  # between connections: nothing to renew
    now[0] += 14 * 60
    assert renewal.check(renew_now_allowed=True) == 0
