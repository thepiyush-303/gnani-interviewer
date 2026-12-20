"""Stand-in speech for development without a Gnani key (decisions.md D48).

* ``StandInTTS``: the interviewer's "voice" is a soft, speech-paced tone; its words
  still reach the screen as captions, so the whole interview can be followed.
* ``StandInSTT``: each stretch of candidate speech (found by the local voice-activity
  detector) becomes "(stand-in transcript: about N seconds of speech)".

Refused in production by the settings. Nothing here calls a network service.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from livekit.agents import stt, tts, utils
from livekit.agents.language import LanguageCode
from livekit.agents.types import (
    DEFAULT_API_CONNECT_OPTIONS,
    NOT_GIVEN,
    APIConnectOptions,
    NotGivenOr,
)

SAMPLE_RATE = 24_000
SECONDS_PER_WORD = 0.32
MIN_SECONDS = 0.6
MAX_SECONDS = 25.0


def stand_in_audio(text: str, sample_rate: int = SAMPLE_RATE) -> bytes:
    """A quiet two-tone hum shaped into syllable-like pulses, as 16-bit mono PCM."""
    words = max(1, len(text.split()))
    seconds = min(MAX_SECONDS, max(MIN_SECONDS, words * SECONDS_PER_WORD))
    t = np.arange(int(seconds * sample_rate), dtype=np.float32) / sample_rate
    tone = 0.6 * np.sin(2 * math.pi * 196.0 * t) + 0.4 * np.sin(2 * math.pi * 294.0 * t)
    pulses = 0.5 * (1 - np.cos(2 * math.pi * 3.2 * t))  # about 3 "syllables" a second
    fade = np.minimum(1.0, np.minimum(t, seconds - t) / 0.05)  # no clicks at the ends
    samples = 0.12 * tone * pulses * fade
    pcm: bytes = (samples * 32767).astype(np.int16).tobytes()
    return pcm


class StandInTTS(tts.TTS[Any]):
    def __init__(self) -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False),
            sample_rate=SAMPLE_RATE,
            num_channels=1,
        )

    @property
    def model(self) -> str:
        return "stand-in"

    @property
    def provider(self) -> str:
        return "interviewer"

    def synthesize(
        self, text: str, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> tts.ChunkedStream:
        return _StandInStream(tts=self, input_text=text, conn_options=conn_options)


class _StandInStream(tts.ChunkedStream):
    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        output_emitter.initialize(
            request_id=utils.shortuuid(),
            sample_rate=SAMPLE_RATE,
            num_channels=1,
            mime_type="audio/pcm",
        )
        output_emitter.push(stand_in_audio(self.input_text))
        output_emitter.flush()


def stand_in_transcript(seconds: float) -> str:
    rounded = max(1, round(seconds))
    unit = "second" if rounded == 1 else "seconds"
    return f"(stand-in transcript: about {rounded} {unit} of speech)"


class StandInSTT(stt.STT[Any]):
    """Non-streaming: LiveKit cuts the audio into speech segments with the VAD first."""

    def __init__(self, language: str = "en-IN") -> None:
        super().__init__(capabilities=stt.STTCapabilities(streaming=False, interim_results=False))
        self._language = language

    @property
    def model(self) -> str:
        return "stand-in"

    @property
    def provider(self) -> str:
        return "interviewer"

    async def _recognize_impl(
        self,
        buffer: utils.AudioBuffer,
        *,
        language: NotGivenOr[str] = NOT_GIVEN,
        conn_options: APIConnectOptions,
    ) -> stt.SpeechEvent:
        seconds = utils.audio.calculate_audio_duration(buffer)
        return stt.SpeechEvent(
            type=stt.SpeechEventType.FINAL_TRANSCRIPT,
            alternatives=[
                stt.SpeechData(
                    language=LanguageCode(self._language),
                    text=stand_in_transcript(seconds),
                    confidence=1.0,
                )
            ],
        )
