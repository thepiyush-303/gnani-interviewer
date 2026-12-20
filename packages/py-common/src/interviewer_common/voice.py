"""What the API and the voice worker send each other (Phase 3a, decisions.md Q19).

The voice worker has no database access: it asks the API for the interview's script
when it joins a room, then reports transcript lines, turn timings and events, and
finally how the interview ended. Both sides import these models, so they can't drift.
"""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SpeechMode = Literal["gnani", "fake"]
Speaker = Literal["agent", "candidate"]
UtteranceKind = Literal[
    "intro", "question", "probe", "repeat", "prompt", "closing", "reply", "answer", "request"
]
"""Agent: intro, question, probe (a follow-up to the answer; Phase 5a), repeat, prompt (a
nudge, hold or mic line, an "I'm an AI" answer), closing. Candidate: reply (to the
readiness question), answer, request ("can you repeat that?", "give me a minute";
Phase 4)."""
FinalStatus = Literal["completed", "ended_by_candidate", "interrupted", "failed"]
EventType = Literal[
    "agent_joined",
    "candidate_joined",
    "candidate_left",
    "ready_confirmed",
    "question_asked",
    "repeat_requested",
    "end_requested",
    "soft_time_cap",
    "hard_time_cap",
    "speech_error",
    "recording_started",
    "recording_error",
    "stt_renewed",
    # Phase 4: turn-taking (decisions.md Q21)
    "interrupted",
    "backchannel",
    "cut_in",
    "silence_prompt",
    "no_response",
    "hold_started",
    "hold_ended",
    "mic_problem",
    "request",
    "long_answer",
    # Phase 5a: the interview director (decisions.md Q22)
    "probe_asked",
    "question_skipped",
    "integrity_flag",
    # Demo track: a spoken warning about the camera or mic (decisions.md Q24)
    "proctor_warning",
    "heartbeat",
]
"""``heartbeat`` is not stored; it only tells the API the worker is still there."""

AGENT_ROOM_PREFIX = "interview-"
CANDIDATE_IDENTITY_PREFIX = "candidate-"
RECORDER_IDENTITY_PREFIX = "recorder-"
RECORDING_PIECE_MS = 30_000
"""Length of one recording piece (D55)."""


def room_name(session_id: str) -> str:
    return f"{AGENT_ROOM_PREFIX}{session_id}"


def candidate_identity(session_id: str) -> str:
    return f"{CANDIDATE_IDENTITY_PREFIX}{session_id}"


def recorder_identity(session_id: str) -> str:
    """The hidden, listen-only participant that records the room (Phase 3b)."""
    return f"{RECORDER_IDENTITY_PREFIX}{session_id}"


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- dispatch


class DispatchMetadata(_Wire):
    """Sent with the explicit dispatch (CONV-01): which attempt this room is for."""

    session_id: str


# ---------------------------------------------------------------- begin


class SpeechSetup(_Wire):
    mode: SpeechMode
    stt_model: str
    tts_model: str
    voice: str
    language: str


class BeginRequest(_Wire):
    speech: SpeechSetup


class ScriptProbe(_Wire):
    """A prepared follow-up (plan ``Probe``): what it asks for, and its wording."""

    type: str
    text: str


class ScriptQuestion(_Wire):
    id: str
    text: str
    # Phase 5a (decisions.md Q22): what the director needs to follow up and keep time.
    probes: list[ScriptProbe] = Field(default_factory=list, max_length=6)
    variants: list[str] = Field(default_factory=list, max_length=5)
    must_cover: bool = True
    time_alloc_s: int = 180


class CandidatePreferences(_Wire):
    """The self-serve settings from pre-flight (decisions.md Q18)."""

    captions: bool = True
    slower_speech: bool = False
    extra_thinking_time: bool = False


class InterviewScript(_Wire):
    """Everything the interviewer needs to run the fixed script (D51)."""

    session_id: str
    company: str
    role: str
    candidate_first_name: str
    duration_min: int
    language: str = "en-IN"
    questions: list[ScriptQuestion]
    keyterms: list[str] = Field(default_factory=list, max_length=200)
    prefs: CandidatePreferences = Field(default_factory=CandidatePreferences)
    recording: bool = False
    """True once recording exists (Phase 3b); the disclosure mentions it only then."""
    max_probes: int = Field(default=2, ge=0, le=3)
    """Follow-ups allowed per question (plan setting; Phase 5a)."""
    warmup: bool = False
    """Open with a short, unscored warm-up question (plan setting; Phase 5a)."""
    resumed: bool = False
    """The session was already live: a new worker is taking over."""


# ---------------------------------------------------------------- reports


class UtteranceIn(_Wire):
    seq: int = Field(ge=0)
    speaker: Speaker
    kind: UtteranceKind
    question_id: str | None = Field(default=None, max_length=80)
    text: str = Field(max_length=20_000)
    started_ms: int | None = Field(default=None, ge=0)
    ended_ms: int | None = Field(default=None, ge=0)
    interrupted: bool = False
    language: str | None = Field(default=None, max_length=20)


class TurnIn(_Wire):
    """Per-turn timings in milliseconds (idea.md OBS-01, §6.12)."""

    turn_no: int = Field(ge=0)
    end_of_turn_ms: int | None = Field(default=None, ge=0)
    transcription_ms: int | None = Field(default=None, ge=0)
    reply_ms: int | None = Field(default=None, ge=0)
    tts_first_audio_ms: int | None = Field(default=None, ge=0)
    voice_to_voice_ms: int | None = Field(default=None, ge=0)


class EventIn(_Wire):
    type: EventType
    payload: dict[str, Any] = Field(default_factory=dict)
    clock_ms: int | None = Field(default=None, ge=0)


class EndRequest(_Wire):
    status: FinalStatus
    reason: str = Field(max_length=60)
    clock_ms: int = Field(ge=0)


class LatencySummary(_Wire):
    turns: int
    voice_to_voice_p50_ms: int | None = None
    voice_to_voice_p95_ms: int | None = None
    end_of_turn_p50_ms: int | None = None
    transcription_p50_ms: int | None = None
    tts_first_audio_p50_ms: int | None = None


class EndResponse(_Wire):
    status: FinalStatus
    latency: LatencySummary


class Ack(_Wire):
    ok: bool = True


def percentile(values: list[int], pct: float) -> int | None:
    """Nearest-rank percentile, as whole milliseconds; None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, min(len(ordered), math.ceil(pct / 100 * len(ordered))))
    return ordered[rank - 1]
