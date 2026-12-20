"""The fixed interview script (decisions.md D51) and its time limits (Q19)."""

from __future__ import annotations

import pytest

from interviewer_agent.script import ACKNOWLEDGEMENTS, InterviewDirector, Stage
from interviewer_common.voice import CandidatePreferences, InterviewScript, ScriptQuestion


def make_script(
    questions: int = 3, *, name: str = "Asha", recording: bool = False, duration_min: int = 10
) -> InterviewScript:
    return InterviewScript(
        session_id="s1",
        company="Acme",
        role="Backend Engineer",
        candidate_first_name=name,
        duration_min=duration_min,
        questions=[
            ScriptQuestion(id=f"q{i}", text=f"Question {i}?") for i in range(1, questions + 1)
        ],
        prefs=CandidatePreferences(),
        recording=recording,
    )


def test_a_whole_interview_in_order() -> None:
    d = InterviewDirector(make_script(3))
    opening = d.opening()
    assert opening.kind == "intro" and not opening.final
    # The AI disclosure (CAN-08) and the readiness question.
    assert opening.text.startswith("Hello Asha. I'm an AI interviewer")
    assert "Backend Engineer role at Acme" in opening.text
    assert "a person at Acme makes the hiring decision" in opening.text
    assert "about 10 minutes, with 3 questions" in opening.text
    assert opening.text.endswith("Are you ready to begin?")
    assert d.stage is Stage.INTRO and d.question_no == 0

    turn, line = d.on_candidate_turn(5)
    assert turn.kind == "reply" and turn.question_id is None
    assert line is not None and line.kind == "question" and line.question_id == "q1"
    assert line.text == "Thank you. Here is the first question. Question 1?"
    assert d.question_no == 1 and d.total == 3

    turn, line = d.on_candidate_turn(60)
    assert turn.kind == "answer" and turn.question_id == "q1"
    assert line is not None and line.question_id == "q2"
    assert line.text == f"{ACKNOWLEDGEMENTS[0]} Next question. Question 2?"

    turn, line = d.on_candidate_turn(120)
    assert turn.question_id == "q2"
    assert (
        line is not None
        and line.text == f"{ACKNOWLEDGEMENTS[1]} Here is the last question. Question 3?"
    )

    turn, line = d.on_candidate_turn(180)
    assert turn.question_id == "q3"
    assert line is not None and line.kind == "closing" and line.final
    assert line.text.startswith(
        "Thank you, that was the last question. Thank you for your time, Asha."
    )
    assert "You can close this window now." in line.text
    assert d.stage is Stage.CLOSING and d.end_reason == "finished"

    # Words after the closing are still recorded, but nothing more is said.
    turn, line = d.on_candidate_turn(190)
    assert line is None and turn.kind == "answer"


def test_acknowledgements_rotate_and_stay_neutral() -> None:
    d = InterviewDirector(make_script(6))
    d.on_candidate_turn(0)
    said = []
    for t in range(1, 5):
        _, line = d.on_candidate_turn(t)
        assert line is not None
        said.append(line.text.split(" Next question.")[0])
    assert said == [*ACKNOWLEDGEMENTS, ACKNOWLEDGEMENTS[0]]
    for ack in ACKNOWLEDGEMENTS:
        assert not any(word in ack.lower() for word in ("great", "excellent", "good", "wrong"))


def test_disclosure_mentions_recording_only_when_it_happens() -> None:
    assert "transcribed" in InterviewDirector(make_script()).opening().text
    assert "recorded" not in InterviewDirector(make_script()).opening().text
    assert (
        "recorded and transcribed" in InterviewDirector(make_script(recording=True)).opening().text
    )


def test_no_name_and_one_question() -> None:
    d = InterviewDirector(make_script(1, name=""))
    opening = d.opening().text
    assert opening.startswith("Hello. I'm") and "with 1 question." in opening
    _, line = d.on_candidate_turn(1)
    assert line is not None and line.text == "Thank you. Here is the first question. Question 1?"
    _, line = d.on_candidate_turn(2)
    assert line is not None and line.final and "Thank you for your time." in line.text


def test_soft_cap_closes_after_the_current_answer() -> None:
    d = InterviewDirector(make_script(5, duration_min=10))
    d.on_candidate_turn(10)
    _, line = d.on_candidate_turn(d.soft_cap_s - 1)
    assert line is not None and line.question_id == "q2"
    _, line = d.on_candidate_turn(d.soft_cap_s + 1)
    assert line is not None and line.final and "We've reached the time" in line.text
    assert d.end_reason == "time_cap"


def test_hard_cap_and_ending_early() -> None:
    d = InterviewDirector(make_script(duration_min=10))
    assert d.hard_cap_s == pytest.approx(660)
    d.on_candidate_turn(1)
    line = d.out_of_time()
    assert line is not None and line.final and line.text.startswith("We're out of time")
    assert d.end_reason == "hard_time_cap"
    assert d.out_of_time() is None and d.ended_by_candidate() is None

    d = InterviewDirector(make_script())
    line = d.ended_by_candidate()
    assert line is not None and line.final and d.end_reason == "ended_by_candidate"
    d.mark_ended()
    assert d.stage is Stage.ENDED and d.repeat() is None


def test_repeat() -> None:
    d = InterviewDirector(make_script())
    intro = d.repeat()
    assert intro is not None and intro.text == "Of course. Are you ready to begin?"
    d.on_candidate_turn(1)
    again = d.repeat()
    assert again is not None and again.kind == "repeat" and again.question_id == "q1"
    assert again.text == "Of course. Question 1?"
    # Repeating doesn't move on: the next answer still belongs to question 1.
    turn, _ = d.on_candidate_turn(30)
    assert turn.question_id == "q1"


def test_needs_questions() -> None:
    with pytest.raises(ValueError):
        InterviewDirector(make_script(0))
