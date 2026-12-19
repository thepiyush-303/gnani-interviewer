from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from interviewer_common.consent import ConsentItemKey, ConsentStage, get_profile
from interviewer_common.library import build_plan_from_template
from interviewer_common.plan import InterviewPlan
from interviewer_common.plan.models import BASE_DO_NOT_CONSIDER, ScreeningQuestion
from interviewer_common.settings import OrgSettings


def plan_dict() -> dict[str, Any]:
    return build_plan_from_template("support_associate_l1").model_dump(mode="json")


def test_json_round_trip() -> None:
    plan = build_plan_from_template("support_associate_l1")
    assert InterviewPlan.model_validate_json(plan.model_dump_json()) == plan


def test_unknown_fields_are_rejected() -> None:
    d = plan_dict()
    d["surprise"] = True
    with pytest.raises(ValidationError):
        InterviewPlan.model_validate(d)


@pytest.mark.parametrize("bad_id", ["Has Space", "UPPER", "1starts_with_digit", "x"])
def test_id_format(bad_id: str) -> None:
    d = plan_dict()
    d["questions"][0]["id"] = bad_id
    with pytest.raises(ValidationError):
        InterviewPlan.model_validate(d)


def test_base_do_not_consider_is_always_present() -> None:
    d = plan_dict()
    d["competencies"][0]["do_not_consider"] = ["vocabulary"]
    plan = InterviewPlan.model_validate(d)
    assert set(BASE_DO_NOT_CONSIDER) <= set(plan.competencies[0].do_not_consider)
    assert "vocabulary" in plan.competencies[0].do_not_consider


def test_enum_screening_needs_options() -> None:
    with pytest.raises(ValidationError):
        ScreeningQuestion(id="x_q", text="Which shift?", answer_type="enum", options=["Day"])


def test_flag_if_must_be_an_option() -> None:
    with pytest.raises(ValidationError):
        ScreeningQuestion(
            id="x_q",
            text="Which shift?",
            answer_type="enum",
            options=["Day", "Night"],
            flag_if=["Weekend"],
        )


def test_boolean_flag_values() -> None:
    with pytest.raises(ValidationError):
        ScreeningQuestion(
            id="x_q", text="Can you relocate?", answer_type="boolean", flag_if=["maybe"]
        )


def test_consent_profile_india_default() -> None:
    profile = get_profile("india_default@1")
    assert profile.required_keys() == {
        ConsentItemKey.AI_INTERACTION,
        ConsentItemKey.RECORDING_TRANSCRIPTION,
        ConsentItemKey.AI_ASSISTED_EVALUATION,
        ConsentItemKey.AGE_18_PLUS,
    }
    optional = {i.key for i in profile.items if not i.required}
    assert optional == {
        ConsentItemKey.RESUME_TAILORING,
        ConsentItemKey.MESSAGING_REMINDERS,
        ConsentItemKey.SERVICE_IMPROVEMENT,
        ConsentItemKey.DEMOGRAPHIC_SELF_ID,
    }
    assert profile.item(ConsentItemKey.DEMOGRAPHIC_SELF_ID).stage is ConsentStage.POST_INTERVIEW


def test_consent_gate_requires_explicit_true() -> None:
    profile = get_profile("india_default@1")
    granted = {key: True for key in profile.required_keys()}
    assert profile.missing_required(granted) == set()
    granted[ConsentItemKey.RECORDING_TRANSCRIPTION] = False
    assert profile.missing_required(granted) == {ConsentItemKey.RECORDING_TRANSCRIPTION}
    assert ConsentItemKey.AGE_18_PLUS in profile.missing_required({})


def test_org_settings_defaults_match_decisions() -> None:
    s = OrgSettings()
    assert s.retention.recordings_days == 180
    assert s.retention.transcripts_days == 180
    assert s.retention.evaluations_days == 365
    assert s.reminder_channels == ["email"]
    assert s.require_hiring_manager_approval is False
    assert s.default_language == "en-IN"
    assert s.default_scheduling.reschedule.max_self_serve == 2
    assert s.default_scheduling.reschedule.cutoff_minutes == 60
