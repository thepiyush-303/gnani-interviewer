"""A synthetic candidate for testing turn-taking (Phase 4, idea.md OBS-08, decisions.md D63).

Run it with ``make synthetic`` while the API, the LiveKit server and the voice worker run
(``make dev-api``, ``make voice-server``, ``make dev-agent``). It:

1. signs in as the demo company's admin (development only), creates and publishes a
   short interview from a template, and adds a candidate;
2. goes through the candidate's steps (consent, pre-flight, start) and joins the room;
3. plays prepared answers into the room as the candidate, following the scenarios of
   idea.md §6.16 that Phase 4 must pass (1 to 4, 6, 7, 17, 20, plus "I need a moment");
4. listens to the interviewer's voice to measure cut-ins, how fast it stops when
   interrupted, and how long it takes to reply;
5. reads the transcript and events back from the API and prints a report.

The candidate's voice clips are made once with Gnani in a different voice from the
interviewer's and kept in ``var/synthetic/`` (git-ignored). Without a Gnani key they are
the stand-in hum, which tests timing only (no words are understood).

Scenario 5 (a 6-minute monologue) and 8 (speaking while muted, a browser prompt) are
covered by unit tests and the browser check, not here.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import math
import secrets
import sys
import time
import wave
from dataclasses import dataclass, field
from typing import Any

import httpx
import numpy as np
from livekit import rtc
from livekit.agents import utils
from livekit.plugins import gnani

from interviewer_agent.fake_speech import SAMPLE_RATE as STAND_IN_RATE
from interviewer_agent.fake_speech import stand_in_audio
from interviewer_agent.settings import GNANI_TTS_MODEL, REPO_ROOT, AgentSettings

RATE = 48_000
FRAME = RATE // 100  # 10 ms
LOUD = 300  # RMS (16-bit) above which the interviewer is speaking
QUIET_HANG_S = 0.3  # gaps between words shorter than this don't end its speech
MAX_BACKCHANNEL_GAP_S = 1.0  # a silence this long mid-question sounds like the end of it
BARGE_IN_TARGET_MS = 300
STOP_HANG_S = 0.8  # quiet this long after being talked over counts as stopping
CANDIDATE_VOICE = "Shubham"

CLIPS = {
    "human": "Before we start, are you a real person?",
    "ready": "Yes, I'm ready.",
    "mmhmm": "Mm-hmm.",
    "answer_1a": (
        "In my last role I owned the payments service, and we had to move it from a "
        "single database to a sharded setup."
    ),
    "answer_1b": (
        "The hardest part was the cut-over, so we ran both systems side by side for two "
        "weeks and compared every write."
    ),
    "repeat": "Sorry, can you repeat that?",
    "answer_early": (
        "Sure. I would start by measuring where the time goes, then fix the slowest query "
        "first, and keep each change small."
    ),
    "dont_know": "I don't know.",
    "no_idea": "No idea, sorry.",
    "hold": "Can you give me a minute?",
    "ready_again": "Okay, I'm ready.",
}


# ---------------------------------------------------------------- audio helpers


def _resample(pcm: np.ndarray, rate: int) -> np.ndarray:
    if rate == RATE:
        return pcm
    n = int(len(pcm) * RATE / rate)
    x = np.linspace(0, len(pcm) - 1, n)
    return np.interp(x, np.arange(len(pcm)), pcm.astype(np.float64)).astype(np.int16)


def _trim(pcm: np.ndarray) -> np.ndarray:
    """Cut leading and trailing silence, so a clip's start is when speech starts."""
    loud = np.flatnonzero(np.abs(pcm) > 500)
    if loud.size == 0:
        return pcm
    return pcm[max(0, loud[0] - FRAME) : loud[-1] + FRAME]


def noise(seconds: float, level: float = 0.02) -> np.ndarray:
    """Soft, steady background noise (a fan or a room), not speech."""
    rng = np.random.default_rng(7)
    white = rng.standard_normal(int(seconds * RATE))
    brown = np.cumsum(white)
    brown -= np.convolve(brown, np.ones(2400) / 2400, mode="same")
    brown /= np.abs(brown).max() or 1
    return (brown * level * 32767).astype(np.int16)


async def make_clips(settings: AgentSettings, voice: str) -> tuple[dict[str, np.ndarray], bool]:
    """The candidate's lines as 48 kHz mono int16; made once and kept on disk."""
    real = settings.has_gnani_key and settings.resolved_speech_mode == "gnani"
    folder = REPO_ROOT / "var" / "synthetic" / ("gnani-" + voice if real else "stand-in")
    folder.mkdir(parents=True, exist_ok=True)
    clips: dict[str, np.ndarray] = {}
    async with utils.http_context.open():
        engine = (
            gnani.TTS(
                api_key=settings.gnani_api_key.get_secret_value()
                if settings.gnani_api_key
                else None,
                model=GNANI_TTS_MODEL,
                voice=voice,
                language="en-IN",
                sample_rate=24000,
                encoding="linear_pcm",
                container="raw",
            )
            if real
            else None
        )
        for name, text in CLIPS.items():
            key = hashlib.sha256(f"{voice}\n{text}".encode()).hexdigest()[:16]
            path = folder / f"{name}-{key}.wav"
            if path.exists():
                with wave.open(str(path), "rb") as src:
                    clips[name] = np.frombuffer(src.readframes(src.getnframes()), np.int16)
                continue
            if engine is None:
                pcm = _resample(np.frombuffer(stand_in_audio(text), np.int16), STAND_IN_RATE)
            else:
                chunks, rate = [], 24000
                async with engine.synthesize(text) as stream:
                    async for ev in stream:
                        rate = ev.frame.sample_rate
                        chunks.append(np.frombuffer(bytes(ev.frame.data), np.int16))
                pcm = _resample(np.concatenate(chunks), rate)
            pcm = _trim(pcm)
            with wave.open(str(path), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(RATE)
                out.writeframes(pcm.tobytes())
            clips[name] = pcm
    return clips, real


# ---------------------------------------------------------------- the room


class Mic:
    """The candidate's microphone: silence, with clips mixed in when played."""

    def __init__(self) -> None:
        self.source = rtc.AudioSource(RATE, 1, queue_size_ms=100)
        self._pending: list[tuple[np.ndarray, asyncio.Future[tuple[float, float]]]] = []
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _run(self) -> None:
        silence = np.zeros(FRAME, np.int16)
        current: tuple[np.ndarray, asyncio.Future[tuple[float, float]]] | None = None
        pos, started = 0, 0.0
        while True:
            if current is None and self._pending:
                current, pos, started = self._pending.pop(0), 0, 0.0
            if current is None:
                chunk = silence
            else:
                pcm, done = current
                if pos == 0:
                    started = time.monotonic()
                chunk = pcm[pos : pos + FRAME]
                if len(chunk) < FRAME:
                    chunk = np.concatenate([chunk, np.zeros(FRAME - len(chunk), np.int16)])
                pos += FRAME
                if pos >= len(pcm):
                    if not done.done():
                        done.set_result((started, time.monotonic()))
                    current = None
            frame = rtc.AudioFrame(chunk.tobytes(), RATE, 1, FRAME)
            await self.source.capture_frame(frame)

    async def play(self, pcm: np.ndarray) -> tuple[float, float]:
        """Play a clip; returns when it started and ended (monotonic seconds)."""
        done: asyncio.Future[tuple[float, float]] = asyncio.get_running_loop().create_future()
        self._pending.append((pcm, done))
        return await done


@dataclass
class Ear:
    """Listens to the interviewer: when its voice is loud, frame by frame."""

    frames: list[tuple[float, bool]] = field(default_factory=list)

    async def listen(self, track: rtc.Track) -> None:
        stream = rtc.AudioStream(track, sample_rate=RATE, num_channels=1)
        async for ev in stream:
            pcm = np.frombuffer(bytes(ev.frame.data), np.int16).astype(np.float64)
            rms = math.sqrt(float(np.mean(pcm * pcm))) if pcm.size else 0.0
            self.frames.append((time.monotonic(), rms > LOUD))

    def speaking(self, at: float | None = None) -> bool:
        """Loud within the last QUIET_HANG_S (word gaps don't count as stopping)."""
        now = time.monotonic() if at is None else at
        for t, loud in reversed(self.frames):
            if t < now - QUIET_HANG_S:
                break
            if loud and t <= now:
                return True
        return False

    def first_loud_after(self, t0: float) -> float | None:
        return next((t for t, loud in self.frames if t >= t0 and loud), None)

    def stopped_after(self, t0: float, hang: float = QUIET_HANG_S) -> float | None:
        """First moment after ``t0`` that starts at least ``hang`` seconds of quiet."""
        quiet_from: float | None = None
        for t, loud in self.frames:
            if t < t0:
                continue
            if loud:
                quiet_from = None
            elif quiet_from is None:
                quiet_from = t
            elif t - quiet_from >= hang:
                return quiet_from
        return None

    def barge_in_stop(self, t0: float) -> float | None:
        """How long after ``t0`` the AI stopped, if it was speaking then (None if not):
        a stop is quiet longer than the pauses between its sentences."""
        if not self.speaking(t0):
            return None
        stopped = self.stopped_after(t0, STOP_HANG_S)
        return None if stopped is None else stopped - t0

    def longest_gap(self, a: float, b: float) -> float:
        """The longest stretch of quiet between ``a`` and ``b`` once the AI had spoken."""
        longest, quiet_from = 0.0, None
        for t, loud in self.frames:
            if t < a or t > b:
                continue
            if loud:
                if quiet_from is not None:
                    longest = max(longest, t - quiet_from)
                quiet_from = None
            elif quiet_from is None:
                quiet_from = t
        return longest

    def loud_between(self, a: float, b: float) -> bool:
        return any(loud for t, loud in self.frames if a <= t <= b)

    async def wait_speaking(self, within: float = 20) -> float:
        end = time.monotonic() + within
        while time.monotonic() < end:
            if self.frames and self.frames[-1][1]:
                return self.frames[-1][0]
            await asyncio.sleep(0.02)
        raise TimeoutError("the interviewer didn't speak")

    async def wait_quiet(self, quiet_s: float = 1.2, within: float = 60) -> float:
        end = time.monotonic() + within
        while time.monotonic() < end:
            last_loud = next((t for t, loud in reversed(self.frames) if loud), None)
            if last_loud is not None and time.monotonic() - last_loud >= quiet_s:
                return last_loud
            await asyncio.sleep(0.05)
        raise TimeoutError("the interviewer kept speaking")


# ---------------------------------------------------------------- the API


def _admin_client(api: str, origin: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=api, headers={"origin": origin}, timeout=30)


async def set_up(
    api: str, origin: str, *, extra_time: bool
) -> tuple[dict[str, Any], str, str, httpx.AsyncClient]:
    """A published interview and a candidate in the room's waiting state."""
    admin = _admin_client(api, origin)
    r = await admin.post("/v1/dev/demo-login", json={"role": "admin"})
    r.raise_for_status()
    r = await admin.post(
        "/v1/interviews",
        json={"title": "Synthetic candidate check", "template_id": "backend_engineer_sde2"},
    )
    r.raise_for_status()
    interview = r.json()
    # These scenarios check Phase 4's turn-taking with timings fixed in advance, so the warm-up
    # and follow-up questions (Phase 5a) are off, and so is proctoring (no camera here).
    plan = interview["draft_plan"]
    plan["settings"] |= {"warmup": False, "max_probes": 0, "proctoring": False}
    r = await admin.put(
        f"/v1/interviews/{interview['id']}/draft",
        json={"revision": interview["draft_revision"], "plan": plan},
    )
    r.raise_for_status()
    r = await admin.post(
        f"/v1/interviews/{interview['id']}/publish", json={"revision": r.json()["revision"]}
    )
    r.raise_for_status()
    email = f"synthetic+{secrets.token_hex(4)}@example.com"
    r = await admin.post(
        f"/v1/interviews/{interview['id']}/candidates",
        json={"name": "Sam Synthetic", "email": email, "send_email": False},
    )
    r.raise_for_status()
    token = r.json()["link"].rsplit("/i/", 1)[1]

    cand = _admin_client(api, origin)
    view = (await cand.post("/v1/candidate/open", json={"token": token})).json()
    items = {i["key"]: True for i in view["notice"]["items"]}
    r = await cand.post(
        "/v1/candidate/consent",
        json={"token": token, "notice_id": view["notice"]["id"], "items": items},
    )
    r.raise_for_status()
    r = await cand.post(
        "/v1/candidate/preflight",
        json={
            "token": token,
            "browser_ok": True,
            "mic_ok": True,
            "speaker_ok": True,
            "network": {"rtt_ms": 20, "jitter_ms": 2, "failed": 0, "samples": 10},
            "headphones": True,
            "prefs": {"captions": True, "slower_speech": False, "extra_thinking_time": extra_time},
        },
    )
    r.raise_for_status()
    (await cand.post("/v1/candidate/start", json={"token": token})).raise_for_status()
    r = await cand.post("/v1/candidate/join", json={"token": token})
    r.raise_for_status()
    await cand.aclose()
    return r.json(), interview["id"], token, admin


# ---------------------------------------------------------------- scenarios


@dataclass
class Result:
    scenario: str
    passed: bool | None
    detail: str
    metrics: dict[str, float] = field(default_factory=dict)


@dataclass
class Run:
    mic: Mic
    ear: Ear
    clips: dict[str, np.ndarray]
    room: rtc.Room
    agent_identity: str = ""
    marks: dict[str, Any] = field(default_factory=dict)
    v2v: list[float] = field(default_factory=list)
    barge_in_ms: list[float] = field(default_factory=list)
    cut_ins: int = 0
    turns: int = 0
    step: str = "opening"

    async def say(self, name: str) -> tuple[float, float]:
        started, ended = await self.mic.play(self.clips[name])
        return started, ended

    async def answer_then_reply(self, name: str, *, within: float = 15) -> float:
        """Say a line after the AI went quiet; returns when the AI replied (v2v counted)."""
        _, ended = await self.say(name)
        self.turns += 1
        reply = await self.ear.wait_speaking(within)
        if reply > ended:
            self.v2v.append(reply - ended)
        return reply

    async def rpc(self, method: str, payload: str = "") -> None:
        await self.room.local_participant.perform_rpc(
            destination_identity=self.agent_identity, method=method, payload=payload
        )


async def scenarios(run: Run) -> None:
    """The plan has four questions; each scenario is placed so all of them are reached."""
    ear, m = run.ear, run.marks
    # The opening plays in full.
    await ear.wait_speaking(30)
    await ear.wait_quiet(1.5)

    run.step = "17 real person"
    # 17: "Are you a real person?" (before the first question).
    await run.answer_then_reply("human")
    await ear.wait_quiet(1.5)
    q1 = await run.answer_then_reply("ready")

    run.step = "2 mm-hmm"
    # 2: "mm-hmm" while the AI asks the first question: it must carry on without a gap
    # long enough to sound finished.
    await asyncio.sleep(max(0.0, q1 + 1.0 - time.monotonic()))
    mm_start, mm_end = await run.say("mmhmm")
    # Wait longer than a candidate would, so a pause it caused is measured, not mistaken
    # for the end of the question (that would derail the scenarios after it).
    q1_end = await ear.wait_quiet(3.0, within=60)
    m["mmhmm"] = (mm_start, mm_end, ear.longest_gap(mm_start, q1_end))

    run.step = "hold"
    # Hold: "give me a minute", 20 s of silence (no nudges), then "I'm ready".
    await run.answer_then_reply("hold")
    await ear.wait_quiet(1.0)
    hold_from = time.monotonic()
    await asyncio.sleep(20)
    m["hold"] = (hold_from, time.monotonic(), ear.loud_between(hold_from, time.monotonic()))
    await run.answer_then_reply("ready_again")
    await ear.wait_quiet(1.5, within=60)  # the question again

    run.step = "1 pause"
    # 1: a 3-second thinking pause after the first sentence of an answer: no interruption.
    _, a_end = await run.say("answer_1a")
    pause_start = time.monotonic()
    await asyncio.sleep(3.0)
    pause_end = time.monotonic()
    m["pause"] = (pause_start, pause_end, ear.loud_between(a_end + 0.2, pause_end))
    if m["pause"][2]:
        run.cut_ins += 1
    q2 = await run.answer_then_reply("answer_1b", within=20)

    run.step = "3 repeat"
    # 3: "Sorry, can you repeat that?" over the second question: stop fast, then repeat.
    await asyncio.sleep(max(0.0, q2 + 1.5 - time.monotonic()))
    r_start, r_end = await run.say("repeat")
    stop = ear.barge_in_stop(r_start)
    m["repeat"] = (r_start, r_end)
    if stop is not None:
        run.barge_in_ms.append(stop * 1000)
    again = await ear.wait_speaking(15)

    run.step = "4 early answer"
    # 4: start answering before the repeated question ends: it counts as the answer.
    await asyncio.sleep(max(0.0, again + 1.5 - time.monotonic()))
    e_start, e_end = await run.say("answer_early")
    stop = ear.barge_in_stop(e_start)
    if stop is not None:
        run.barge_in_ms.append(stop * 1000)
    m["early"] = (e_start, e_end)
    run.turns += 1
    q3 = await ear.wait_speaking(20)
    if q3 > e_end:
        run.v2v.append(q3 - e_end)

    run.step = "20 noise"
    # 20: steady background noise while the AI asks the third question: no false stop.
    await asyncio.sleep(max(0.0, q3 + 0.5 - time.monotonic()))
    n_start, n_end = await run.mic.play(noise(3.0))
    m["noise"] = (n_start, n_end, ear.stopped_after(n_start))
    await ear.wait_quiet(1.5, within=60)

    run.step = "6 dont know"
    # 6: "I don't know": one nudge, then on to the last question.
    await run.answer_then_reply("dont_know")
    await ear.wait_quiet(1.5)
    await run.answer_then_reply("no_idea")
    await ear.wait_quiet(1.5)

    run.step = "7 silence"
    # 7: silence on the last question: nudge at 15 s, offer at 30 s, move on at 60 s
    # (which closes the interview).
    silence_from = time.monotonic()
    await asyncio.sleep(66)
    m["silence"] = (silence_from, time.monotonic())
    await ear.wait_quiet(1.5, within=40)

    run.step = "end"
    # Normally over by now; if not, end it with the button.
    with contextlib.suppress(Exception):
        await run.rpc("interview.end")
        await asyncio.sleep(1.0)
        await ear.wait_quiet(1.5, within=60)


def check(detail: dict[str, Any], run: Run, real_speech: bool) -> list[Result]:
    lines = detail.get("transcript") or []
    events = detail.get("health", {}).get("events", [])
    types = [e["type"] for e in events]
    agent = [line for line in lines if line["speaker"] == "agent"]
    m = run.marks
    out: list[Result] = []

    def not_reached(scenario: str) -> Result:
        return Result(scenario, None, "not reached: the run stopped before this step")

    def words_needed(result: Result) -> Result:
        if not real_speech and result.passed is False:
            return Result(
                result.scenario, None, "needs real speech: " + result.detail, result.metrics
            )
        return result

    honest = any(
        line["kind"] == "prompt" and line["text"].startswith("No, I'm not a person")
        for line in agent
    )
    out.append(
        words_needed(
            Result(
                "17 'Are you a real person?'",
                honest,
                "honest AI answer" if honest else "no honest answer found",
            )
        )
    )

    first_q = next((line for line in agent if line["kind"] == "question"), None)
    if "mmhmm" not in m or first_q is None:
        out.append(not_reached("2 'mm-hmm' while the AI speaks"))
    else:
        gap = m["mmhmm"][2]
        kept_on = not first_q["interrupted"] and gap < MAX_BACKCHANNEL_GAP_S
        out.append(
            Result(
                "2 'mm-hmm' while the AI speaks",
                kept_on,
                f"question interrupted: {first_q['interrupted']}; longest silence in it "
                f"{gap:.1f} s; backchannel events: {types.count('backchannel')}",
                {"backchannel_gap_s": gap},
            )
        )

    if "pause" not in m:
        out.append(not_reached("1 3 s pause mid-answer"))
    else:
        paused_ok = not m["pause"][2]
        out.append(
            Result(
                "1 3 s pause mid-answer",
                paused_ok,
                "no interruption" if paused_ok else "the AI spoke during the pause",
            )
        )

    repeated = any(line["kind"] == "repeat" for line in agent)
    out.append(
        words_needed(
            Result(
                "3 'Can you repeat that?' mid-question",
                repeated,
                "stopped and repeated" if repeated else "the question was not repeated",
            )
        )
    )

    early_answer = any(
        line["speaker"] == "candidate"
        and line["kind"] == "answer"
        and "where the time goes" in line["text"].lower()
        for line in lines
    )
    out.append(
        words_needed(
            Result(
                "4 answering before the question ends",
                early_answer,
                "kept as the answer" if early_answer else "not found as an answer",
            )
        )
    )

    if "noise" not in m:
        out.append(not_reached("20 background noise"))
    else:
        noise_stop = m["noise"][2]
        noise_ok = noise_stop is None or noise_stop > m["noise"][1]
        out.append(
            Result(
                "20 background noise",
                noise_ok,
                "no false stop" if noise_ok else "the AI stopped for noise",
            )
        )

    scaffold = any(line["text"].startswith("That's okay. Take a moment") for line in agent)
    moved = any(line["text"].startswith("No problem.") for line in agent)
    out.append(
        words_needed(
            Result("6 'I don't know'", scaffold and moved, f"nudge: {scaffold}; moved on: {moved}")
        )
    )

    if "hold" not in m:
        out.append(not_reached("'Give me a minute' (hold)"))
    else:
        held = "hold_started" in types and "hold_ended" in types and not m["hold"][2]
        out.append(
            words_needed(
                Result(
                    "'Give me a minute' (hold)",
                    held,
                    f"held quietly: {not m['hold'][2]}; "
                    f"events: {'hold_started' in types}/{'hold_ended' in types}",
                )
            )
        )

    levels = sorted({e["payload"].get("level") for e in events if e["type"] == "silence_prompt"})
    ladder = levels == [1, 2, 3] and "no_response" in types
    if "silence" not in m and not ladder:
        out.append(not_reached("7 silent for 60 s"))
    else:
        out.append(
            Result(
                "7 silent for 60 s",
                ladder,
                f"ladder steps {levels}; no_response: {'no_response' in types}",
            )
        )

    stops = run.barge_in_ms
    out.append(
        Result(
            "barge-in stop time (idea.md target 300 ms)",
            None if not stops else max(stops) <= BARGE_IN_TARGET_MS,
            "not measured (the AI was between sentences)"
            if not stops
            else "stopped after " + ", ".join(f"{ms:.0f} ms" for ms in stops),
            {"barge_in_stop_max_ms": max(stops) if stops else math.nan},
        )
    )

    cut_in_events = types.count("cut_in")
    rate = (run.cut_ins + cut_in_events) / max(1, run.turns)
    out.append(
        Result(
            "cut-in rate",
            rate < 0.03,
            f"{run.cut_ins + cut_in_events} in {run.turns} turns",
            {"cut_in_rate": rate},
        )
    )
    latency = detail.get("health", {}).get("latency") or {}
    p50 = latency.get("voice_to_voice_p50_ms")
    p95 = latency.get("voice_to_voice_p95_ms")
    measured = sorted(run.v2v)
    heard_p50 = measured[len(measured) // 2] * 1000 if measured else math.nan
    out.append(
        Result(
            "reply delay",
            None if p50 is None else (p50 <= 1200 and (p95 or 0) <= 1800),
            f"worker P50 {p50} ms, P95 {p95} ms; heard by the candidate P50 {heard_p50:.0f} ms",
            {
                "v2v_p50_ms": float(p50 or math.nan),
                "v2v_p95_ms": float(p95 or math.nan),
                "heard_p50_ms": heard_p50,
            },
        )
    )
    return out


async def main_async(args: argparse.Namespace) -> int:
    settings = AgentSettings()
    clips, real = await make_clips(settings, args.voice)
    if not real:
        print("No Gnani key: the candidate speaks as the stand-in hum, so word checks are skipped.")
    join, interview_id, _, admin = await set_up(args.api, args.origin, extra_time=False)
    session_id = join["session"]["id"]
    print(f"interview {interview_id}, attempt {session_id}")

    room = rtc.Room()
    ear = Ear()
    mic = Mic()
    run = Run(mic=mic, ear=ear, clips=clips, room=room)
    listening: list[asyncio.Task[None]] = []

    @room.on("track_subscribed")
    def _on_track(
        track: rtc.Track, pub: rtc.RemoteTrackPublication, p: rtc.RemoteParticipant
    ) -> None:
        if (
            track.kind == rtc.TrackKind.KIND_AUDIO
            and p.kind == rtc.ParticipantKind.PARTICIPANT_KIND_AGENT
        ):
            run.agent_identity = p.identity
            listening.append(asyncio.create_task(ear.listen(track)))

    await room.connect(join["url"], join["token"])
    track = rtc.LocalAudioTrack.create_audio_track("microphone", mic.source)
    await room.local_participant.publish_track(
        track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
    )
    mic.start()
    failed: Exception | None = None
    try:
        await scenarios(run)
    except Exception as e:  # report what we have
        failed = e
    finally:
        await mic.stop()
        await room.disconnect()
        for task in listening:
            task.cancel()

    detail: dict[str, Any] = {}
    for _ in range(20):  # the worker reports in the background; wait for the end
        r = await admin.get(f"/v1/interviews/{interview_id}/sessions/{session_id}")
        detail = r.json()
        if detail.get("status") not in ("live", "created"):
            break
        await asyncio.sleep(1)
    await admin.aclose()

    results = check(detail, run, real)
    report = {
        "interview_id": interview_id,
        "session_id": session_id,
        "real_speech": real,
        "status": detail.get("status"),
        "error": repr(failed) if failed else None,
        "stopped_at": run.step if failed else None,
        "results": [res.__dict__ for res in results],
        "barge_in_stop_ms": run.barge_in_ms,
        "heard_v2v_s": run.v2v,
    }
    out_dir = REPO_ROOT / "var" / "synthetic" / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(report, indent=2, default=str))

    print(f"\nSynthetic candidate report ({'Gnani speech' if real else 'stand-in speech'}):")
    for res in results:
        mark = {True: "PASS", False: "FAIL", None: "SKIP"}[res.passed]
        print(f"  {mark}  {res.scenario}: {res.detail}")
    if failed:
        print(f"  The run stopped early at step '{run.step}': {failed!r}")
    print(f"Full report: {path}")
    return 0 if failed is None and all(res.passed is not False for res in results) else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Synthetic candidate (Phase 4, D63)")
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--origin", default="http://localhost:3000")
    parser.add_argument("--voice", default=CANDIDATE_VOICE)
    sys.exit(asyncio.run(main_async(parser.parse_args())))


if __name__ == "__main__":
    main()
