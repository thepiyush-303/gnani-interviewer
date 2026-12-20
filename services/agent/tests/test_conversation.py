"""Phase 4's building blocks (decisions.md Q21): spoken requests, backchannels, the
pronunciation list, the timers, the pre-made phrases, and how the worker uses them."""

from __future__ import annotations

import asyncio
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from livekit.agents import StopResponse, llm

from interviewer_agent.fake_speech import StandInTTS
from interviewer_agent.intents import Intent, classify, is_backchannel
from interviewer_agent.lexicon import speakable
from interviewer_agent.pacing import HOLD_CHECK_IN_S, LONG_ANSWER_PAUSE_S, Pacing
from interviewer_agent.phrases import PhraseCache, phrase_key
from interviewer_agent.script import HOLD, NUDGE, InterviewDirector, Stage
from interviewer_agent.worker import InterviewRun, is_filler
from interviewer_common.voice import CandidatePreferences, InterviewScript, ScriptQuestion

# ---------------------------------------------------------------- spoken requests


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        ("Sorry, can you repeat that?", Intent.REPEAT),
        ("Could you say that again please", Intent.REPEAT),
        ("I didn't catch that", Intent.REPEAT),
        ("phir se boliye", Intent.REPEAT),
        ("What do you mean by that?", Intent.CLARIFY),
        ("Can you rephrase the question?", Intent.CLARIFY),
        ("Give me a minute.", Intent.HOLD),
        ("Hold on, let me think.", Intent.HOLD),
        ("ek minute", Intent.HOLD),
        ("Okay, I'm ready.", Intent.READY),
        ("I don't know.", Intent.DONT_KNOW),
        ("Honestly, no idea.", Intent.DONT_KNOW),
        ("Are you a real person?", Intent.HUMAN),
        ("Am I talking to a robot?", Intent.HUMAN),
        ("Is this a bot?", Intent.HUMAN),
    ],
)
def test_short_requests_are_recognised(text: str, intent: Intent) -> None:
    assert classify(text) is intent


@pytest.mark.parametrize(
    "text",
    [
        "",
        "We used Postgres with read replicas.",
        "I had to repeat the migration twice because the first attempt corrupted an index",
        "In my last job I spent a minute or two each morning reviewing the alerts dashboard",
        "I'm not sure the cache was the bottleneck, so we profiled the queries first and found it",
    ],
)
def test_answers_are_not_requests(text: str) -> None:
    assert classify(text) is None


@pytest.mark.parametrize(
    "text", ["mm-hmm", "Mhm.", "M M.", "Okay.", "yeah, right", "haan achha", "", "I see"]
)
def test_backchannels(text: str) -> None:
    assert is_backchannel(text)


@pytest.mark.parametrize("text", ["Sorry, can you repeat?", "okay so first we", "No."])
def test_not_backchannels(text: str) -> None:
    assert not is_backchannel(text)


def test_fillers() -> None:
    assert is_filler("Umm.") and is_filler("hmm, uh") and is_filler("")
    assert not is_filler("okay") and not is_filler("umm we used Kafka")


# ---------------------------------------------------------------- pronunciation


def test_technical_terms_are_spoken_out() -> None:
    assert speakable("Have you used k8s and CI/CD?") == "Have you used Kubernetes and C I C D?"
    assert speakable("C++, C# or .NET (e.g. ASP.NET)") == (
        "C plus plus, C sharp or dot net (for example A S P dot net)"
    )
    assert speakable("Node.js vs. Go, etc.") == "Node J S versus Go, et cetera"
    assert speakable("Design & build it.") == "Design and build it."
    # Ordinary words are left alone.
    assert (
        speakable("It is a cnet.com thing, i.e. fine.") == "It is a cnet.com thing, that is fine."
    )


# ---------------------------------------------------------------- timers


def test_silence_ladder_from_the_end_of_the_question() -> None:
    p = Pacing(long_answer_s=120)
    assert p.silence_level(100, busy=False, on_hold=False, mic_silent=False) == 0  # not asked
    p.asked(0)
    assert p.silence_level(14, busy=False, on_hold=False, mic_silent=False) == 0
    assert p.silence_level(15, busy=False, on_hold=False, mic_silent=False) == 1
    assert p.silence_level(16, busy=False, on_hold=False, mic_silent=False) == 0  # once
    assert p.silence_level(31, busy=True, on_hold=False, mic_silent=False) == 0  # someone talks
    assert p.silence_level(31, busy=False, on_hold=False, mic_silent=False) == 2
    assert p.silence_level(61, busy=False, on_hold=False, mic_silent=True) == 0
    assert p.silence_level(61, busy=False, on_hold=False, mic_silent=False) == 3
    assert p.silence_level(200, busy=False, on_hold=False, mic_silent=False) == 0
    # Real words stop the ladder for this question.
    p.asked(300)
    p.candidate_words(305)
    assert p.silence_level(400, busy=False, on_hold=False, mic_silent=False) == 0


def test_extra_thinking_time_slows_the_ladder() -> None:
    p = Pacing(long_answer_s=120, extra_time=True)
    p.asked(0)
    assert p.silence_level(20, busy=False, on_hold=False, mic_silent=False) == 0
    assert p.silence_level(22.5, busy=False, on_hold=False, mic_silent=False) == 1


def test_hold_check_in() -> None:
    p = Pacing(long_answer_s=120)
    p.hold(0)
    assert not p.check_in_due(HOLD_CHECK_IN_S - 1, busy=False)
    assert not p.check_in_due(HOLD_CHECK_IN_S, busy=True)
    assert p.check_in_due(HOLD_CHECK_IN_S, busy=False)
    assert not p.check_in_due(HOLD_CHECK_IN_S + 1, busy=False)
    p.unhold()
    assert not p.check_in_due(10_000, busy=False)


def test_long_answer_waits_for_a_pause() -> None:
    p = Pacing(long_answer_s=100)
    p.asked(0)
    p.candidate_words(1)
    assert not p.long_answer_due(90, busy=False, paused_since=80)  # not long yet
    assert not p.long_answer_due(150, busy=False, paused_since=None)  # still talking
    assert not p.long_answer_due(150, busy=False, paused_since=150 - LONG_ANSWER_PAUSE_S / 2)
    assert p.long_answer_due(150, busy=False, paused_since=149)
    assert not p.long_answer_due(160, busy=False, paused_since=159)  # once per answer


# ---------------------------------------------------------------- pre-made phrases


async def test_phrases_are_made_once_then_read_back(tmp_path: Path) -> None:
    cache = PhraseCache(StandInTTS(), tmp_path, "fake-stand-in")
    assert cache.frames(NUDGE) is None
    assert await cache.warm([NUDGE, HOLD]) == 2
    frames = cache.frames(NUDGE)
    assert frames and all(f.samples_per_channel == f.sample_rate // 50 for f in frames)
    path = tmp_path / f"{phrase_key('fake-stand-in', NUDGE)}.wav"
    with wave.open(str(path), "rb") as wav:
        assert wav.getnframes() > 0 and wav.getsampwidth() == 2

    class Broken(StandInTTS):
        def synthesize(self, *args: Any, **kwargs: Any) -> Any:
            raise AssertionError("must read the saved file, not synthesise")

    again = PhraseCache(Broken(), tmp_path, "fake-stand-in")
    assert await again.warm([NUDGE]) == 1
    played = [f async for f in again.audio(NUDGE)]
    assert len(played) == len(frames)


async def test_a_phrase_that_fails_is_spoken_live(tmp_path: Path) -> None:
    class Down(StandInTTS):
        def synthesize(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("voice service down")

    cache = PhraseCache(Down(), tmp_path, "x")
    assert await cache.warm([NUDGE]) == 0 and cache.frames(NUDGE) is None


# ---------------------------------------------------------------- the worker's use of them


def make_script(questions: int = 3) -> InterviewScript:
    return InterviewScript(
        session_id="s1",
        company="Acme",
        role="Backend Engineer",
        candidate_first_name="Asha",
        duration_min=10,
        questions=[
            ScriptQuestion(id=f"q{i}", text=f"Question {i}?") for i in range(1, questions + 1)
        ],
        prefs=CandidatePreferences(),
    )


class FakeApi:
    def __init__(self) -> None:
        self.events: list[Any] = []
        self.lines: list[Any] = []
        self.turns: list[Any] = []

    def event(self, item: Any) -> None:
        self.events.append(item)

    def utterance(self, item: Any) -> None:
        self.lines.append(item)

    def turn(self, item: Any) -> None:
        self.turns.append(item)


class FakeHandle:
    def __init__(self, *, done: bool = False, interrupted: bool = False) -> None:
        self._done, self.interrupted = done, interrupted

    def done(self) -> bool:
        return self._done


class FakeSession:
    def __init__(self) -> None:
        self.agent_state = "listening"
        self.user_state = "listening"
        self.current_speech: object | None = None
        self.said: list[tuple[str, bool, bool]] = []
        self.options: list[dict[str, Any]] = []

    def say(self, text: str, *, audio: Any = None, allow_interruptions: bool = True) -> FakeHandle:
        self.said.append((text, allow_interruptions, audio is not None))
        return FakeHandle()

    def update_options(self, **kwargs: Any) -> None:
        self.options.append(kwargs)


class FakeParticipant:
    async def set_attributes(self, attributes: dict[str, str]) -> None:
        return None


def make_run(questions: int = 3) -> tuple[InterviewRun, FakeApi, FakeSession]:
    room = SimpleNamespace(remote_participants={}, local_participant=FakeParticipant())
    api, session = FakeApi(), FakeSession()
    run = InterviewRun(
        SimpleNamespace(room=room),  # type: ignore[arg-type]
        session,  # type: ignore[arg-type]
        InterviewDirector(make_script(questions)),
        api,  # type: ignore[arg-type]
        "fake",
    )
    return run, api, session


def candidate(text: str) -> llm.ChatMessage:
    return llm.ChatMessage(role="user", content=[text])


def agent_item(text: str, *, interrupted: bool = False) -> Any:
    item = llm.ChatMessage(role="assistant", content=[text], interrupted=interrupted)
    return SimpleNamespace(item=item)


def event_types(api: FakeApi) -> list[str]:
    return [e.type for e in api.events]


async def test_backchannels_over_the_ai_are_dropped_but_answers_kept() -> None:
    run, api, session = make_run()
    assert not run.keep_transcript("Umm.", final=True)  # fillers never count
    session.current_speech = object()  # the AI is mid-line
    assert not run.keep_transcript("mm-hmm", final=True)
    assert not run.keep_transcript("haan", final=False)
    assert run.keep_transcript("Sorry, can you repeat that?", final=True)
    session.current_speech = None
    assert run.keep_transcript("Okay.", final=True)  # "okay" to "Shall we begin?" is a reply
    assert event_types(api) == ["backchannel"]
    await asyncio.sleep(0)


async def test_candidate_lines_are_posted_even_when_the_reply_is_pre_made() -> None:
    run, api, session = make_run()
    run.director.on_candidate_turn("Yes.", 1)
    with pytest.raises(StopResponse):
        run.on_candidate_turn(candidate("Give me a minute."))
    assert [(u.speaker, u.kind, u.text) for u in api.lines] == [
        ("candidate", "request", "Give me a minute.")
    ]
    assert session.said and session.said[-1][0] == HOLD
    assert "hold_started" in event_types(api) and run.director.on_hold
    await asyncio.sleep(0)


async def test_a_cut_in_rolls_back_and_raises_patience() -> None:
    run, api, session = make_run()
    run.director.on_candidate_turn("Yes.", 1)
    run.on_candidate_turn(candidate("We first moved the reads"))
    reply = run.take_reply()
    assert reply is not None and reply.question_id == "q2"
    # The candidate talked over the transition after only "Thank you." was heard...
    run.on_item(agent_item("Thank you.", interrupted=True))  # type: ignore[arg-type]
    # ... and was still answering: their words join the first answer.
    run.on_candidate_turn(candidate("and then the writes, one table at a time"))
    assert "cut_in" in event_types(api)
    answers = [u for u in api.lines if u.speaker == "candidate"]
    assert answers[-1].question_id == "q1"
    again = run.take_reply()
    assert again is not None and again.question_id == "q2"  # asked again afterwards
    interrupted = [u for u in api.lines if u.speaker == "agent"]
    assert interrupted[-1].interrupted and interrupted[-1].kind == "question"
    # Early in the next answer the 3 s wait applies; later the raised patience shows.
    assert session.options[-1]["endpointing_opts"]["min_delay"] == pytest.approx(3.5)
    assert run.wanted_endpointing(speaking_now_s=30) == pytest.approx((1.4, 3.5))
    await asyncio.sleep(0)


async def test_a_request_over_a_transition_keeps_the_new_question() -> None:
    run, api, _ = make_run()
    run.director.on_candidate_turn("Yes.", 1)
    run.on_candidate_turn(candidate("We first moved the reads"))
    assert run.take_reply() is not None
    run.on_item(agent_item("Thank you.", interrupted=True))  # type: ignore[arg-type]
    run.on_candidate_turn(candidate("Sorry, can you repeat that?"))
    assert "cut_in" not in event_types(api)
    reply = run.take_reply()
    assert reply is not None and reply.kind == "repeat" and reply.question_id == "q2"
    await asyncio.sleep(0)


async def test_an_interruption_after_the_question_began_is_not_a_cut_in() -> None:
    run, api, _ = make_run()
    run.director.on_candidate_turn("Yes.", 1)
    run.on_candidate_turn(candidate("We first moved the reads"))
    reply = run.take_reply()
    assert reply is not None
    run.on_item(agent_item(reply.lead + " Quest", interrupted=True))  # type: ignore[arg-type]
    assert "interrupted" in event_types(api) and "cut_in" not in event_types(api)
    assert run.director.question_no == 2
    await asyncio.sleep(0)


async def test_talking_over_the_goodbye_gets_it_said_again() -> None:
    run, _, session = make_run(1)
    run.director.on_candidate_turn("Yes.", 1)
    run.on_candidate_turn(candidate("We used Postgres for everything in that team"))
    closing = run.take_reply()
    assert closing is not None and closing.final
    # Heard past the lead, so not a cut-in: the goodbye must still be said.
    run.on_item(agent_item(closing.text[: len(closing.lead) + 20], interrupted=True))  # type: ignore[arg-type]
    assert run.director.stage is Stage.CLOSING
    with pytest.raises(StopResponse):
        run.on_candidate_turn(candidate("oh sorry, thanks, bye"))
    text, interruptible, _ = session.said[-1]
    assert text.startswith("Thanks for your time today, Asha.") and not interruptible
    await asyncio.sleep(0)


async def test_lines_that_finish_restart_the_wait_but_nudges_do_not() -> None:
    run, _, _ = make_run()
    run.director.on_candidate_turn("Yes.", 1)
    run._agent_lines.append(run.director.repeat())  # type: ignore[arg-type]
    run.on_item(agent_item("Of course. Question 1?"))  # type: ignore[arg-type]
    first = run.pacing.waiting_since
    assert first is not None
    nudge = run.director.silence(1, 30)
    assert nudge is not None
    run._agent_lines.append(nudge)
    run.on_item(agent_item(NUDGE))  # type: ignore[arg-type]
    assert run.pacing.waiting_since == first
    await asyncio.sleep(0)


async def test_a_line_cut_off_before_any_of_it_played_is_a_cut_in() -> None:
    run, api, _ = make_run()
    # "Before we start, ..." ended a turn at the comma: the AI began the first question.
    run.on_candidate_turn(candidate("Before we start."))
    first = run.take_reply()
    assert first is not None and first.question_id == "q1"
    handle = FakeHandle()
    run.on_speech_created(SimpleNamespace(source="generate_reply", speech_handle=handle))  # type: ignore[arg-type]
    # The candidate went on at once; LiveKit cut the line off before any audio played,
    # so no transcript item ever arrives for it.
    handle._done, handle.interrupted = True, True
    run.on_candidate_turn(candidate("Are you a real person?"))
    assert "cut_in" in event_types(api)
    reply = run.take_reply()
    assert reply is not None and reply.text.endswith("Shall we begin?")
    assert run.director.stage is Stage.INTRO
    assert first not in run._agent_lines
    await asyncio.sleep(0)


async def test_early_in_an_answer_the_ai_waits_longer_but_requests_are_quick() -> None:
    run, _, session = make_run()
    assert run.wanted_endpointing() == (0.9, 3.0)  # the intro: a normal reply
    run.director.on_candidate_turn("Yes.", 1)
    assert run.wanted_endpointing() == (3.5, 3.5)  # a new answer: wait through pauses
    session.current_speech = object()  # but not while the AI is still mid-line
    assert run.wanted_endpointing() == (0.9, 3.0)
    session.current_speech = None
    run.on_user_state(SimpleNamespace(new_state="speaking"))  # type: ignore[arg-type]
    run._speaking_from = (run._speaking_from or 0) - 9  # nine seconds of speech
    run.on_user_state(SimpleNamespace(new_state="listening"))  # type: ignore[arg-type]
    assert run._answer_speech_s >= 9
    assert session.options[-1]["endpointing_opts"] == {"min_delay": 0.9, "max_delay": 3.0}
    # A new question: short again; a short request is still answered quickly.
    run._answer_speech_s = 0
    run._tune_endpointing()
    assert session.options[-1]["endpointing_opts"]["min_delay"] == 3.5
    assert run.keep_transcript("Sorry, can you repeat that?", final=True)
    assert session.options[-1]["endpointing_opts"] == {"min_delay": 0.9, "max_delay": 3.0}
    await asyncio.sleep(0)
