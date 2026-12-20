"""When the interviewer should speak up on its own (Phase 4, decisions.md Q21).

Three timers, all paused while anyone is speaking:

* the **silence ladder** (idea.md §6.8): the candidate hasn't started answering. Nudge
  at 15 s, offer to repeat at 30 s, move on at 60 s (1.5 times longer with "extra
  thinking time"). Measured from the end of the question; the nudges themselves don't
  restart it.
* the **hold check-in**: on hold ("I need a moment"), a gentle check every 2 minutes.
* the **long-answer interjection** (matrix scenario 5): an answer past its limit is
  thanked and cut short at the candidate's next pause.

Plain Python (times in seconds from any monotonic clock), so it can be tested directly.
"""

from __future__ import annotations

from dataclasses import dataclass

LADDER_S = (15.0, 30.0, 60.0)
EXTRA_TIME_FACTOR = 1.5
HOLD_CHECK_IN_S = 120.0
LONG_ANSWER_PAUSE_S = 0.8
"""A pause this long, in an answer past its limit, is where the AI takes the floor."""


@dataclass
class Pacing:
    long_answer_s: float
    extra_time: bool = False

    waiting_since: float | None = None
    """The AI finished asking and is waiting for the answer to start."""
    level: int = 0
    """Silence-ladder steps already taken for this question."""
    answer_started: float | None = None
    hold_since: float | None = None
    last_check_in: float | None = None
    long_answer_taken: bool = False

    @property
    def ladder_s(self) -> tuple[float, ...]:
        factor = EXTRA_TIME_FACTOR if self.extra_time else 1.0
        return tuple(s * factor for s in LADDER_S)

    # ------------------------------------------------------------ inputs

    def asked(self, now: float) -> None:
        """The AI finished a line that asks for an answer: wait for it afresh."""
        self.waiting_since = now
        self.level = 0
        self.answer_started = None
        self.long_answer_taken = False

    def candidate_words(self, now: float) -> None:
        """The candidate said real words (not "umm"): the answer has started."""
        if self.answer_started is None:
            self.answer_started = now
        self.waiting_since = None

    def hold(self, now: float) -> None:
        self.hold_since = now
        self.last_check_in = now

    def unhold(self) -> None:
        self.hold_since = None
        self.last_check_in = None

    # ------------------------------------------------------------ decisions

    def silence_level(self, now: float, *, busy: bool, on_hold: bool, mic_silent: bool) -> int:
        """The ladder step that is due now (1 to 3), or 0 for none."""
        if busy or on_hold or mic_silent or self.waiting_since is None:
            return 0
        if self.level >= len(LADDER_S):
            return 0
        if now - self.waiting_since >= self.ladder_s[self.level]:
            self.level += 1
            return self.level
        return 0

    def check_in_due(self, now: float, *, busy: bool) -> bool:
        if busy or self.hold_since is None or self.last_check_in is None:
            return False
        if now - self.last_check_in >= HOLD_CHECK_IN_S:
            self.last_check_in = now
            return True
        return False

    def long_answer_due(self, now: float, *, busy: bool, paused_since: float | None) -> bool:
        """Past the limit and the candidate has paused: time to move on (once per answer)."""
        if busy or self.long_answer_taken or self.answer_started is None or paused_since is None:
            return False
        if now - self.answer_started < self.long_answer_s:
            return False
        if now - paused_since < LONG_ANSWER_PAUSE_S:
            return False
        self.long_answer_taken = True
        return True
