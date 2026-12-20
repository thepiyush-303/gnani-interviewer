"""Pre-made audio for the interviewer's fixed lines (Phase 4, idea.md CONV-09, Q21).

Lines that don't depend on the interview (silence nudges, hold and mic lines) are made
once per voice and speed with the interview's own voice, kept as WAV files in a
git-ignored folder, and played from memory afterwards. They start at once, and they still
play if the voice service is down. A line that isn't ready yet is simply spoken live.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import wave
from collections.abc import AsyncIterator, Iterable
from pathlib import Path
from typing import Any

from livekit import rtc
from livekit.agents import tts

log = logging.getLogger("interviewer_agent.phrases")

FRAME_MS = 20


def phrase_key(voice_key: str, text: str) -> str:
    return hashlib.sha256(f"{voice_key}\n{text}".encode()).hexdigest()[:32]


def _write_wav(path: Path, pcm: bytes, sample_rate: int, channels: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with wave.open(str(tmp), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(sample_rate)
        out.writeframes(pcm)
    tmp.replace(path)  # never a half-written file under the real name


def _read_wav(path: Path) -> tuple[bytes, int, int]:
    with wave.open(str(path), "rb") as src:
        if src.getsampwidth() != 2:
            raise ValueError("not 16-bit audio")
        return src.readframes(src.getnframes()), src.getframerate(), src.getnchannels()


def _frames(pcm: bytes, sample_rate: int, channels: int) -> list[rtc.AudioFrame]:
    per_frame = sample_rate * FRAME_MS // 1000
    step = per_frame * channels * 2
    frames = []
    for start in range(0, len(pcm), step):
        chunk = pcm[start : start + step]
        if len(chunk) < step:
            chunk = chunk + b"\x00" * (step - len(chunk))
        frames.append(
            rtc.AudioFrame(
                data=chunk,
                sample_rate=sample_rate,
                num_channels=channels,
                samples_per_channel=per_frame,
            )
        )
    return frames


class PhraseCache:
    """Audio for fixed lines, made with ``engine`` and kept under ``directory``.

    ``voice_key`` names the voice, model and speed, so a change of voice makes new files.
    """

    def __init__(self, engine: tts.TTS[Any], directory: Path, voice_key: str) -> None:
        self._engine = engine
        self._dir = directory
        self._voice_key = voice_key
        self._ready: dict[str, list[rtc.AudioFrame]] = {}

    def _path(self, text: str) -> Path:
        return self._dir / f"{phrase_key(self._voice_key, text)}.wav"

    def frames(self, text: str) -> list[rtc.AudioFrame] | None:
        return self._ready.get(text)

    async def audio(self, text: str) -> AsyncIterator[rtc.AudioFrame]:
        for frame in self._ready.get(text, ()):
            yield frame

    async def _make(self, text: str) -> None:
        path = self._path(text)
        if path.exists():
            try:
                pcm, rate, channels = await asyncio.to_thread(_read_wav, path)
                self._ready[text] = _frames(pcm, rate, channels)
                return
            except (OSError, ValueError, wave.Error):
                log.warning("pre-made phrase unreadable, making it again: %s", path.name)
        chunks: list[bytes] = []
        rate = channels = 0
        async with self._engine.synthesize(text) as stream:
            async for event in stream:
                frame = event.frame
                rate, channels = frame.sample_rate, frame.num_channels
                chunks.append(bytes(frame.data))
        if not chunks:
            raise RuntimeError("the voice returned no audio")
        pcm = b"".join(chunks)
        await asyncio.to_thread(_write_wav, path, pcm, rate, channels)
        self._ready[text] = _frames(pcm, rate, channels)

    async def warm(self, texts: Iterable[str]) -> int:
        """Load or make every line; returns how many are ready. Failures only log."""
        for text in texts:
            if text in self._ready:
                continue
            try:
                await self._make(text)
            except Exception:  # a line that isn't ready is spoken live instead
                log.warning("could not pre-make a phrase; it will be spoken live", exc_info=True)
        return len(self._ready)
