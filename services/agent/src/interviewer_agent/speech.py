"""Which speech services the interviewer uses: Gnani (D47) or the stand-in (D48)."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from livekit.agents import stt, tts
from livekit.plugins import gnani

from interviewer_agent.fake_speech import StandInSTT, StandInTTS
from interviewer_agent.settings import GNANI_STT_MODEL, GNANI_TTS_MODEL, AgentSettings
from interviewer_common.voice import InterviewScript, SpeechSetup

SLOWER_SPEED = 0.85
"""The candidate's "slower AI speech" setting (Q19 technical note). timbre-v3.0 accepts
0.8 to 1.2."""
TTS_SAMPLE_RATE = 24_000  # idea.md §6.4
STT_MIN_SILENCE_MS = 300
"""Gnani closes a piece of speech after this much silence (its default is 500 ms). Shorter
means the transcript arrives sooner; LiveKit joins the pieces into one turn (idea.md §2)."""


def describe(settings: AgentSettings, language: str = "en-IN") -> SpeechSetup:
    mode = settings.resolved_speech_mode
    if mode == "gnani":
        return SpeechSetup(
            mode="gnani",
            stt_model=GNANI_STT_MODEL,
            tts_model=GNANI_TTS_MODEL,
            voice=settings.voice,
            language=language,
        )
    return SpeechSetup(
        mode="fake", stt_model="stand-in", tts_model="stand-in", voice="stand-in", language=language
    )


STT_RENEW_AFTER_S = 13 * 60
"""Gnani ends a speech-to-text connection after 15 minutes (Q20 technical notes)."""


class SttRenewal:
    """Renews Gnani's speech-to-text connections before the 15-minute limit cuts them.

    The plugin reconnects by itself when Gnani closes a connection, but that cut can land
    in the middle of an answer. The worker calls :meth:`check` every second and allows a
    renewal only while the AI is speaking (the candidate's words aren't being listened to
    then, Q19). The plugin's reconnect finishes any utterance in progress before closing.
    Extra renewals are harmless: Gnani's own idle timeout may also have reconnected.
    """

    def __init__(
        self,
        engine: stt.STT[Any],
        *,
        after_s: float = STT_RENEW_AFTER_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._engine = engine
        self._after_s = after_s
        self._clock = clock
        self._since: dict[int, float] = {}

    def check(self, *, renew_now_allowed: bool) -> int:
        """Notes new connections; renews old ones if allowed. Returns how many it renewed."""
        streams = list(getattr(self._engine, "_streams", ()) or ())
        now = self._clock()
        alive = {id(stream) for stream in streams}
        self._since = {k: v for k, v in self._since.items() if k in alive}
        renewed = 0
        for stream in streams:
            since = self._since.setdefault(id(stream), now)
            if not renew_now_allowed or now - since < self._after_s:
                continue
            reconnect = getattr(stream, "_reconnect_for_new_handshake", None)
            if reconnect is None or getattr(stream, "_ws", None) is None:
                continue
            reconnect()
            self._since[id(stream)] = now
            renewed += 1
        return renewed


@dataclass
class Speech:
    stt: stt.STT[Any]
    tts: tts.TTS[Any]
    renewal: SttRenewal | None = None


def build(settings: AgentSettings, script: InterviewScript) -> Speech:
    if settings.resolved_speech_mode == "fake":
        return Speech(stt=StandInSTT(script.language), tts=StandInTTS())
    key = settings.gnani_api_key.get_secret_value() if settings.gnani_api_key else None
    recogniser = gnani.STT(
        api_key=key,
        model=GNANI_STT_MODEL,
        language=script.language,
        keyterms=script.keyterms or None,
        topic=f"A job interview for the {script.role} role.",
        min_silence_ms=STT_MIN_SILENCE_MS,
    )
    return Speech(
        stt=recogniser,
        renewal=SttRenewal(recogniser),
        tts=gnani.TTS(
            api_key=key,
            model=GNANI_TTS_MODEL,
            voice=settings.voice,
            language=script.language,
            speed=SLOWER_SPEED if script.prefs.slower_speech else None,
            sample_rate=TTS_SAMPLE_RATE,
            encoding="linear_pcm",
            container="raw",
            synthesize_method="websocket",
        ),
    )
