"""The assistant pieces that need no model call (decisions.md Q16)."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from interviewer_common.assistant import (
    ChangeOp,
    ChangeOutcome,
    ChangeSection,
    apply_changes,
    check_jd,
    diff_plans,
    library_draft,
)
from interviewer_common.assistant.ai_output import (
    AiChatReply,
    AiDraft,
    assemble_chat,
    assemble_draft,
    structured_output_schema,
    unsupported_keywords,
)
from interviewer_common.assistant.library_draft import rebalance
from interviewer_common.library import build_plan_from_template, load_library
from interviewer_common.plan import (
    InterviewPlan,
    canonical_plan,
    check_draft,
    plan_sha256,
    validate_report,
)
from interviewer_common.plan.models import FAMILY_LEVELS, AiOrigin, RoleFamily, RoleLevel
from interviewer_common.plan.validate import overhead_seconds

ORIGIN = AiOrigin(model="claude-opus-5-5", prompt_version="plan-draft@1", run_id="run-1")


def template_draft() -> dict[str, Any]:
    return canonical_plan(build_plan_from_template("backend_engineer_sde2"))


# ---------------------------------------------------------------- provenance


def test_empty_ai_field_is_left_out_of_the_fingerprint() -> None:
    plan = build_plan_from_template("backend_engineer_sde2")
    data = canonical_plan(plan)
    assert all("ai" not in c for c in data["competencies"])
    assert all("ai" not in q for q in data["questions"])
    # The same plan read back from data without the field has the same fingerprint.
    assert plan_sha256(InterviewPlan.model_validate(data)) == plan_sha256(plan)


def test_ai_origin_changes_the_fingerprint() -> None:
    plan = build_plan_from_template("backend_engineer_sde2")
    marked = plan.model_copy(deep=True)
    marked.questions[0].ai = ORIGIN
    assert plan_sha256(marked) != plan_sha256(plan)
    assert canonical_plan(marked)["questions"][0]["ai"]["model"] == "claude-opus-5-5"


def test_unreviewed_ai_items_raise_one_warning_each() -> None:
    plan = build_plan_from_template("backend_engineer_sde2")
    plan.questions[1].ai = ORIGIN
    plan.competencies[0].ai = ORIGIN
    warnings = [i for i in validate_report(plan).issues if i.code == "ai_item_unreviewed"]
    assert {w.path for w in warnings} == {"questions[1]", "competencies[0]"}
    assert all(w.severity == "warning" for w in warnings)

    plan.questions[1].ai = ORIGIN.model_copy(update={"reviewed": True})
    plan.competencies[0].ai = ORIGIN.model_copy(update={"reviewed": True})
    assert not [i for i in validate_report(plan).issues if i.code == "ai_item_unreviewed"]


# ---------------------------------------------------------------- job description word list


@pytest.mark.parametrize(
    ("text", "term"),
    [
        ("We want a young team player.", "young"),
        ("Ideal for digital-natives.", "digital_native"),
        ("Hiring a Salesman for Pune.", "gendered_job_title"),
        ("Native English speaker preferred", "native_speaker"),
        ("Neutral accent required", "accent"),
        ("Pleasing personality is a must", "appearance"),
        ("He will report to the manager", "gendered_pronoun"),
        ("Must be a great culture fit", "culture_fit"),
    ],
)
def test_word_list_finds_biased_wording(text: str, term: str) -> None:
    findings = check_jd(text)
    assert [f.term_id for f in findings] == [term]
    f = findings[0]
    assert text[f.start : f.end] == f.text
    assert f.why and f.suggestion


@pytest.mark.parametrize(
    "text",
    [
        "You will support our younger customers and their parents.",
        "Help the youngest startups in our portfolio scale.",
        "Attractive salary and benefits.",
        "Female candidates are encouraged to apply.",
        "",
    ],
)
def test_word_list_ignores_near_misses(text: str) -> None:
    assert check_jd(text) == []


def test_longest_phrase_wins_and_findings_are_in_order() -> None:
    text = "Young and dynamic team. No kids please. Rockstar engineers only."
    findings = check_jd(text)
    assert [f.text for f in findings] == ["Young and dynamic", "No kids", "Rockstar"]


# ---------------------------------------------------------------- library-only draft

JD = (
    "We are hiring a backend engineer. You will design scalable distributed services. "
    "You will be on-call and debug production incidents.\n"
    "• Strong code review and unit testing habits\n"
    "• Work closely with cross-functional stakeholders"
)


@pytest.mark.parametrize(
    ("family", "level"),
    [(f, lv) for f, levels in FAMILY_LEVELS.items() for lv in sorted(levels)],
)
@pytest.mark.parametrize("duration", [10, 15, 20, 25, 30, 45])
@pytest.mark.parametrize("jd", ["", JD])
def test_library_draft_has_no_errors_and_fits_the_time(
    family: RoleFamily, level: RoleLevel, duration: int, jd: str
) -> None:
    plan, notes = library_draft(
        family=family, level=level, duration_min=duration, title="Test role", job_description=jd
    )
    report = validate_report(plan)
    assert report.ok, [i for i in report.issues if i.severity == "error"]
    assert sum(c.weight for c in plan.competencies) == 100
    must = sum(q.time_alloc_s for q in plan.questions if q.must_cover)
    assert must + overhead_seconds(plan) <= duration * 60
    assert all(q.source == "library" and q.ai is None for q in plan.questions)
    assert notes[0].startswith("Started from")


def test_library_draft_uses_the_job_description() -> None:
    plan, notes = library_draft(
        family=RoleFamily.SOFTWARE_ENGINEERING,
        level=RoleLevel.SDE2,
        duration_min=30,
        title="Backend",
        job_description=JD,
    )
    ids = [c.id for c in plan.competencies]
    assert "code_quality" in ids
    assert any("Code quality" in n for n in notes)
    quoted = next(c for c in plan.competencies if c.id == "debugging")
    assert quoted.job_relatedness.startswith("The job description says:")
    assert "on-call" in quoted.job_relatedness


def test_library_draft_replaces_competencies_missing_at_the_level() -> None:
    plan, notes = library_draft(
        family=RoleFamily.SOFTWARE_ENGINEERING,
        level=RoleLevel.SDE1,
        duration_min=25,
        title="Junior backend",
    )
    assert "system_design" not in [c.id for c in plan.competencies]
    assert any("no rubric for this level" in n for n in notes)


@pytest.mark.parametrize(
    "weights", [[30, 25, 20, 25], [1, 1, 1], [50, 50, 50], [7], [0, 0], [99, 1, 1, 1, 1]]
)
def test_rebalance_sums_to_100(weights: list[int]) -> None:
    out = rebalance(weights)
    assert sum(out) == 100 and all(w >= 1 for w in out) and len(out) == len(weights)


# ---------------------------------------------------------------- changes


def test_diff_and_apply_round_trip() -> None:
    current = template_draft()
    proposed = copy.deepcopy(current)
    proposed["questions"][0]["time_alloc_s"] = 200
    removed = proposed["competencies"].pop(2)  # debugging
    proposed["questions"] = [
        q for q in proposed["questions"] if q["competency_ids"][0] != removed["id"]
    ]
    proposed["role"]["duration_min"] = 30
    new_screen = copy.deepcopy(current["screening"][0])
    new_screen["id"] = "notice_period_2"
    proposed["screening"].append(new_screen)

    changes = diff_plans(current, proposed)
    kinds = [(c.op, c.section) for c in changes]
    assert (ChangeOp.REPLACE, ChangeSection.ROLE) in kinds
    assert (ChangeOp.REMOVE, ChangeSection.COMPETENCIES) in kinds
    assert (ChangeOp.REPLACE, ChangeSection.QUESTIONS) in kinds
    assert (ChangeOp.ADD, ChangeSection.SCREENING) in kinds
    role = next(c for c in changes if c.section is ChangeSection.ROLE)
    assert role.before == {"duration_min": 25} and role.after == {"duration_min": 30}
    assert len({c.id for c in changes}) == len(changes)

    out, outcomes = apply_changes(current, changes, base=current)
    assert set(outcomes.values()) == {ChangeOutcome.APPLIED}
    assert canonical_plan(InterviewPlan.model_validate(out)) == canonical_plan(
        InterviewPlan.model_validate(proposed)
    )
    assert current == template_draft()  # the input is not changed


def test_no_changes_when_plans_match() -> None:
    assert diff_plans(template_draft(), template_draft()) == []


def test_removing_a_competency_unlinks_its_questions() -> None:
    current = template_draft()
    debugging = next(c for c in current["competencies"] if c["id"] == "debugging")
    question = next(q for q in current["questions"] if "debugging" in q["competency_ids"])
    proposed = copy.deepcopy(current)
    proposed["competencies"].remove(debugging)
    [change] = [c for c in diff_plans(current, proposed) if c.section is ChangeSection.COMPETENCIES]
    out, outcomes = apply_changes(current, [change], base=current)
    assert outcomes[change.id] is ChangeOutcome.APPLIED
    after = next(q for q in out["questions"] if q["id"] == question["id"])
    assert "debugging" not in after["competency_ids"]
    signal_ids = {s["id"] for s in debugging["signals"]}
    assert not signal_ids & set(after["expected_signals"])


def test_changes_to_items_edited_since_are_stale() -> None:
    current = template_draft()
    proposed = copy.deepcopy(current)
    proposed["questions"][0]["text"] = "Tell me about a database you know very well."
    proposed["role"]["duration_min"] = 30
    changes = diff_plans(current, proposed)

    edited = copy.deepcopy(current)
    edited["questions"][0]["text"] = "The recruiter changed this wording meanwhile."
    edited["role"]["duration_min"] = 20
    out, outcomes = apply_changes(edited, changes, base=current)
    assert set(outcomes.values()) == {ChangeOutcome.STALE}
    assert out == edited


def test_an_add_whose_id_now_exists_is_stale() -> None:
    current = template_draft()
    proposed = copy.deepcopy(current)
    extra = copy.deepcopy(current["screening"][0])
    extra["id"] = "new_item"
    proposed["screening"].append(extra)
    [add] = diff_plans(current, proposed)
    already = copy.deepcopy(proposed)
    _, outcomes = apply_changes(already, [add], base=current)
    assert outcomes[add.id] is ChangeOutcome.STALE


def test_changes_accepted_one_at_a_time_still_apply() -> None:
    """Accepting "remove competency" first must not make "remove its question" stale."""
    current = template_draft()
    proposed = copy.deepcopy(current)
    proposed["competencies"] = [c for c in proposed["competencies"] if c["id"] != "debugging"]
    proposed["questions"] = [q for q in proposed["questions"] if q["id"] != "db_hardest_bug"]
    changes = diff_plans(current, proposed)
    comp = next(c for c in changes if c.section is ChangeSection.COMPETENCIES)
    question = next(c for c in changes if c.section is ChangeSection.QUESTIONS)

    step1, outcomes1 = apply_changes(current, [comp], base=current)
    assert outcomes1[comp.id] is ChangeOutcome.APPLIED
    step2, outcomes2 = apply_changes(step1, [question], base=current, earlier=[comp])
    assert outcomes2[question.id] is ChangeOutcome.APPLIED
    assert "db_hardest_bug" not in [q["id"] for q in step2["questions"]]

    # A person's own edit in between does make it stale.
    edited = copy.deepcopy(step1)
    next(q for q in edited["questions"] if q["id"] == "db_hardest_bug")["time_alloc_s"] = 300
    _, outcomes3 = apply_changes(edited, [question], base=current, earlier=[comp])
    assert outcomes3[question.id] is ChangeOutcome.STALE


def test_apply_tolerates_odd_drafts() -> None:
    out, outcomes = apply_changes({"competencies": "oops"}, [], base=None)
    assert out == {"competencies": "oops"} and outcomes == {}
    assert diff_plans(None, {"competencies": []}) == []


# ---------------------------------------------------------------- AI replies


def _custom_competency(signal_prefix: str) -> dict[str, Any]:
    return {
        "id": "Stakeholder Management",
        "name": "Stakeholder management",
        "definition": "Keeps the people affected by the work informed and aligned on decisions.",
        "signals": [
            {
                "id": f"{signal_prefix}+1",
                "text": "Names who was affected and how they kept them informed.",
            },
            {
                "id": f"{signal_prefix}-1",
                "text": "Describes surprising stakeholders late in the work.",
            },
        ],
        "anchors": {
            "below_bar": "Cannot name who was affected by the work or how they were informed.",
            "partially_meets": "Names stakeholders but informed them only when asked to do so.",
            "meets": "Names stakeholders, shares updates at key points and records decisions made.",
            "exceeds": "Plans updates up front, adapts them per audience, settles conflicts early.",
        },
        "insufficient_evidence": "The answer does not describe any people affected by the work.",
    }


def sample_draft(signal_prefix: str = "TD") -> AiDraft:
    """A reply mixing library picks and custom items; its custom signals clash with TD."""
    return AiDraft.model_validate(
        {
            "jd_analysis": {
                "summary": "Backend role owning services.",
                "responsibilities": ["Build services"],
                "must_have_skills": ["Python"],
                "nice_to_have_skills": [],
                "level_signals": ["Owns services end to end"],
                "bias_findings": [
                    {"text": "rockstar", "why": "Coded wording.", "suggestion": "skilled"}
                ],
            },
            "competencies": [
                {
                    "existing_id": None,
                    "library_id": "technical_depth",
                    "custom": None,
                    "weight": 40,
                    "must_pass": True,
                    "job_relatedness": "The job description says: build services on Postgres.",
                },
                {
                    "existing_id": None,
                    "library_id": "ownership",
                    "custom": None,
                    "weight": 30,
                    "must_pass": False,
                    "job_relatedness": "The job description says: own services end to end.",
                },
                {
                    "existing_id": None,
                    "library_id": None,
                    "custom": _custom_competency(signal_prefix),
                    "weight": 40,
                    "must_pass": False,
                    "job_relatedness": "short",
                },
                {
                    "existing_id": None,
                    "library_id": "no_such_thing",
                    "custom": None,
                    "weight": 10,
                    "must_pass": False,
                    "job_relatedness": "Not in the library.",
                },
            ],
            "questions": [
                {
                    "existing_id": None,
                    "library_id": "td_tool_internals",
                    "custom": None,
                    "competency_ids": ["technical_depth"],
                    "must_cover": True,
                    "time_alloc_s": 270,
                },
                {
                    "existing_id": None,
                    "library_id": "ow_something_went_wrong",
                    "custom": None,
                    "competency_ids": ["ownership"],
                    "must_cover": True,
                    "time_alloc_s": 5000,
                },
                {
                    "existing_id": None,
                    "library_id": None,
                    "custom": {
                        "id": "sm_launch_update",
                        "type": "behavioural",
                        "text": "Tell me about a launch where several teams depended on your work.",
                        "variants": ["Describe a time other teams relied on a change you made."],
                        "probes": [{"type": "specificity", "text": "Who exactly did you update?"}],
                        "expected_signals": [f"{signal_prefix}+1", f"{signal_prefix}-1"],
                        "difficulty": 9,
                        "adapted_from": None,
                    },
                    "competency_ids": ["Stakeholder Management"],
                    "must_cover": True,
                    "time_alloc_s": 240,
                },
                {
                    "existing_id": None,
                    "library_id": "co_disagreement",
                    "custom": None,
                    "competency_ids": ["collaboration"],
                    "must_cover": True,
                    "time_alloc_s": 240,
                },
            ],
            "screening_ids": ["notice_period", "made_up"],
            "notes": ["A note from the model."],
        }
    )


def test_assemble_draft_builds_valid_items_with_provenance() -> None:
    lib = load_library()
    current = template_draft()
    proposed, changes, notes = assemble_draft(
        sample_draft(), current=current, library=lib, origin=ORIGIN
    )
    plan = InterviewPlan.model_validate(proposed)
    assert [c.id for c in plan.competencies] == [
        "technical_depth",
        "ownership",
        "stakeholder_management",
    ]
    assert sum(c.weight for c in plan.competencies) == 100
    custom = plan.competencies[2]
    assert custom.ai == ORIGIN and custom.library_ref is None
    # "TD" belongs to technical_depth, so the custom signals were renumbered.
    assert all(not s.id.startswith("TD") for s in custom.signals)
    q = next(q for q in plan.questions if q.id == "sm_launch_update")
    assert q.source == "ai_generated" and q.ai == ORIGIN
    assert set(q.expected_signals) == {s.id for s in custom.signals}
    assert q.difficulty == 3
    library_q = next(q for q in plan.questions if q.id == "td_tool_internals")
    assert library_q.ai is None and library_q.text == lib.questions["td_tool_internals"].text
    assert next(q for q in plan.questions if q.id == "ow_something_went_wrong").time_alloc_s == 900
    assert "co_disagreement" not in [
        q.id for q in plan.questions
    ]  # not linked to a plan competency
    assert [s.id for s in plan.screening] == ["notice_period"]
    assert any("no_such_thing" in n for n in notes)
    assert any("made_up" in n for n in notes)
    assert "A note from the model." in notes
    # Role, settings and résumé slots are left as they were.
    assert not [c for c in changes if c.section in (ChangeSection.ROLE, ChangeSection.SETTINGS)]
    assert check_draft(proposed).issues is not None

    out, outcomes = apply_changes(current, changes, base=current)
    assert set(outcomes.values()) == {ChangeOutcome.APPLIED}
    assert canonical_plan(InterviewPlan.model_validate(out)) == canonical_plan(plan)


def test_custom_signals_without_clash_are_kept() -> None:
    proposed, _, _ = assemble_draft(
        sample_draft("SM"), current=template_draft(), library=load_library(), origin=ORIGIN
    )
    custom = proposed["competencies"][2]
    assert [s["id"] for s in custom["signals"]] == ["SM+1", "SM-1"]


def _chat(changes: list[dict[str, Any]]) -> AiChatReply:
    base = {
        "target_id": None,
        "competency": None,
        "question": None,
        "screening_id": None,
        "role": None,
        "settings": None,
        "reason": "Asked for it.",
    }
    return AiChatReply.model_validate(
        {"reply": "Done.", "changes": [{**base, **c} for c in changes]}
    )


def test_chat_level_change_brings_that_levels_anchors() -> None:
    lib = load_library()
    current = template_draft()  # sde2: mid band
    reply = _chat(
        [
            {
                "op": "replace",
                "section": "role",
                "role": {"title": None, "level": "sde3", "duration_min": 30},
            }
        ]
    )
    changes, notes = assemble_chat(reply, current=current, library=lib, origin=ORIGIN)
    role = changes[0]
    assert role.section is ChangeSection.ROLE
    assert role.after == {"duration_min": 30, "level": "sde3"}
    anchor_changes = [c for c in changes if c.section is ChangeSection.COMPETENCIES]
    assert anchor_changes and all(c.op is ChangeOp.REPLACE for c in anchor_changes)
    td = next(c for c in anchor_changes if c.target_id == "technical_depth")
    assert td.after is not None
    assert td.after["anchors"] == lib.competencies["technical_depth"].anchors["senior"].model_dump()
    out, outcomes = apply_changes(current, changes, base=current)
    assert set(outcomes.values()) == {ChangeOutcome.APPLIED}
    assert out["role"]["level"] == "sde3"
    assert not notes


def test_chat_rejects_levels_from_another_family() -> None:
    reply = _chat(
        [
            {
                "op": "replace",
                "section": "role",
                "role": {"title": None, "level": "support_l1", "duration_min": None},
            }
        ]
    )
    changes, notes = assemble_chat(
        reply, current=template_draft(), library=load_library(), origin=ORIGIN
    )
    assert changes == [] and "doesn't belong" in notes[0]


def test_chat_adds_and_removes_items() -> None:
    lib = load_library()
    current = template_draft()
    reply = _chat(
        [
            {"op": "remove", "section": "questions", "target_id": "db_hardest_bug"},
            {
                "op": "add",
                "section": "competencies",
                "competency": {
                    "existing_id": None,
                    "library_id": None,
                    "custom": _custom_competency("SM"),
                    "weight": 10,
                    "must_pass": False,
                    "job_relatedness": "The job description asks for working with many teams.",
                },
            },
            {
                "op": "add",
                "section": "questions",
                "question": {
                    "existing_id": None,
                    "library_id": "co_dependency",
                    "custom": None,
                    "competency_ids": ["Stakeholder Management"],
                    "must_cover": True,
                    "time_alloc_s": 240,
                },
            },
            {
                "op": "replace",
                "section": "questions",
                "target_id": "td_tool_internals",
                "question": {
                    "existing_id": "td_tool_internals",
                    "library_id": None,
                    "custom": None,
                    "competency_ids": ["technical_depth"],
                    "must_cover": False,
                    "time_alloc_s": 180,
                },
            },
            {"op": "remove", "section": "competencies", "target_id": "not_there"},
            {
                "op": "replace",
                "section": "settings",
                "settings": {
                    "max_probes": 9,
                    "warmup": None,
                    "practice_question": None,
                    "candidate_qa": False,
                },
            },
        ]
    )
    changes, notes = assemble_chat(reply, current=current, library=lib, origin=ORIGIN)
    summary = [(c.op.value, c.section.value, c.target_id) for c in changes]
    assert ("add", "competencies", "stakeholder_management") in summary
    assert ("add", "questions", "co_dependency") in summary
    assert ("remove", "questions", "db_hardest_bug") in summary
    assert ("replace", "questions", "td_tool_internals") in summary
    settings = next(c for c in changes if c.section is ChangeSection.SETTINGS)
    assert settings.after == {"max_probes": 3, "candidate_qa": False}
    assert any("not_there" in n for n in notes)

    out, outcomes = apply_changes(current, changes, base=current)
    assert set(outcomes.values()) == {ChangeOutcome.APPLIED}
    added_q = next(q for q in out["questions"] if q["id"] == "co_dependency")
    assert added_q["competency_ids"] == ["stakeholder_management"]
    kept = next(q for q in out["questions"] if q["id"] == "td_tool_internals")
    assert kept["must_cover"] is False and kept["text"] == current["questions"][0]["text"]
    InterviewPlan.model_validate(out)


def test_structured_output_schemas_use_only_supported_features() -> None:
    for model in (AiDraft, AiChatReply):
        schema = structured_output_schema(model)
        assert unsupported_keywords(schema) == set()
        assert schema["type"] == "object"


def test_unsupported_keywords_are_detected() -> None:
    bad = {"type": "object", "properties": {"a": {"type": "string", "maxLength": 3}}}
    assert unsupported_keywords(bad) == {"maxLength", "additionalProperties"}
