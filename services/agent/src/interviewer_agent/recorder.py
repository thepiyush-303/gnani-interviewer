"""The interview recording (Phase 3b, decisions.md Q20, D55).

A hidden, listen-only participant joins the room and hears exactly what LiveKit forwards:
the candidate's microphone and the AI's voice. Both go onto one timeline, the candidate
on the left channel and the AI on the right, where sample 0 is the interview clock's
zero, so the transcript's times point straight into the recording. Every 30 seconds a
finished piece is encoded as Ogg/Opus and queued for the API, which checks, encrypts and
stores it. The worker never holds a storage key.

Recording runs beside the conversation, never in its way: if anything here fails, the
interview carries on and a ``recording_error`` event is reported.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import time
from collections.abc import Callable
from fractions import Fraction

import av
import numpy as np
from livekit import api as lk_api
from livekit import rtc

from interviewer_agent.api_client import ApiClient, RecordingPiece
from interviewer_agent.settings import AgentSettings
from interviewer_common.voice import RECORDING_PIECE_MS, recorder_identity

log = logging.getLogger("interviewer_agent.recorder")

SAMPLE_RATE = 48_000
CANDIDATE, AGENT = 0, 1
"""Channel numbers: left and right."""
PIECE_SAMPLES = RECORDING_PIECE_MS * SAMPLE_RATE // 1000
RESYNC_SAMPLES = SAMPLE_RATE // 4
"""A channel that drifts more than 250 ms from the wall clock is put back in place."""
GRACE_SAMPLES = 2 * SAMPLE_RATE
"""A piece is shipped once the clock is this far past its end (late audio still fits)."""
PIECE_BITRATE = 32_000


def encode_piece(pcm: np.ndarray) -> bytes:
    """``(samples, 2)`` int16 at 48 kHz → one Ogg/Opus file."""
    buf = io.BytesIO()
    with av.open(buf, "w", format="ogg") as out:
        stream = out.add_stream("libopus", rate=SAMPLE_RATE, layout="stereo")
        stream.codec_context.bit_rate = PIECE_BITRATE
        frame = av.AudioFrame.from_ndarray(
            np.ascontiguousarray(pcm, dtype=np.int16).reshape(1, -1),
            format="s16",
            layout="stereo",
        )
        frame.sample_rate = SAMPLE_RATE
        frame.pts = 0
        frame.time_base = Fraction(1, SAMPLE_RATE)
        for packet in stream.encode(frame):
            out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)
    return buf.getvalue()


class Timeline:
    """Two channels written at sample positions, cut into 30-second pieces."""

    def __init__(self) -> None:
        self._pieces: dict[int, np.ndarray] = {}
        self._cursor: list[int | None] = [None, None]
        self.end = 0
        """One past the last sample written on either channel."""
        self.next_piece = 0
        """The first piece not yet handed out; later audio for earlier pieces is dropped."""

    def write(self, channel: int, samples: np.ndarray, expected_at: int) -> None:
        cursor = self._cursor[channel]
        if cursor is None or abs(expected_at - cursor) > RESYNC_SAMPLES:
            cursor = max(0, expected_at)
        position, data = cursor, samples
        while len(data):
            n = position // PIECE_SAMPLES
            room = (n + 1) * PIECE_SAMPLES - position
            take = min(len(data), room)
            if n >= self.next_piece:
                piece = self._pieces.get(n)
                if piece is None:
                    piece = self._pieces[n] = np.zeros((PIECE_SAMPLES, 2), dtype=np.int16)
                offset = position - n * PIECE_SAMPLES
                piece[offset : offset + take, channel] = data[:take]
            data = data[take:]
            position += take
        self._cursor[channel] = position
        self.end = max(self.end, position)

    def ready(self, now_at: int) -> list[tuple[int, np.ndarray]]:
        """Pieces whose end is ``GRACE_SAMPLES`` behind the clock."""
        out = []
        while (self.next_piece + 1) * PIECE_SAMPLES + GRACE_SAMPLES <= now_at:
            out.append((self.next_piece, self._take(self.next_piece, PIECE_SAMPLES)))
            self.next_piece += 1
        return out

    def rest(self) -> list[tuple[int, np.ndarray]]:
        """Everything not handed out yet, the last piece cut at the last sample."""
        out = []
        while self.next_piece * PIECE_SAMPLES < self.end:
            n = self.next_piece
            length = min(PIECE_SAMPLES, self.end - n * PIECE_SAMPLES)
            out.append((n, self._take(n, length)))
            self.next_piece += 1
        return out

    def _take(self, n: int, length: int) -> np.ndarray:
        piece = self._pieces.pop(n, None)
        if piece is None:
            piece = np.zeros((PIECE_SAMPLES, 2), dtype=np.int16)
        return piece[:length]


def recorder_pass(settings: AgentSettings, room: str, session_id: str) -> str:
    """A room pass that can only listen, and that other participants can't see."""
    grants = lk_api.VideoGrants(
        room_join=True,
        room=room,
        can_subscribe=True,
        can_publish=False,
        can_publish_data=False,
        hidden=True,
        recorder=True,
    )
    return (
        lk_api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret.get_secret_value())
        .with_identity(recorder_identity(session_id))
        .with_name("Recorder")
        .with_grants(grants)
        .to_jwt()
    )


class Recorder:
    def __init__(
        self,
        *,
        settings: AgentSettings,
        room_name: str,
        session_id: str,
        candidate: str,
        agent: str,
        api: ApiClient,
        clock_zero: Callable[[], float | None],
        on_error: Callable[[str], None],
        on_started: Callable[[], None] | None = None,
    ) -> None:
        self._settings = settings
        self._room_name = room_name
        self._session_id = session_id
        self._channels = {candidate: CANDIDATE, agent: AGENT}
        self._api = api
        self._clock_zero = clock_zero
        self._on_error = on_error
        self._on_started = on_started
        self.timeline = Timeline()
        self._room: rtc.Room | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._ticker: asyncio.Task[None] | None = None
        self._streams: set[str] = set()
        self._stopped = False
        self._started = False
        self.shipped = 0

    # ------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        room = rtc.Room()
        room.on("track_subscribed", self._on_track)
        await room.connect(
            self._settings.livekit_url,
            recorder_pass(self._settings, self._room_name, self._session_id),
            rtc.RoomOptions(auto_subscribe=True),
        )
        self._room = room
        for participant in room.remote_participants.values():
            for publication in participant.track_publications.values():
                if publication.track is not None:
                    self._on_track(publication.track, publication, participant)
        self._ticker = asyncio.create_task(self._tick_loop(), name="recorder-tick")
        log.info("recording %s", self._room_name)

    async def stop(self) -> None:
        """Ship everything recorded so far and leave the room. Safe to call twice."""
        if self._stopped:
            return
        self._stopped = True
        if self._ticker is not None:
            self._ticker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._ticker
        for task in list(self._tasks):
            task.cancel()
        for task in list(self._tasks):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        for n, pcm in self.timeline.rest():
            await self._ship(n, pcm)
        if self._room is not None:
            with contextlib.suppress(Exception):
                await self._room.disconnect()
        log.info("recording stopped: %d piece(s)", self.shipped)

    # ------------------------------------------------------------ audio in

    def _on_track(
        self,
        track: rtc.Track,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant,
    ) -> None:
        channel = self._channels.get(participant.identity)
        if channel is None or track.kind != rtc.TrackKind.KIND_AUDIO or self._stopped:
            return
        if track.sid in self._streams:
            return
        self._streams.add(track.sid)
        stream = rtc.AudioStream.from_track(track=track, sample_rate=SAMPLE_RATE, num_channels=1)
        task = asyncio.create_task(self._read(stream, channel, track.sid), name="recorder-read")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _read(self, stream: rtc.AudioStream, channel: int, sid: str) -> None:
        try:
            async for event in stream:
                zero = self._clock_zero()
                if zero is None:
                    continue  # the interview clock hasn't started yet
                samples = np.frombuffer(event.frame.data, dtype=np.int16)
                expected_at = round((time.time() - zero) * SAMPLE_RATE) - len(samples)
                if expected_at + len(samples) <= 0:
                    continue
                self.timeline.write(channel, samples, expected_at)
                if not self._started:
                    self._started = True
                    if self._on_started is not None:
                        self._on_started()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("recording stream failed")
            self._on_error("stream")
        finally:
            self._streams.discard(sid)
            with contextlib.suppress(Exception):
                await stream.aclose()

    # ------------------------------------------------------------ pieces out

    async def _tick_loop(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            zero = self._clock_zero()
            if zero is None:
                continue
            for n, pcm in self.timeline.ready(round((time.time() - zero) * SAMPLE_RATE)):
                await self._ship(n, pcm)

    async def _ship(self, n: int, pcm: np.ndarray) -> None:
        try:
            audio = await asyncio.to_thread(encode_piece, pcm)
        except Exception:
            log.exception("could not encode recording piece %d", n)
            self._on_error("encode")
            return
        self._api.recording_piece(
            RecordingPiece(
                segment_no=n,
                start_ms=n * RECORDING_PIECE_MS,
                duration_ms=round(len(pcm) * 1000 / SAMPLE_RATE),
                audio=audio,
            )
        )
        self.shipped += 1
