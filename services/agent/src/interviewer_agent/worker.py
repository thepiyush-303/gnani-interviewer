"""The voice interviewer: a LiveKit Agents worker (Phase 3a, decisions.md Q19; Phase 4, Q21).

Run it with ``make dev-agent``. LiveKit sends it one job per interview room (explicit
dispatch: the API asks for it by name when the candidate joins). For each job it:

1. asks the API for the interview's script (``/begin``),
2. waits for the candidate, then speaks the fixed script (D51) through Gnani speech or
   the stand-in (D47, D48),
3. reports every transcript line, each turn's timings and notable events,
4. closes on time (soft and hard caps) or when the candidate ends it, and reports how
   the interview ended (``/end``).

Turn-taking (Phase 4): LiveKit's local audio end-of-turn model decides when an answer is
finished (D61); the candidate can talk over the AI, except during the opening and forced
closings (D62), while backchannels ("mm-hmm", "haan") and fillers ("umm") are dropped
before they can count as a turn; the AI nudges after long silences, waits on request,
cuts very long answers short at a pause and recovers when it spoke too soon.

The browser reads progress from this participant's attributes (``interview.*``) and
asks for "repeat", "hold", "resume", "end" and mic problems through LiveKit RPC.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections import deque
from collections.abc import AsyncIterable
from pathlib import Path
from typing import Any

from livekit import rtc
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    CloseEvent,
    CloseReason,
    ConversationItemAddedEvent,
    JobContext,
    JobProcess,
    ModelSettings,
    SpeechCreatedEvent,
    StopResponse,
    UserStateChangedEvent,
    cli,
    llm,
    room_io,
    stt,
)
from livekit.agents.inference import TurnDetector
from livekit.agents.types import (
    DEFAULT_API_CONNECT_OPTIONS,
    NOT_GIVEN,
    APIConnectOptions,
    NotGivenOr,
)
from livekit.agents.voice import SpeechHandle
from livekit.plugins import silero

from interviewer_agent import speech
from interviewer_agent.api_client import ApiClient, RecordingPiece, SessionEnded
from interviewer_agent.intents import Intent, classify, is_backchannel, words
from interviewer_agent.lexicon import speakable
from interviewer_agent.pacing import Pacing
from interviewer_agent.phrases import PhraseCache
from interviewer_agent.recorder import Recorder
from interviewer_agent.script import (
    INTRO_CHECK,
    INTRO_NUDGE,
    NUDGE,
    OFFER_REPEAT,
    STATIC_LINES,
    WARNINGS,
    CandidateTurn,
    InterviewDirector,
    Line,
    Stage,
)
from interviewer_agent.settings import AgentSettings
from interviewer_common.voice import (
    BeginRequest,
    DispatchMetadata,
    EndRequest,
    EventIn,
    EventType,
    FinalStatus,
    TurnIn,
    UtteranceIn,
    candidate_identity,
)

log = logging.getLogger("interviewer_agent")

# --- turn-taking (Q21 technical notes)
VAD_MIN_SILENCE_S = 0.25
"""Silence that ends a stretch of speech; the end-of-turn model then judges the turn."""
END_OF_ANSWER_S = (0.9, 3.0)
"""Wait after an answer that sounds finished, and the most it waits for one that doesn't.
The shorter one must cover Gnani's transcript delay (about 0.6-0.8 s): with 0.5 s a turn
was sometimes closed before the transcript of its last words had arrived."""
END_OF_ANSWER_EXTRA_TIME_S = (1.4, 4.5)
EARLY_ANSWER_S = 8.0
"""An answer with less speech than this is probably not over yet, even if a sentence is."""
EARLY_ANSWER_WAIT_S = 3.5
EARLY_ANSWER_WAIT_EXTRA_TIME_S = 5.0
"""How long the AI waits through a pause early in an answer (scenario 1: a 3 s pause, with
some margin). Only once the AI has stopped talking: while its line plays or is paused,
LiveKit holds the paused line until this wait is over, so a "mm-hmm" would stall it."""
CUT_IN_PATIENCE_STEP_S = 0.5
CUT_IN_PATIENCE_MAX_S = 1.5
INTERRUPT_AFTER_S = 0.5
"""Candidate speech this long while the AI talks pauses the AI. Long enough that a short
"mm-hmm" never stops it (with 0.3 s it paused for about 1.5 s per backchannel, because
Gnani's transcript, which tells a backchannel from a request, takes about a second)."""
RESUME_AFTER_S = 0.5
"""Silence after a pause that turned out to be a backchannel or a noise: the AI carries on."""
CUT_IN_HEARD_CHARS = 3
"""A transition heard no further than its lead (plus a few letters) was spoken too soon."""
TICK_S = 0.25
HEARTBEAT_S = 30.0
CLOSE_PAUSE_S = 1.5
"""Time for the browser to show "finished" before the room is closed."""

FILLERS = frozenset({"m", "hmm", "hm", "mm", "mmm", "um", "umm", "uh", "uhh", "er", "erm", "ah"})
"""Thinking noises: never a turn on their own, whoever is speaking."""
LADDER_LINES = frozenset({NUDGE, OFFER_REPEAT, INTRO_NUDGE, INTRO_CHECK})

KEEPS_THE_NEW_QUESTION = frozenset({Intent.REPEAT, Intent.CLARIFY, Intent.HOLD})
"""Requests that, said over a transition, are about the question it started."""

RPC_REPEAT = "interview.repeat"
RPC_END = "interview.end"
RPC_HOLD = "interview.hold"
RPC_RESUME = "interview.resume"
RPC_MIC = "interview.mic"
RPC_AWAY = "interview.away"
RPC_WARN = "interview.warn"
"""The candidate's page: ``away`` when they left the window (D72), ``back`` when they return."""


def _ms(seconds: float | None) -> int | None:
    return None if seconds is None else max(0, round(seconds * 1000))


def _same(a: str, b: str) -> bool:
    return " ".join(a.split()) == " ".join(b.split())


def _heard(full: str, played: str) -> bool:
    """``played`` is the start of ``full`` (an interrupted line keeps only what was heard)."""
    return " ".join(full.split()).startswith(" ".join(played.split()))


def d_closing(director: InterviewDirector) -> bool:
    return director.stage is Stage.CLOSING


def _ignore_result(future: asyncio.Future[Any]) -> None:
    if not future.cancelled():
        future.exception()  # read, so a failure isn't reported as never retrieved


def is_filler(text: str) -> bool:
    found = words(text)
    return all(w in FILLERS for w in found)


class ScriptLLM(llm.LLM[Any]):
    """Stands in for a language model: every reply comes from the script.

    ``InterviewerAgent.llm_node`` is overridden, so ``chat`` is never called; LiveKit
    only needs an LLM to exist in order to run its reply pipeline and timings.
    """

    @property
    def model(self) -> str:
        return "fixed-script"

    @property
    def provider(self) -> str:
        return "interviewer"

    def chat(
        self,
        *,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool] | None = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
        parallel_tool_calls: NotGivenOr[bool] = NOT_GIVEN,
        tool_choice: NotGivenOr[llm.ToolChoice] = NOT_GIVEN,
        extra_kwargs: NotGivenOr[dict[str, Any]] = NOT_GIVEN,
    ) -> llm.LLMStream:
        raise RuntimeError("the fixed interview script has no language model (Phase 5)")


class InterviewRun:
    """One interview attempt: the script, the clock, the transcript and the reports."""

    def __init__(
        self,
        ctx: JobContext,
        session: AgentSession[None],
        director: InterviewDirector,
        api: ApiClient,
        speech_mode: str,
    ) -> None:
        self.ctx = ctx
        self.session = session
        self.director = director
        self.api = api
        self.speech_mode = speech_mode
        self.candidate = candidate_identity(director.script.session_id)
        self._t0: float | None = None
        self._seq = 0
        self._turns = 0
        self._agent_lines: deque[Line] = deque()
        self._reply: Line | None = None
        self._pending_user_metrics: dict[str, Any] | None = None
        self._soft_cap_reported = False
        self._finished = False
        self._end_report: asyncio.Task[None] | None = None
        self.recorder: Recorder | None = None
        self.stt_renewal: speech.SttRenewal | None = None
        self.phrases: PhraseCache | None = None
        self._recording_problems: set[str] = set()
        self._candidate_joined = False
        self._tasks: set[asyncio.Task[Any]] = set()
        # Phase 4
        prefs = director.script.prefs
        self.pacing = Pacing(
            long_answer_s=director.long_answer_s, extra_time=prefs.extra_thinking_time
        )
        self.end_of_answer_s = (
            END_OF_ANSWER_EXTRA_TIME_S if prefs.extra_thinking_time else END_OF_ANSWER_S
        )
        self._patience_extra = 0.0
        self._endpointing: tuple[float, float] = self.end_of_answer_s
        """The end-of-answer waits LiveKit is using now (min, max)."""
        self._answer_speech_s = 0.0
        """How long the candidate has spoken in the current answer so far."""
        self._answer_speech_undo = 0.0
        self._speaking_from: float | None = None
        self._turn_text = ""
        """What the candidate has said in the turn in progress (final transcript pieces)."""
        self._speeches: list[tuple[SpeechHandle, Line]] = []
        """What the AI is saying or has queued, to notice lines cut off before any was heard."""
        self._reply_handle_wanted: Line | None = None
        self._maybe_cut_in: Line | None = None
        self._warned_over: set[int] = set()
        """Lines (by id) the AI cut off itself to say a proctoring warning."""
        """A transition talked over at its first words, until the candidate's turn ends."""
        self._paused_since: float | None = None
        """The candidate has been silent since (monotonic), or None while they speak."""
        self._cut_short = False
        self._mic_silent = False
        self._mic_warned = False
        self._away = False
        """The candidate's page reported they left the interview window (D72)."""
        self._goodbye_pending = False

    # ------------------------------------------------------------ clock

    def clock_s(self) -> float:
        return 0.0 if self._t0 is None else time.time() - self._t0

    def clock_ms(self) -> int:
        return round(self.clock_s() * 1000)

    def _rel_ms(self, wall: float | None) -> int | None:
        if wall is None or self._t0 is None:
            return None
        return max(0, round((wall - self._t0) * 1000))

    # ------------------------------------------------------------ helpers

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def event(self, type_: EventType, **payload: Any) -> None:
        self.api.event(EventIn(type=type_, payload=payload, clock_ms=self.clock_ms()))

    async def publish_state(self) -> None:
        d = self.director
        attributes = {
            "interview.stage": d.stage.value,
            "interview.question": str(d.question_no),
            "interview.questions": str(d.total),
            "interview.duration_s": str(round(d.soft_cap_s)),
            "interview.clock_started_ms": str(round(self._t0 * 1000)) if self._t0 else "",
            "interview.speech": self.speech_mode,
            "interview.captions": "1" if d.script.prefs.captions else "0",
            "interview.recording": "1" if d.script.recording else "0",
            "interview.hold": "1" if d.on_hold else "0",
        }
        try:
            await self.ctx.room.local_participant.set_attributes(attributes)
        except Exception:  # the screen falls back to its own defaults
            log.warning("could not publish interview state", exc_info=True)

    @property
    def busy(self) -> bool:
        """The AI is speaking, about to, or paused mid-line by the candidate."""
        s = self.session
        return s.agent_state in ("speaking", "thinking") or s.current_speech is not None

    def say(self, line: Line) -> None:
        """Speak a line now (pre-made audio when there is some, D62 interruptibility)."""
        self._agent_lines.append(line)
        frames = self.phrases.frames(line.text) if self.phrases and line.cacheable else None
        if frames and self.phrases is not None:
            handle = self.session.say(
                line.text,
                audio=self.phrases.audio(line.text),
                allow_interruptions=line.interruptible,
            )
        else:
            handle = self.session.say(line.text, allow_interruptions=line.interruptible)
        self._speeches.append((handle, line))
        self._maybe_cut_in = None  # the AI has moved on to something else
        if line.kind == "question":
            self.event("question_asked", question_id=line.question_id, by="say")
        elif line.kind == "probe":
            self.event("probe_asked", question_id=line.question_id, by="say")
        self._spawn(self.publish_state())

    # ------------------------------------------------------------ script events

    async def begin(self) -> None:
        self._t0 = time.time()
        await self.publish_state()
        self.say(self.director.opening())
        self._spawn(self._clock_loop())

    def on_candidate_turn(self, message: llm.ChatMessage) -> None:
        """Called by the agent when the candidate's turn is complete."""
        text = message.text_content or ""
        # LiveKit has finished cutting off the AI's line (if any) before this runs.
        self._settle_unheard()
        self._decide_cut_in(text)
        was_on_hold = self.director.on_hold
        before = (self.director.stage, self.director.index)
        cut_short, self._cut_short = self._cut_short, False
        turn, line = self.director.on_candidate_turn(text, self.clock_s(), cut_short=cut_short)
        self._report_director()
        self._turn_text = ""
        if (self.director.stage, self.director.index) != before or (
            line is not None and line.kind in ("repeat", "probe")
        ):
            # A new question (or the same one again): a new answer. Kept in case a cut-in
            # undoes the move and the candidate carries on with the previous answer.
            self._answer_speech_undo, self._answer_speech_s = self._answer_speech_s, 0.0
        self._tune_endpointing()
        self._post_candidate(turn, text, dict(message.metrics))
        if turn.kind == "reply":
            self.event("ready_confirmed")
        if turn.intent is not None and turn.kind == "request":
            self.event("request", intent=turn.intent.value, question_id=turn.question_id)
        if turn.intent is Intent.DONT_KNOW:
            self.event("request", intent="dont_know", question_id=turn.question_id)
        if turn.intent is Intent.GAMING:
            # D69: a note for the recruiter on the review page; the words are in the transcript.
            self.event("integrity_flag", reason="gaming", question_id=turn.question_id)
        if cut_short:
            self.event("long_answer", question_id=turn.question_id)
        if not was_on_hold and self.director.on_hold:
            self.event("hold_started", by="voice")
            self.pacing.hold(time.monotonic())
        elif was_on_hold and not self.director.on_hold:
            self.event("hold_ended", by="voice" if turn.intent is Intent.READY else "speech")
            self.pacing.unhold()
        if line is None and self._goodbye_pending and d_closing(self.director):
            # They talked over the goodbye: say it once more, in full, now they've finished.
            self._goodbye_pending = False
            line = self.director.goodbye()
            self.say(line)
            raise StopResponse()
        if line is None:
            raise StopResponse()
        if line.cacheable:
            # Pre-made audio plays at once; the reply pipeline would synthesise it again.
            self.say(line)
            raise StopResponse()
        self._reply = line
        self._reply_handle_wanted = line
        self._agent_lines.append(line)
        if line.kind == "question":
            self.event("question_asked", question_id=line.question_id)
        elif line.kind == "probe":
            self.event("probe_asked", question_id=line.question_id)
        self._spawn(self.publish_state())

    def _report_director(self) -> None:
        """Events the director noted (questions skipped for time, D67)."""
        events, self.director.events = self.director.events, []
        for type_, payload in events:
            self.event(type_, **payload)

    def take_reply(self) -> Line | None:
        line, self._reply = self._reply, None
        return line

    def on_speech_created(self, ev: SpeechCreatedEvent) -> None:
        """The reply to a turn got its speech handle (lines said directly have theirs)."""
        if ev.source == "generate_reply" and self._reply_handle_wanted is not None:
            self._speeches.append((ev.speech_handle, self._reply_handle_wanted))
            self._reply_handle_wanted = None

    def _settle_unheard(self) -> None:
        """Lines cut off before any of them played leave no transcript item behind.

        LiveKit records an interrupted line only if some of it was heard, so a transition
        the candidate talked over at once (they hadn't finished) would otherwise go
        unnoticed: the director would think the next question had been asked.
        """
        still: list[tuple[SpeechHandle, Line]] = []
        for handle, line in self._speeches:
            if not handle.done():
                still.append((handle, line))
                continue
            pending = next((i for i, x in enumerate(self._agent_lines) if x is line), None)
            if pending is None:
                continue  # it played (at least in part) and was posted
            del self._agent_lines[pending]
            if handle.interrupted:
                self._on_interrupted(line, "")
        self._speeches = still

    def _post_candidate(self, turn: CandidateTurn, text: str, metrics: dict[str, Any]) -> None:
        self._post_line(
            speaker="candidate",
            kind=turn.kind,
            question_id=turn.question_id,
            text=text,
            metrics=metrics,
            interrupted=False,
        )
        self._pending_user_metrics = metrics

    def on_item(self, ev: ConversationItemAddedEvent) -> None:
        """An AI line finished playing or was cut off (candidate lines are posted per turn)."""
        item = ev.item
        if not isinstance(item, llm.ChatMessage) or item.role != "assistant":
            return
        text = item.text_content or ""
        metrics: dict[str, Any] = dict(item.metrics)
        line = self._match_line(text, interrupted=item.interrupted)
        self._post_line(
            speaker="agent",
            kind=line.kind if line else "question",
            question_id=line.question_id if line else None,
            text=text,
            metrics=metrics,
            interrupted=item.interrupted,
        )
        user = self._pending_user_metrics
        if user is not None and metrics.get("llm_node_ttft") is not None:
            # Only replies to a turn have reply timings (pre-made lines are said directly).
            self._pending_user_metrics = None
            self.api.turn(
                TurnIn(
                    turn_no=self._turns,
                    end_of_turn_ms=_ms(user.get("end_of_turn_delay")),
                    transcription_ms=_ms(user.get("transcription_delay")),
                    reply_ms=_ms(metrics.get("llm_node_ttft")),
                    tts_first_audio_ms=_ms(metrics.get("tts_node_ttfb")),
                    voice_to_voice_ms=_ms(metrics.get("e2e_latency")),
                )
            )
            self._turns += 1
        if line is None:
            return
        if item.interrupted:
            self._on_interrupted(line, text)
            return
        if line.final and self.director.stage is Stage.CLOSING:
            reason = self.director.end_reason or "finished"
            status: FinalStatus = (
                "ended_by_candidate" if reason == "ended_by_candidate" else "completed"
            )
            self.finish(status, reason)
            return
        if line.text not in LADDER_LINES and not self.director.on_hold:
            # A question, a repeat, a nudge to go on: wait for the answer afresh.
            self.pacing.asked(time.monotonic())
        self._tune_endpointing()  # the AI has stopped talking: the answer's wait applies

    def _on_interrupted(self, line: Line, played: str) -> None:
        if id(line) in self._warned_over:
            # Cut off by a proctoring warning, not by the candidate: it is said again after
            # the warning, so this isn't a cut-in or a closing talked over.
            self._warned_over.discard(id(line))
            self.event("interrupted", kind=line.kind, question_id=line.question_id, by="warning")
            return
        self.event(
            "interrupted",
            kind=line.kind,
            question_id=line.question_id,
            heard_chars=len(played.strip()),
            of_chars=len(line.text),
        )
        heard_only_lead = len(played.strip()) <= len(line.lead) + CUT_IN_HEARD_CHARS
        if line.transition and heard_only_lead:
            # Probably a cut-in: decided once their words are known (``_decide_cut_in``).
            self._maybe_cut_in = line
        elif line.final and d_closing(self.director):
            self._goodbye_pending = True

    def _decide_cut_in(self, text: str) -> None:
        """The candidate talked over a transition's first words. If they were still
        answering, undo it: their words join the previous answer and the next question
        is asked again afterwards (idea.md §6.2 step 6). A request about the new
        question ("can you repeat that?", "give me a minute") keeps it instead."""
        line, self._maybe_cut_in = self._maybe_cut_in, None
        if line is None:
            return
        if classify(text) not in KEEPS_THE_NEW_QUESTION and self.director.cut_in():
            self._answer_speech_s += self._answer_speech_undo
            self.event("cut_in", question_id=self.director.current_question_id)
            self._raise_patience()
            self._spawn(self.publish_state())
        elif line.final and d_closing(self.director):
            self._goodbye_pending = True

    def _raise_patience(self) -> None:
        self._patience_extra = min(
            CUT_IN_PATIENCE_MAX_S, self._patience_extra + CUT_IN_PATIENCE_STEP_S
        )
        self._tune_endpointing()

    def wanted_endpointing(self, *, speaking_now_s: float = 0.0) -> tuple[float, float]:
        """How long to wait before taking the turn: (if it sounds finished, at most).

        Early in an answer a finished sentence is usually not the end of it, so the AI
        waits through a thinking pause there; a short request ("can you repeat that?")
        still gets a quick reply.
        """
        low, high = self.end_of_answer_s
        low, high = low + self._patience_extra, high + self._patience_extra
        d = self.director
        early = self._answer_speech_s + speaking_now_s < EARLY_ANSWER_S
        request = classify(self._turn_text) is not None if self._turn_text else False
        answering = d.stage in (Stage.WARMUP, Stage.QUESTIONS) and not d.on_hold and not self.busy
        if answering and early and not request:
            wait = (
                EARLY_ANSWER_WAIT_EXTRA_TIME_S
                if d.script.prefs.extra_thinking_time
                else EARLY_ANSWER_WAIT_S
            )
            low, high = max(low, wait), max(high, wait)
        return low, high

    def _tune_endpointing(self) -> None:
        speaking_now = (
            time.monotonic() - self._speaking_from if self._speaking_from is not None else 0.0
        )
        wanted = self.wanted_endpointing(speaking_now_s=speaking_now)
        if wanted == self._endpointing:
            return
        self._endpointing = wanted
        try:
            self.session.update_options(
                endpointing_opts={"min_delay": wanted[0], "max_delay": wanted[1]}
            )
        except Exception:  # a refinement; the interview goes on without it
            log.warning("could not change the end-of-answer wait", exc_info=True)

    def _match_line(self, text: str, *, interrupted: bool) -> Line | None:
        for i, line in enumerate(self._agent_lines):
            if _same(line.text, text) or (interrupted and text.strip() and _heard(line.text, text)):
                del self._agent_lines[i]
                return line
        return self._agent_lines.popleft() if self._agent_lines else None

    def _post_line(
        self,
        *,
        speaker: str,
        kind: str,
        question_id: str | None,
        text: str,
        metrics: dict[str, Any],
        interrupted: bool,
    ) -> None:
        if not text.strip():
            return
        self.api.utterance(
            UtteranceIn.model_validate(
                {
                    "seq": self._seq,
                    "speaker": speaker,
                    "kind": kind,
                    "question_id": question_id,
                    "text": text,
                    "started_ms": self._rel_ms(metrics.get("started_speaking_at")),
                    "ended_ms": self._rel_ms(metrics.get("stopped_speaking_at")),
                    "interrupted": interrupted,
                    "language": self.director.script.language if speaker == "candidate" else None,
                }
            )
        )
        self._seq += 1

    # ------------------------------------------------------------ what the candidate says

    def keep_transcript(self, text: str, *, final: bool) -> bool:
        """Whether a piece of transcript may count (the rest is dropped before LiveKit sees it).

        Fillers ("umm") never count. While the AI is mid-line (speaking, or paused because
        the candidate started talking), backchannels ("mm-hmm", "okay", "haan") don't
        either: with no words, no turn is committed and the AI carries on (CONV-07).
        """
        if is_filler(text):
            return False
        if self.busy and is_backchannel(text):
            if final:
                self.event("backchannel")
            return False
        self.pacing.candidate_words(time.monotonic())
        if final:
            # Seen before LiveKit judges the turn: a short request gets a quick reply.
            self._turn_text = f"{self._turn_text} {text}".strip()
            self._tune_endpointing()
        return True

    def on_user_state(self, ev: UserStateChangedEvent) -> None:
        now = time.monotonic()
        if ev.new_state == "speaking":
            self._paused_since = None
            self._speaking_from = now
        else:
            if self._speaking_from is not None:
                self._answer_speech_s += now - self._speaking_from
                self._speaking_from = None
            if self._paused_since is None:
                self._paused_since = now
        self._tune_endpointing()

    # ------------------------------------------------------------ controls (RPC)

    async def on_rpc(self, data: rtc.RpcInvocationData) -> str:
        if data.caller_identity != self.candidate:
            return json.dumps({"ok": False, "error": "not_the_candidate"})
        if data.method == RPC_REPEAT:
            if self.session.agent_state == "speaking":
                return json.dumps({"ok": False, "error": "busy"})
            line = self.director.repeat()
            if line is None:
                return json.dumps({"ok": False, "error": "nothing_to_repeat"})
            self.event("repeat_requested", question_id=line.question_id)
            self._end_hold("button")
            self.say(line)
            return json.dumps({"ok": True})
        if data.method == RPC_HOLD:
            was = self.director.on_hold
            line = self.director.hold()
            if line is None:
                return json.dumps({"ok": False, "error": "finished"})
            if not was:
                self.event("hold_started", by="button")
                self.pacing.hold(time.monotonic())
            if self.session.current_speech is not None:
                await self.session.interrupt()
            self.say(line)
            return json.dumps({"ok": True})
        if data.method == RPC_RESUME:
            if not self.director.on_hold:
                return json.dumps({"ok": True})
            line = self.director.resume()
            self._end_hold("button", already=True)
            if line is not None:
                self.say(line)
            return json.dumps({"ok": True})
        if data.method == RPC_AWAY:
            return await self._on_away(data.payload == "away")
        if data.method == RPC_WARN:
            return await self._on_warn(data.payload)
        if data.method == RPC_MIC:
            silent = data.payload == "silent"
            if silent != self._mic_silent:
                self._mic_silent = silent
                self.event("mic_problem", state="silent" if silent else "ok")
            if silent and not self._mic_warned:
                self._mic_warned = True
                line = self.director.mic_silent()
                if line is not None and not self.busy:
                    self.say(line)
            if not silent:
                self._mic_warned = False
            return json.dumps({"ok": True})
        if data.method == RPC_END:
            line = self.director.ended_by_candidate()
            if line is None:
                return json.dumps({"ok": True})
            self.event("end_requested")
            self.pacing.unhold()
            await self.session.interrupt(force=True)
            self.say(line)
            await self.publish_state()
            return json.dumps({"ok": True})
        return json.dumps({"ok": False, "error": "unknown_method"})

    async def _on_away(self, away: bool) -> str:
        d = self.director
        if away:
            if self._away or d.finished:
                return json.dumps({"ok": True})
            line = d.away()
            if line is None:
                return json.dumps({"ok": True})
            self._away = True
            self.event("hold_started", by="proctor")
            self.pacing.hold(time.monotonic())
            if self.session.current_speech is not None:
                await self.session.interrupt()
            self.say(line)
            return json.dumps({"ok": True})
        if not self._away:
            return json.dumps({"ok": True})
        self._away = False
        line = d.resume()
        self._end_hold("proctor", already=True)
        if line is not None:
            self.say(line)
        return json.dumps({"ok": True})

    async def _on_warn(self, kind: str) -> str:
        """The page saw or heard something (D78-D81): warn out loud at once. If the AI was
        mid-sentence it stops, warns, then says the interrupted question again, so nothing is
        lost. Lines that must play in full (the opening disclosure, the goodbye) aren't cut."""
        d = self.director
        if self._away or d.on_hold or d.finished:
            return json.dumps({"ok": False})
        if any(not h.done() and line.text in WARNINGS.values() for h, line in self._speeches):
            return json.dumps({"ok": False})  # one warning at a time
        line = d.warning(kind)
        if line is None:
            return json.dumps({"ok": False})
        speaking = self.session.current_speech
        current = next((ln for h, ln in self._speeches if h is speaking), None)
        cut: Line | None = None
        if (
            speaking is not None
            and current is not None
            and current.interruptible
            and not current.final
        ):
            cut = current
            self._warned_over.add(id(current))
            await self.session.interrupt()
        self.event("proctor_warning", warning=kind, question_id=line.question_id)
        self.say(line)
        if cut is not None and cut.kind in ("question", "probe", "repeat"):
            self.say(Line(text=cut.text, kind="repeat", question_id=cut.question_id))
        return json.dumps({"ok": True})

    def _end_hold(self, by: str, *, already: bool = False) -> None:
        if self.director.on_hold or already:
            self.director.on_hold = False
            self.event("hold_ended", by=by)
            self.pacing.unhold()

    # ------------------------------------------------------------ time

    async def _clock_loop(self) -> None:
        last_beat = time.monotonic()
        last_stt_check = 0.0
        while not self._finished:
            await asyncio.sleep(TICK_S)
            now = time.monotonic()
            clock = self.clock_s()
            d = self.director
            if not self._soft_cap_reported and clock >= d.soft_cap_s:
                self._soft_cap_reported = True
                self.event("soft_time_cap")
            if clock >= d.hard_cap_s and not d.finished:
                line = d.out_of_time()
                if line is not None:
                    self.event("hard_time_cap")
                    await self.session.interrupt(force=True)
                    self.say(line)
                    await self.publish_state()
                    continue
            if not d.finished:
                self._pace(now, clock)
            if self.stt_renewal is not None and now - last_stt_check >= 1.0:
                last_stt_check = now
                renewed = self.stt_renewal.check(
                    renew_now_allowed=self.session.agent_state == "speaking"
                )
                if renewed:
                    self.event("stt_renewed", connections=renewed)
            if now - last_beat >= HEARTBEAT_S:
                last_beat = now
                self.event("heartbeat")

    def _pace(self, now: float, clock: float) -> None:
        """Speak up on our own: silence nudges, hold check-ins, long answers (Q21)."""
        d = self.director
        busy = self.busy or self.session.user_state == "speaking"
        level = self.pacing.silence_level(
            now, busy=busy, on_hold=d.on_hold, mic_silent=self._mic_silent
        )
        if level:
            question_id = d.current_question_id
            line = d.silence(level, clock)
            self._report_director()
            if line is not None:
                self.event("silence_prompt", level=level, question_id=question_id)
                if line.kind in ("question", "closing"):
                    self.event("no_response", question_id=question_id)
                self.say(line)
            return
        if self.pacing.check_in_due(now, busy=busy):
            line = d.hold_check_in()
            if line is not None:
                self.say(line)
            return
        if not d.on_hold and self.pacing.long_answer_due(
            now, busy=self.busy, paused_since=self._paused_since
        ):
            # Past its limit and the candidate paused: take the floor (scenario 5).
            self._cut_short = True
            try:
                done = self.session.commit_user_turn()
            except RuntimeError:
                self._cut_short = False
                return
            done.add_done_callback(_ignore_result)

    # ------------------------------------------------------------ the end

    async def _report_end(self, status: FinalStatus, reason: str) -> None:
        self.director.mark_ended()
        await self.publish_state()
        if self.recorder is not None:
            # The last pieces go into the report queue, which ``end`` flushes first.
            try:
                await self.recorder.stop()
            except Exception:
                log.exception("could not finish the recording")
                self.recording_problem("stop")
        try:
            result = await self.api.end(
                EndRequest(status=status, reason=reason, clock_ms=self.clock_ms())
            )
            log.info(
                "interview ended: %s (%s), %d turns, voice-to-voice P50 %s ms, P95 %s ms",
                status,
                reason,
                result.latency.turns,
                result.latency.voice_to_voice_p50_ms,
                result.latency.voice_to_voice_p95_ms,
            )
        except (SessionEnded, Exception):
            log.exception("could not report the end of the interview")

    def _end(self, status: FinalStatus, reason: str) -> asyncio.Task[None]:
        """Report the outcome once; later calls get the same report to wait on."""
        if self._end_report is None:
            self._finished = True
            self._end_report = asyncio.create_task(self._report_end(status, reason))
        return self._end_report

    def finish(self, status: FinalStatus, reason: str) -> None:
        """End now: the outcome is fixed at once (so a second signal can't change it), then
        reported, then the room closes after a short pause."""
        if self._end_report is not None:
            return
        report = self._end(status, reason)
        self._spawn(self._close_after(report))

    async def _close_after(self, report: asyncio.Task[None]) -> None:
        await report
        await asyncio.sleep(CLOSE_PAUSE_S)
        self.session.shutdown(drain=False)

    # ------------------------------------------------------------ recording

    def clock_zero(self) -> float | None:
        return self._t0

    def recording_problem(self, where: str) -> None:
        """Recording trouble never stops the interview (Q20); it is reported once per kind."""
        if where not in self._recording_problems:
            self._recording_problems.add(where)
            self.event("recording_error", where=where)

    def on_piece_lost(self, piece: RecordingPiece) -> None:
        self.recording_problem("upload")

    async def start_recording(self, settings: AgentSettings) -> None:
        recorder = Recorder(
            settings=settings,
            room_name=self.ctx.room.name,
            session_id=self.director.script.session_id,
            candidate=self.candidate,
            agent=self.ctx.room.local_participant.identity,
            api=self.api,
            clock_zero=self.clock_zero,
            on_error=self.recording_problem,
            on_started=lambda: self.event("recording_started"),
        )
        try:
            await recorder.start()
        except Exception:
            log.exception("could not start the recording")
            self.recording_problem("start")
            return
        self.recorder = recorder

    def mark_candidate_joined(self) -> None:
        self._candidate_joined = True
        self.event("candidate_joined")

    def on_participant_left(self, participant: rtc.RemoteParticipant) -> None:
        """Any departure, including a dropped connection that LiveKit times out after ~20 s.

        The session closes by itself only on a clean leave, so this covers the rest.
        """
        if participant.identity != self.candidate or self._finished:
            return
        code = participant.disconnect_reason or rtc.DisconnectReason.UNKNOWN_REASON
        self.event("candidate_left", reason=rtc.DisconnectReason.Name(code))
        self.finish("interrupted", "candidate_left")

    def on_close(self, ev: CloseEvent) -> None:
        if self._finished:
            return
        if ev.reason == CloseReason.PARTICIPANT_DISCONNECTED:
            self.event("candidate_left")
            self.finish("interrupted", "candidate_left")
        elif ev.error is not None:
            self.event("speech_error", error=type(ev.error).__name__)
            self.finish("failed", "error")
        else:
            self.finish("interrupted", str(ev.reason.value))

    async def on_shutdown(self, reason: str) -> None:
        """The job is going away (the room closed, the worker stopped): the API must still hear
        how the interview ended, before the process exits."""
        if self._end_report is None:
            gone = self.candidate not in self.ctx.room.remote_participants
            if not self._candidate_joined:
                why = "candidate_never_joined"
            elif gone:
                why = "candidate_left"
            else:
                why = "worker_shutdown"
            log.info("job shutting down (%s) before the interview ended: %s", reason, why)
            self._end("interrupted", why)
        assert self._end_report is not None
        await self._end_report


class InterviewerAgent(Agent):
    def __init__(self, run: InterviewRun) -> None:
        super().__init__(instructions="Fixed interview script; no language model (Phase 5).")
        self.run = run

    async def on_enter(self) -> None:
        await self.run.begin()

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        self.run.on_candidate_turn(new_message)

    async def stt_node(
        self, audio: AsyncIterable[rtc.AudioFrame], model_settings: ModelSettings
    ) -> AsyncIterable[stt.SpeechEvent]:
        """Drop fillers, and backchannels said over the AI, before they can make a turn."""
        async for ev in Agent.default.stt_node(self, audio, model_settings):
            if (
                isinstance(ev, stt.SpeechEvent)
                and ev.type
                in (stt.SpeechEventType.INTERIM_TRANSCRIPT, stt.SpeechEventType.FINAL_TRANSCRIPT)
                and ev.alternatives
                and not self.run.keep_transcript(
                    ev.alternatives[0].text,
                    final=ev.type == stt.SpeechEventType.FINAL_TRANSCRIPT,
                )
            ):
                continue
            yield ev

    async def tts_node(
        self, text: AsyncIterable[str], model_settings: ModelSettings
    ) -> AsyncIterable[rtc.AudioFrame]:
        """The voice gets technical terms spelled for speaking; captions keep the original."""

        async def spoken() -> AsyncIterable[str]:
            async for chunk in text:
                yield speakable(chunk)

        async for frame in Agent.default.tts_node(self, spoken(), model_settings):
            yield frame

    async def llm_node(
        self,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool],
        model_settings: ModelSettings,
    ) -> AsyncIterable[str]:
        line = self.run.take_reply()
        if line is not None:
            yield line.text


# ---------------------------------------------------------------- the worker


_settings = AgentSettings()

server = AgentServer(
    # One process kept warm, so an interview starts without waiting for a new one.
    num_idle_processes=1,
    # LiveKit itself reads only the shell's environment, not the repository's .env:
    # hand it our settings (which read both, the shell first).
    ws_url=_settings.livekit_url,
    api_key=_settings.livekit_api_key,
    api_secret=_settings.livekit_api_secret.get_secret_value(),
)


def _prewarm(proc: JobProcess) -> None:
    proc.userdata["vad"] = silero.VAD.load(min_silence_duration=VAD_MIN_SILENCE_S)


server.setup_fnc = _prewarm


def phrase_dir(settings: AgentSettings, voice_key: str) -> Path:
    return settings.phrase_cache_dir / "".join(c if c.isalnum() else "-" for c in voice_key)


async def entrypoint(ctx: JobContext) -> None:
    settings = AgentSettings()
    meta = DispatchMetadata.model_validate_json(ctx.job.metadata or "{}")
    api = ApiClient(settings.api_base_url, settings.api_token, meta.session_id)
    setup = speech.describe(settings)
    if setup.mode == "gnani":
        log.info("speech: Gnani (%s, %s, voice %s)", setup.stt_model, setup.tts_model, setup.voice)
    else:
        log.warning(
            "speech: stand-in voice (a hum, no words): GNANI_API_KEY is empty or SPEECH_MODE=fake"
        )
    try:
        script = await api.begin(BeginRequest(speech=setup))
    except SessionEnded:
        log.info("session %s already ended; leaving", meta.session_id)
        await api.aclose()
        ctx.shutdown("session ended")
        return
    api.start()

    voice = speech.build(settings, script)
    director = InterviewDirector(script)
    low, high = END_OF_ANSWER_EXTRA_TIME_S if script.prefs.extra_thinking_time else END_OF_ANSWER_S
    session: AgentSession[None] = AgentSession(
        stt=voice.stt,
        tts=voice.tts,
        vad=ctx.proc.userdata["vad"],
        llm=ScriptLLM(),
        turn_handling={
            # D61: the local audio model; never LiveKit Cloud.
            "turn_detection": TurnDetector(version="v1-mini"),
            # Dynamic: learns how long this candidate pauses between sentences.
            "endpointing": {"mode": "dynamic", "min_delay": low, "max_delay": high},
            "interruption": {
                "enabled": True,
                "mode": "vad",
                "min_duration": INTERRUPT_AFTER_S,
                "min_words": 0,
                "resume_false_interruption": True,
                "false_interruption_timeout": RESUME_AFTER_S,
            },
            "preemptive_generation": {"enabled": False},
        },
        user_away_timeout=None,
    )
    run = InterviewRun(ctx, session, director, api, setup.mode)
    run.stt_renewal = voice.renewal
    speed = "slow" if script.prefs.slower_speech else "normal"
    voice_key = f"{setup.mode}-{setup.tts_model}-{setup.voice}-{speed}"
    run.phrases = PhraseCache(voice.tts, phrase_dir(settings, voice_key), voice_key)
    session.on("conversation_item_added", run.on_item)
    session.on("user_state_changed", run.on_user_state)
    session.on("speech_created", run.on_speech_created)
    session.on("close", run.on_close)
    # Callbacks run in order: report the outcome first, then close the API client.
    ctx.add_shutdown_callback(run.on_shutdown)
    ctx.add_shutdown_callback(api.aclose)

    await ctx.connect()
    if script.recording:  # only with the candidate's recording consent (the API decides)
        api.on_piece_lost = run.on_piece_lost
        await run.start_recording(settings)
    for method in (RPC_REPEAT, RPC_END, RPC_HOLD, RPC_RESUME, RPC_MIC, RPC_AWAY, RPC_WARN):
        ctx.room.local_participant.register_rpc_method(method, run.on_rpc)
    ctx.room.on("participant_disconnected", run.on_participant_left)
    # Pre-made phrases load (or are made, the first time) while the candidate joins.
    warm = asyncio.create_task(run.phrases.warm(STATIC_LINES))
    await ctx.wait_for_participant(identity=run.candidate)
    run.mark_candidate_joined()
    await session.start(
        InterviewerAgent(run),
        room=ctx.room,
        room_options=room_io.RoomOptions(
            participant_identity=run.candidate,
            text_input=False,  # the candidate answers by voice only
            video_input=False,
            close_on_disconnect=True,
            delete_room_on_close=True,
        ),
        record=False,  # nothing goes to LiveKit Cloud; recording is ours (Phase 3b)
    )
    with contextlib.suppress(Exception):
        log.info("pre-made phrases ready: %d of %d", await warm, len(STATIC_LINES))


server.rtc_session(entrypoint, agent_name=_settings.livekit_agent_name)


def main() -> None:
    cli.run_app(server)


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        main()
