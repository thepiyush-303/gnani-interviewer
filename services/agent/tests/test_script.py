"""The interview script (decisions.md D51), its time limits (Q19) and Phase 4's behaviour (Q21)."""

from __future__ import annotations

import pytest

from interviewer_agent.intents import Intent
from interviewer_agent.script import (
    ACKNOWLEDGEMENTS,
    HOLD,
    HOLD_AGAIN,
    MIC_SILENT,
    NUDGE,
    OFFER_REPEAT,
    SCAFFOLD,
    STATIC_LINES,
    TRANSITIONS,
    InterviewDirector,
    Stage,
)
from interviewer_common.voice import CandidatePreferences, InterviewScript, ScriptQuestion

ANSWER = "I led the migration of our payments service to a new database last year."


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


def started(questions: int = 3, *, duration_min: int = 10) -> InterviewDirector:
    d = InterviewDirector(make_script(questions, duration_min=duration_min))
    d.on_candidate_turn("Yes, I'm ready.", 5)
    return d


def test_a_whole_interview_in_order() -> None:
    d = InterviewDirector(make_script(3))
    opening = d.opening()
    assert opening.kind == "intro" and not opening.final and not opening.interruptible
    # The AI disclosure (CAN-08) and the readiness question.
    assert opening.text.startswith("Hi Asha, thanks for joining. I'm an AI interviewer")
    assert "the Backend Engineer role at Acme" in opening.text
    assert "a person at Acme makes the hiring decision" in opening.text
    assert "about 10 minutes for 3 questions" in opening.text
    assert "repeat a question, or you need a moment, just say so" in opening.text
    assert opening.text.endswith("Shall we begin?")
    assert d.stage is Stage.INTRO and d.question_no == 0

    turn, line = d.on_candidate_turn("Yes, let's start.", 5)
    assert turn.kind == "reply" and turn.question_id is None
    assert line is not None and line.kind == "question" and line.question_id == "q1"
    assert line.text.endswith("Here's the first question. Question 1?")
    assert line.interruptible and line.transition
    assert d.question_no == 1 and d.total == 3

    turn, line = d.on_candidate_turn(ANSWER, 60)
    assert turn.kind == "answer" and turn.question_id == "q1"
    assert line is not None and line.question_id == "q2"
    assert line.text == f"{ACKNOWLEDGEMENTS[0]} {TRANSITIONS[0]} Question 2?"
    assert line.lead == f"{ACKNOWLEDGEMENTS[0]} {TRANSITIONS[0]}"

    turn, line = d.on_candidate_turn(ANSWER, 120)
    assert turn.question_id == "q2"
    assert line is not None and line.text.endswith("Here's the last question. Question 3?")

    turn, line = d.on_candidate_turn(ANSWER, 180)
    assert turn.question_id == "q3"
    assert line is not None and line.kind == "closing" and line.final
    assert line.text.startswith("Thank you. That was my last question. Thanks for your time")
    assert "You can close this window whenever you're ready." in line.text
    # The goodbye after an answer can be talked over (the candidate may not be done).
    assert line.interruptible
    assert d.stage is Stage.CLOSING and d.end_reason == "finished"

    # Words after the closing are still recorded, but nothing more is said.
    turn, line = d.on_candidate_turn(ANSWER, 190)
    assert line is None and turn.kind == "answer"


def test_wording_varies_and_stays_neutral() -> None:
    d = started(8)
    leads = []
    for t in range(1, 7):
        _, line = d.on_candidate_turn(ANSWER, t)
        assert line is not None
        leads.append(line.lead)
    assert len(set(leads)) == len(leads)  # no two transitions the same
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
    assert opening.startswith("Hi, thanks for joining.") and "for 1 question." in opening
    _, line = d.on_candidate_turn("Yes.", 1)
    assert line is not None and line.text.endswith("Here's the first question. Question 1?")
    _, line = d.on_candidate_turn(ANSWER, 2)
    assert line is not None and line.final and "Thanks for your time today." in line.text


def test_soft_cap_closes_after_the_current_answer() -> None:
    d = started(5, duration_min=10)
    _, line = d.on_candidate_turn(ANSWER, d.soft_cap_s - 1)
    assert line is not None and line.question_id == "q2"
    _, line = d.on_candidate_turn(ANSWER, d.soft_cap_s + 1)
    assert line is not None and line.final and "end of our time" in line.text
    assert d.end_reason == "time_cap"


def test_hard_cap_and_ending_early_are_not_interruptible() -> None:
    d = started(duration_min=10)
    assert d.hard_cap_s == pytest.approx(660)
    line = d.out_of_time()
    assert line is not None and line.final and not line.interruptible
    assert line.text.startswith("I'm sorry to stop you there, but we're out of time.")
    assert d.end_reason == "hard_time_cap"
    assert d.out_of_time() is None and d.ended_by_candidate() is None

    d = InterviewDirector(make_script())
    line = d.ended_by_candidate()
    assert line is not None and line.final and not line.interruptible
    assert d.end_reason == "ended_by_candidate"
    d.mark_ended()
    assert d.stage is Stage.ENDED and d.repeat() is None


def test_repeat_by_button_and_by_voice() -> None:
    d = InterviewDirector(make_script())
    intro = d.repeat()
    assert intro is not None and intro.text.endswith("Shall we begin?")
    d.on_candidate_turn("Okay.", 1)
    again = d.repeat()
    assert again is not None and again.kind == "repeat" and again.question_id == "q1"
    assert again.text == "Of course. Question 1?"

    turn, line = d.on_candidate_turn("Sorry, can you repeat that?", 20)
    assert turn.kind == "request" and turn.intent is Intent.REPEAT and turn.question_id == "q1"
    assert line is not None and line.text == "Of course. Question 1?"
    turn, line = d.on_candidate_turn("What do you mean?", 25)
    assert turn.intent is Intent.CLARIFY
    assert line is not None and line.text == "Sure, let me say it again. Question 1?"
    # Asking doesn't move on: the next answer still belongs to question 1.
    turn, _ = d.on_candidate_turn(ANSWER, 30)
    assert turn.kind == "answer" and turn.question_id == "q1"


def test_a_long_answer_mentioning_repeat_is_still_an_answer() -> None:
    d = started()
    turn, line = d.on_candidate_turn(
        "I had to repeat the deployment three times because the pipeline kept failing", 30
    )
    assert turn.kind == "answer" and line is not None and line.question_id == "q2"


def test_hold_and_resume_by_voice() -> None:
    d = started()
    turn, line = d.on_candidate_turn("Can you give me a minute?", 20)
    assert turn.kind == "request" and turn.intent is Intent.HOLD
    assert line is not None and line.text == HOLD and line.cacheable and d.on_hold
    _, line = d.on_candidate_turn("one moment", 25)
    assert line is not None and line.text == HOLD_AGAIN
    # No nudges while on hold.
    assert d.silence(1, 40) is None
    assert d.hold_check_in() is not None
    turn, line = d.on_candidate_turn("Okay, I'm ready.", 60)
    assert turn.intent is Intent.READY and not d.on_hold
    assert line is not None and line.text == "Okay. Here's the question again. Question 1?"
    turn, _ = d.on_candidate_turn(ANSWER, 90)
    assert turn.question_id == "q1"


def test_speaking_on_hold_simply_carries_on() -> None:
    d = started()
    d.hold()
    turn, line = d.on_candidate_turn(ANSWER, 30)
    assert not d.on_hold and turn.kind == "answer" and line is not None
    assert line.question_id == "q2"


def test_are_you_a_real_person_is_answered_honestly() -> None:
    d = InterviewDirector(make_script())
    turn, line = d.on_candidate_turn("Wait, are you a real person?", 3)
    assert turn.kind == "request" and turn.intent is Intent.HUMAN
    assert line is not None and line.kind == "prompt"
    assert line.text.startswith("No, I'm not a person. I'm an AI interviewer.")
    assert line.text.endswith("Shall we begin?") and d.stage is Stage.INTRO
    d.on_candidate_turn("Yes.", 5)
    _, line = d.on_candidate_turn("Am I talking to a bot?", 10)
    assert line is not None and line.text.endswith("please go ahead with your answer.")
    assert d.question_no == 1


def test_i_dont_know_gets_one_nudge_then_moves_on() -> None:
    d = started()
    turn, line = d.on_candidate_turn("I don't know.", 20)
    assert turn.kind == "answer" and turn.intent is Intent.DONT_KNOW
    assert line is not None and line.text == SCAFFOLD and line.question_id == "q1"
    _, line = d.on_candidate_turn("No idea, sorry.", 40)
    assert line is not None and line.question_id == "q2"
    assert line.text.startswith("No problem.")


def test_silence_ladder() -> None:
    d = InterviewDirector(make_script())
    # Before the first question: nudges only, never moving on.
    assert d.silence(1, 15) is not None and d.silence(2, 30) is not None
    assert d.silence(3, 60) is None
    d.on_candidate_turn("Yes.", 61)
    one, two = d.silence(1, 80), d.silence(2, 95)
    assert one is not None and one.text == NUDGE and one.kind == "prompt" and one.cacheable
    assert two is not None and two.text == OFFER_REPEAT
    three = d.silence(3, 125)
    assert three is not None and three.kind == "question" and three.question_id == "q2"
    assert three.text.startswith("That's okay, let's leave that one.")


def test_long_answers_are_cut_short_politely() -> None:
    d = started(4, duration_min=8)
    assert d.long_answer_s == pytest.approx(240)
    turn, line = d.on_candidate_turn("...and then we also", 300, cut_short=True)
    assert turn.kind == "answer" and turn.intent is None
    assert line is not None and line.question_id == "q2"
    assert line.text.startswith("Thank you, that's helpful. In the interest of time")


def test_a_cut_in_undoes_the_transition() -> None:
    d = started()
    _, line = d.on_candidate_turn("So first we", 20)
    assert line is not None and line.question_id == "q2" and line.transition
    assert d.cut_in()
    # Their next words are the rest of answer 1; then question 2 is asked again.
    turn, line = d.on_candidate_turn("...and then we shipped it.", 40)
    assert turn.question_id == "q1" and line is not None and line.question_id == "q2"
    # Nothing to undo twice.
    assert d.cut_in() and not d.cut_in()


def test_a_cut_in_on_the_closing_reopens_the_last_question() -> None:
    d = started(1)
    _, line = d.on_candidate_turn("We used", 20)
    assert line is not None and line.final and d.stage is Stage.CLOSING
    assert d.cut_in()
    assert d.stage is Stage.QUESTIONS and d.end_reason is None and d.question_no == 1
    _, line = d.on_candidate_turn("...Postgres in the end.", 30)
    assert line is not None and line.final and d.end_reason == "finished"
    assert d.goodbye().final and not d.goodbye().interruptible


def test_static_lines_are_pre_made_and_others_are_not() -> None:
    d = started()
    mic = d.mic_silent()
    assert mic is not None and mic.text == MIC_SILENT and mic.cacheable
    assert len(set(STATIC_LINES)) == len(STATIC_LINES)
    assert not d.opening().cacheable


def test_needs_questions() -> None:
    with pytest.raises(ValueError):
        InterviewDirector(make_script(0))
