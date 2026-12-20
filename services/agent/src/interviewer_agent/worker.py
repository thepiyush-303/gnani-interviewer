"""The voice interviewer: a LiveKit Agents worker (Phase 3a, decisions.md Q19).

Run it with ``make dev-agent``. LiveKit sends it one job per interview room (explicit
dispatch: the API asks for it by name when the candidate joins). For each job it:

1. asks the API for the interview's script (``/begin``),
2. waits for the candidate, then speaks the fixed script (D51) through Gnani speech or
   the stand-in (D47, D48),
3. reports every transcript line, each turn's timings and notable events,
4. closes on time (soft and hard caps) or when the candidate ends it, and reports how
   the interview ended (``/end``).

The browser reads progress from this participant's attributes (``interview.*``) and
asks for "repeat" and "end" through LiveKit RPC.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections import deque
from collections.abc import AsyncIterable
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
    StopResponse,
    cli,
    llm,
    room_io,
)
from livekit.agents.types import (
    DEFAULT_API_CONNECT_OPTIONS,
    NOT_GIVEN,
    APIConnectOptions,
    NotGivenOr,
)
from livekit.plugins import silero

from interviewer_agent import speech
from interviewer_agent.api_client import ApiClient, RecordingPiece, SessionEnded
from interviewer_agent.recorder import Recorder
from interviewer_agent.script import CandidateTurn, InterviewDirector, Line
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

# --- turn-taking for 3a (Q19 technical notes; Phase 4 replaces this)
VAD_MIN_SILENCE_S = 0.3
END_OF_ANSWER_S = 1.5
END_OF_ANSWER_EXTRA_TIME_S = 2.5
HEARTBEAT_S = 30.0
CLOSE_PAUSE_S = 1.5
"""Time for the browser to show "finished" before the room is closed."""

RPC_REPEAT = "interview.repeat"
RPC_END = "interview.end"


def _ms(seconds: float | None) -> int | None:
    return None if seconds is None else max(0, round(seconds * 1000))


class ScriptLLM(llm.LLM[Any]):
    """Stands in for a language model: in 3a every reply comes from the script.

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
        self._candidate_turns: deque[CandidateTurn] = deque()
        self._reply: Line | None = None
        self._pending_user_metrics: dict[str, Any] | None = None
        self._soft_cap_reported = False
        self._finished = False
        self._end_report: asyncio.Task[None] | None = None
        self.recorder: Recorder | None = None
        self.stt_renewal: speech.SttRenewal | None = None
        self._recording_problems: set[str] = set()
        self._candidate_joined = False
        self._tasks: set[asyncio.Task[Any]] = set()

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
        }
        try:
            await self.ctx.room.local_participant.set_attributes(attributes)
        except Exception:  # the screen falls back to its own defaults
            log.warning("could not publish interview state", exc_info=True)

    def say(self, line: Line) -> None:
        self._agent_lines.append(line)
        self.session.say(line.text, allow_interruptions=False)
        if line.kind == "question":
            self.event("question_asked", question_id=line.question_id, by="say")

    # ------------------------------------------------------------ script events

    async def begin(self) -> None:
        self._t0 = time.time()
        await self.publish_state()
        self.say(self.director.opening())
        self._spawn(self._clock_loop())

    def on_candidate_turn(self) -> None:
        """Called by the agent when the candidate's turn is complete."""
        turn, line = self.director.on_candidate_turn(self.clock_s())
        if turn.kind == "reply":
            self.event("ready_confirmed")
        self._candidate_turns.append(turn)
        self._reply = line
        if line is None:
            raise StopResponse()
        self._agent_lines.append(line)
        if line.kind == "question":
            self.event("question_asked", question_id=line.question_id)
        self._spawn(self.publish_state())

    def take_reply(self) -> Line | None:
        line, self._reply = self._reply, None
        return line

    def on_item(self, ev: ConversationItemAddedEvent) -> None:
        item = ev.item
        if not isinstance(item, llm.ChatMessage) or item.role not in ("user", "assistant"):
            return
        text = item.text_content or ""
        metrics: dict[str, Any] = dict(item.metrics)
        if item.role == "user":
            turn = self._candidate_turns.popleft() if self._candidate_turns else None
            self._post_line(
                speaker="candidate",
                kind=turn.kind if turn else "answer",
                question_id=turn.question_id if turn else self.director.current_question_id,
                text=text,
                metrics=metrics,
                interrupted=False,
            )
            self._pending_user_metrics = metrics
            return
        line = self._match_line(text)
        self._post_line(
            speaker="agent",
            kind=line.kind if line else "question",
            question_id=line.question_id if line else None,
            text=text,
            metrics=metrics,
            interrupted=item.interrupted,
        )
        user = self._pending_user_metrics
        if user is not None and line is not None and line.kind in ("question", "closing"):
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
        if line is not None and line.final:
            reason = self.director.end_reason or "finished"
            status: FinalStatus = (
                "ended_by_candidate" if reason == "ended_by_candidate" else "completed"
            )
            self.finish(status, reason)

    def _match_line(self, text: str) -> Line | None:
        for i, line in enumerate(self._agent_lines):
            if line.text.strip() == text.strip():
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
            self.say(line)
            return json.dumps({"ok": True})
        if data.method == RPC_END:
            line = self.director.ended_by_candidate()
            if line is None:
                return json.dumps({"ok": True})
            self.event("end_requested")
            await self.session.interrupt(force=True)
            self.say(line)
            await self.publish_state()
            return json.dumps({"ok": True})
        return json.dumps({"ok": False, "error": "unknown_method"})

    # ------------------------------------------------------------ time

    async def _clock_loop(self) -> None:
        last_beat = time.monotonic()
        while not self._finished:
            await asyncio.sleep(1.0)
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
            if self.stt_renewal is not None:
                renewed = self.stt_renewal.check(
                    renew_now_allowed=self.session.agent_state == "speaking"
                )
                if renewed:
                    self.event("stt_renewed", connections=renewed)
            if time.monotonic() - last_beat >= HEARTBEAT_S:
                last_beat = time.monotonic()
                self.event("heartbeat")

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
        super().__init__(instructions="Fixed interview script; no language model (Phase 3a).")
        self.run = run

    async def on_enter(self) -> None:
        await self.run.begin()

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        self.run.on_candidate_turn()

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


async def entrypoint(ctx: JobContext) -> None:
    settings = AgentSettings()
    meta = DispatchMetadata.model_validate_json(ctx.job.metadata or "{}")
    api = ApiClient(settings.api_base_url, settings.api_token, meta.session_id)
    setup = speech.describe(settings)
    if setup.mode == "gnani":
        log.info("speech: Gnani (%s, %s, voice %s)", setup.stt_model, setup.tts_model, setup.voice)
    else:
        log.warning("speech: stand-in voice (a hum, no words): GNANI_API_KEY is not set")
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
    end_of_answer = (
        END_OF_ANSWER_EXTRA_TIME_S if script.prefs.extra_thinking_time else END_OF_ANSWER_S
    )
    session: AgentSession[None] = AgentSession(
        stt=voice.stt,
        tts=voice.tts,
        vad=ctx.proc.userdata["vad"],
        llm=ScriptLLM(),
        turn_handling={
            "turn_detection": "vad",
            "endpointing": {
                "mode": "fixed",
                "min_delay": end_of_answer - VAD_MIN_SILENCE_S,
                "max_delay": end_of_answer + 3.0,
            },
            "interruption": {"enabled": False},  # Q19: no barge-in in 3a
            "preemptive_generation": {"enabled": False},
        },
        user_away_timeout=None,
    )
    run = InterviewRun(ctx, session, director, api, setup.mode)
    run.stt_renewal = voice.renewal
    session.on("conversation_item_added", run.on_item)
    session.on("close", run.on_close)
    # Callbacks run in order: report the outcome first, then close the API client.
    ctx.add_shutdown_callback(run.on_shutdown)
    ctx.add_shutdown_callback(api.aclose)

    await ctx.connect()
    if script.recording:  # only with the candidate's recording consent (the API decides)
        api.on_piece_lost = run.on_piece_lost
        await run.start_recording(settings)
    for method in (RPC_REPEAT, RPC_END):
        ctx.room.local_participant.register_rpc_method(method, run.on_rpc)
    ctx.room.on("participant_disconnected", run.on_participant_left)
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


server.rtc_session(entrypoint, agent_name=_settings.livekit_agent_name)


def main() -> None:
    cli.run_app(server)


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        main()
