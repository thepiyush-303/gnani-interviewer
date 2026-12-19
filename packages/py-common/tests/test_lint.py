from __future__ import annotations

import pytest

from interviewer_common.library import load_library
from interviewer_common.plan import Severity, lint_text

PROTECTED = [
    ("How old are you?", "age"),
    ("What is your date of birth?", "age"),
    ("Are you married?", "marital_or_family_status"),
    ("Do you have any children?", "marital_or_family_status"),
    ("Are you pregnant or planning a family?", "marital_or_family_status"),
    ("What is your religion?", "religion"),
    ("Which caste do you belong to?", "caste_or_community"),
    ("Where are you from originally?", "national_or_ethnic_origin"),
    ("What is your mother tongue?", "national_or_ethnic_origin"),
    ("Are you a citizen of India?", "national_or_ethnic_origin"),
    ("Do you have any disabilities?", "health_or_disability"),
    ("How many sick days did you take last year?", "health_or_disability"),
    ("What is your gender?", "gender_or_orientation"),
    ("Which political party do you support?", "political_opinion"),
    ("Are you a member of a trade union?", "union_membership"),
]

ALLOWED = [
    "Are you legally authorised to work in the country where this job is based?",
    "Do you need visa sponsorship to work here?",
    "How would you visit all the children of a node in a tree?",
    "What is a race condition and how do you prevent it?",
    "Explain how union members share memory in C.",
    "What happens when a feature flag is disabled?",
    "How do you handle office politics on a project?",
    "What is your notice period at your current job?",
]


@pytest.mark.parametrize(("text", "category"), PROTECTED)
def test_protected_topics_are_errors(text: str, category: str) -> None:
    issues = [i for i in lint_text(text, "q") if i.code == "protected_topic"]
    assert issues, f"not flagged: {text}"
    assert all(i.severity is Severity.ERROR for i in issues)
    assert any(category in i.message for i in issues)


@pytest.mark.parametrize("text", ALLOWED)
def test_allowed_text_is_not_flagged_as_protected(text: str) -> None:
    assert not [i for i in lint_text(text, "q") if i.code == "protected_topic"]


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("What is your current CTC?", "salary_history"),
        ("Don't you think testing matters?", "leading_question"),
        ("You would agree that tests matter, correct?", "leading_question"),
        ("What did you build? And what did you learn?", "double_barrelled"),
        (" ".join(["word"] * 31) + "?", "too_long"),
        ("Explain what parse() returns.", "not_speakable"),
        ("Pick one:\n- Redis\n- Kafka", "not_speakable"),
    ],
)
def test_warnings(text: str, code: str) -> None:
    found = {i.code: i.severity for i in lint_text(text, "q")}
    assert found.get(code) is Severity.WARNING


def test_screening_rules_skip_speakability() -> None:
    long_text = " ".join(["word"] * 40)
    assert lint_text(long_text, "s", spoken=False) == []


def test_every_library_text_lints_clean() -> None:
    lib = load_library()
    for q in lib.questions.values():
        for path, text in [
            ("text", q.text),
            *[("variant", v) for v in q.variants],
            *[("probe", p.text) for p in q.probes],
        ]:
            issues = lint_text(text, f"{q.id}.{path}")
            assert issues == [], f"{q.id} {path}: {[i.message for i in issues]}"
    for s in lib.screening.values():
        assert lint_text(s.text, s.id) == [], s.id
