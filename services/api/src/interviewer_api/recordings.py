"""Recording storage and playback (Phase 3b, decisions.md Q20, D55).

The voice worker sends the recording in 30-second Ogg/Opus pieces: two channels, the
candidate on the left and the AI on the right. The API checks each piece's SHA-256,
encrypts it with the company's key and stores it here. For playback the pieces are
decrypted, checked again and joined into one WebM/Opus file, placed at their start times.

Storage sits behind ``RecordingStore`` so cloud storage can replace the local folder.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import io
import os
import re
import uuid
from collections.abc import Iterable
from fractions import Fraction
from pathlib import Path
from typing import Any, Protocol

import av
import numpy as np
from fastapi import Request

from interviewer_common.crypto import FieldCipher

SAMPLE_RATE = 48_000
CHANNELS = 2
PLAYBACK_BITRATE = 32_000
MAX_PIECE_BYTES = 4 * 1024 * 1024
"""A 30-second piece is about 120 kB; anything near this is not a recording piece."""

_KEY = re.compile(
    r"^[0-9a-f-]{36}/[0-9a-f-]{36}/(\d{5}\.opus|(camera|screen)-\d{9}-\d{5}\.webm)\.enc$"
)
MAX_MEDIA_CHUNK_BYTES = 8 * 1024 * 1024
"""A 5-second camera or screen chunk is a few hundred kB."""


class RecordingStore(Protocol):
    async def put(self, key: str, data: bytes) -> None: ...

    async def get(self, key: str) -> bytes: ...

    async def delete(self, key: str) -> None: ...


class LocalRecordingStore:
    """Files under one folder (``RECORDINGS_DIR``); writes are atomic (temp file + rename)."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        if not _KEY.match(key):
            raise ValueError(f"not a recording key: {key!r}")
        return self.root / key

    async def put(self, key: str, data: bytes) -> None:
        path = self._path(key)

        def write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(f".tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}")
            tmp.write_bytes(data)
            tmp.replace(path)

        await asyncio.to_thread(write)

    async def get(self, key: str) -> bytes:
        return await asyncio.to_thread(self._path(key).read_bytes)

    async def delete(self, key: str) -> None:
        path = self._path(key)

        def remove() -> None:
            path.unlink(missing_ok=True)
            for folder in (path.parent, path.parent.parent):
                try:
                    folder.rmdir()  # only when empty
                except OSError:
                    break

        await asyncio.to_thread(remove)


def recording_store(request: Request) -> RecordingStore:
    store: RecordingStore | None = getattr(request.app.state, "recordings", None)
    if store is None:
        store = LocalRecordingStore(request.app.state.settings.recordings_dir)
        request.app.state.recordings = store
    return store


def piece_key(org_id: uuid.UUID, session_id: uuid.UUID, segment_no: int) -> str:
    return f"{org_id}/{session_id}/{segment_no:05d}.opus.enc"


def piece_field(session_id: uuid.UUID, segment_no: int) -> str:
    """Encryption context: a piece copied to another attempt or position won't decrypt."""
    return f"recording_segment.audio:{session_id}:{segment_no}"


def media_key(org_id: uuid.UUID, session_id: uuid.UUID, kind: str, take: int, seq: int) -> str:
    return f"{org_id}/{session_id}/{kind}-{take:09d}-{seq:05d}.webm.enc"


def media_field(session_id: uuid.UUID, kind: str, take: int, seq: int) -> str:
    """Encryption context, as for audio pieces: a chunk only decrypts in its own place."""
    return f"media_chunk.{kind}:{session_id}:{take}:{seq}"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def seal_piece(cipher: FieldCipher, session_id: uuid.UUID, segment_no: int, audio: bytes) -> bytes:
    return cipher.encrypt_bytes(audio, field=piece_field(session_id, segment_no))


def open_piece(cipher: FieldCipher, session_id: uuid.UUID, segment_no: int, sealed: bytes) -> bytes:
    return cipher.decrypt_bytes(sealed, field=piece_field(session_id, segment_no))


# ---------------------------------------------------------------- playback


FRAME = 960  # one 20 ms Opus packet at 48 kHz


@functools.cache
def _silent_packet() -> bytes:
    """One 20 ms Opus packet of stereo silence, to fill the place of a lost piece."""
    buf = io.BytesIO()
    with av.open(buf, "w", format="ogg") as out:
        stream = out.add_stream("libopus", rate=SAMPLE_RATE, layout="stereo")
        stream.codec_context.bit_rate = PLAYBACK_BITRATE
        packets: list[bytes] = []
        for n in range(5):  # past the encoder's warm-up, so the packet is steady silence
            frame = av.AudioFrame.from_ndarray(
                np.zeros((1, FRAME * CHANNELS), dtype=np.int16), format="s16", layout="stereo"
            )
            frame.sample_rate = SAMPLE_RATE
            frame.pts = n * FRAME
            packets += [bytes(p) for p in stream.encode(frame)]
    return packets[-1]


def join_pieces(pieces: Iterable[tuple[int, bytes]]) -> bytes:
    """Put ``(start_ms, ogg_opus)`` pieces, in order, into one WebM/Opus file.

    The audio is copied, not re-encoded, so an hour takes well under a second. Each piece
    is placed at its time on the interview clock and a lost piece becomes silence, so the
    file's times match the transcript's.

    Every piece starts with the encoder's lead-in (``pre_skip`` samples, placed just
    before its start) and ends with a short last packet. Where a piece follows, the
    previous piece's packets stop where the next lead-in begins; that drops about 6 ms at
    each 30 s join and keeps the timeline exact.
    """
    out_buf = io.BytesIO()
    tb = Fraction(1, SAMPLE_RATE)
    with av.open(out_buf, "w", format="webm") as out:
        stream: av.AudioStream | None = None
        end = 0  # where the next packet should start
        pending: list[tuple[av.Packet[Any], int, int]] = []  # (packet, pts, duration)

        def write(packet: av.Packet[Any], pts: int, duration: int) -> None:
            nonlocal end
            packet.pts = packet.dts = pts
            packet.duration = duration
            packet.time_base = tb
            packet.stream = stream
            out.mux(packet)
            end = pts + duration

        def flush(until: int | None) -> None:
            """Write the held packets that end by ``until``, then silence up to it."""
            for packet, pts, duration in pending:
                if until is None or pts + duration <= until:
                    write(packet, pts, duration)
            pending.clear()
            while until is not None and end + FRAME <= until:
                write(av.Packet(_silent_packet()), end, FRAME)

        for start_ms, data in pieces:
            with av.open(io.BytesIO(data), "r") as piece:
                source = piece.streams.audio[0]
                packets = [
                    (p, p.pts, p.duration or FRAME)
                    for p in piece.demux(source)
                    if p.size and p.pts is not None
                ]
                if not packets:
                    continue
                if stream is None:
                    stream = out.add_stream_from_template(source)
                    end = packets[0][1]  # the first lead-in (negative) is trimmed on playback
            target = start_ms * SAMPLE_RATE // 1000
            flush(target + packets[0][1])
            pending.extend(
                (packet, target + pts, duration)
                for packet, pts, duration in packets
                if target + pts >= end
            )
        flush(None)
        if stream is None:
            raise ValueError("no audio in the pieces")
    return out_buf.getvalue()


def remux_webm(data: bytes) -> bytes:
    """Join a browser recorder's chunks (already concatenated) into a seekable WebM.

    The browser's recorder writes one long stream with no index, so players can't seek in
    it. Copying the packets into a new file (no re-encoding) adds the index and duration.
    A chunk lost in the middle ends the video there: everything before it still plays.
    """
    out_buf = io.BytesIO()
    with av.open(io.BytesIO(data), "r") as source:
        video = source.streams.video[0]
        with av.open(out_buf, "w", format="webm") as out:
            stream = out.add_stream_from_template(video)
            last = -1
            try:
                for packet in source.demux(video):
                    if packet.dts is None or packet.pts is None or packet.dts <= last:
                        continue
                    last = packet.dts
                    packet.stream = stream
                    out.mux(packet)
            except av.error.FFmpegError:
                pass  # a lost or cut chunk: keep what came before
    return out_buf.getvalue()
