"""Integrity signals (decisions.md Q23, D71-D72; idea.md §6.10).

Every signal is a note for a person to check. None of them changes a score or rejects
anyone. Each kind carries a plain explanation and the usual innocent causes, shown next to
the flag on the review page.

Browser signals come from the candidate's page (proctoring); ``integrity_flag`` comes from
the voice worker when a spoken request tries to game the interviewer (Phase 5a, D69).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ProctorEventType = Literal[
    "proctor_setup",
    "focus_lost",
    "fullscreen_exit",
    "screen_share_stopped",
    "camera_off",
    "face_missing",
    "multiple_faces",
    "looking_away",
    "possible_reading",
    "other_voice",
]
PROCTOR_EVENT_TYPES: tuple[str, ...] = ProctorEventType.__args__  # type: ignore[attr-defined]

Severity = Literal["low", "medium", "high"]


@dataclass(frozen=True)
class FlagKind:
    label: str
    explanation: str
    innocent_causes: str
    severity: Severity


FLAG_KINDS: dict[str, FlagKind] = {
    "integrity_flag": FlagKind(
        label="Asked the interviewer to break its rules",
        explanation=(
            "The candidate asked for the answer, a score, or the interviewer's instructions. "
            "The interviewer declined and carried on."
        ),
        innocent_causes="A joke, or curiosity about how the AI works.",
        severity="high",
    ),
    "focus_lost": FlagKind(
        label="Left the interview window",
        explanation="The interview tab was hidden or another window took focus.",
        innocent_causes=(
            "A system notification, an accidental click outside the window, or checking the "
            "job description."
        ),
        severity="medium",
    ),
    "fullscreen_exit": FlagKind(
        label="Left full screen",
        explanation="The interview left full screen.",
        innocent_causes="Pressing Esc by accident, or a system pop-up.",
        severity="low",
    ),
    "screen_share_stopped": FlagKind(
        label="Stopped sharing the screen",
        explanation="Screen sharing stopped during the interview.",
        innocent_causes='Clicking "Stop sharing" by mistake, or the browser ending the share.',
        severity="medium",
    ),
    "camera_off": FlagKind(
        label="Camera turned off",
        explanation="The camera stopped sending video.",
        innocent_causes="Another app took the camera, or the camera was unplugged.",
        severity="medium",
    ),
    "face_missing": FlagKind(
        label="No face seen",
        explanation="No face was visible to the camera for a while.",
        innocent_causes="Poor lighting, leaning out of frame, or the camera moved.",
        severity="medium",
    ),
    "multiple_faces": FlagKind(
        label="More than one person seen",
        explanation="The camera saw more than one face.",
        innocent_causes="Someone walked past, or a face in a picture or on a screen behind.",
        severity="high",
    ),
    "looking_away": FlagKind(
        label="Looked away from the screen for long stretches",
        explanation=(
            "While answering, the candidate's head or eyes were turned away from the screen "
            "for several seconds at a time."
        ),
        innocent_causes=(
            "Many people look away while thinking. A second monitor, camera placement, "
            "glasses glare or an eye condition can all cause this."
        ),
        severity="low",
    ),
    "possible_reading": FlagKind(
        label="Eye movement like reading",
        explanation=(
            "While speaking, the eyes moved repeatedly across and back, the pattern of "
            "reading lines of text."
        ),
        innocent_causes=(
            "Reading their own notes about the role, or a habit of scanning while thinking. "
            "This is a weak signal: watch the video before drawing any conclusion."
        ),
        severity="medium",
    ),
    "other_voice": FlagKind(
        label="Another voice heard",
        explanation=(
            "The microphone picked up speech while the camera saw the candidate's lips "
            "closed, or no face at all. The interviewer warned out loud."
        ),
        innocent_causes=(
            "A TV or someone talking nearby, speakers instead of headphones, or speaking "
            "with little lip movement. Listen to the recording at this moment."
        ),
        severity="medium",
    ),
}
"""Kinds shown as flags. ``proctor_setup`` is context, not a flag."""

CONTENT_EVENT_TYPES = frozenset({"integrity_flag", "proctor_warning", *PROCTOR_EVENT_TYPES})
"""They describe the candidate, so only people who may see the transcript see them."""
"""About the candidate, not the technology: shown only to people who may see the transcript."""


@dataclass(frozen=True)
class Flag:
    type: str
    label: str
    explanation: str
    innocent_causes: str
    severity: Severity
    clock_ms: int | None
    duration_ms: int | None
    detail: dict[str, object]


def flags_from(events: list[tuple[str, int | None, dict[str, object]]]) -> list[Flag]:
    """Integrity flags, in time order, from ``(type, clock_ms, payload)`` events."""
    out: list[Flag] = []
    for type_, clock_ms, payload in events:
        kind = FLAG_KINDS.get(type_)
        if kind is None:
            continue
        duration = payload.get("duration_ms")
        out.append(
            Flag(
                type=type_,
                label=kind.label,
                explanation=kind.explanation,
                innocent_causes=kind.innocent_causes,
                severity=kind.severity,
                clock_ms=clock_ms,
                duration_ms=int(duration) if isinstance(duration, int | float) else None,
                detail={k: v for k, v in payload.items() if k != "duration_ms"},
            )
        )
    return sorted(out, key=lambda f: (f.clock_ms is None, f.clock_ms or 0))
