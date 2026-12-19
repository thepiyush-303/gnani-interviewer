from __future__ import annotations

from collections import Counter

import pytest

from interviewer_common.library import LibraryError, build_plan_from_template, load_library
from interviewer_common.library.models import LibraryStatus
from interviewer_common.plan import validate_plan
from interviewer_common.plan.models import LevelBand, QuestionSource

ALL_BANDS = {LevelBand.ENTRY, LevelBand.MID, LevelBand.SENIOR}


def test_library_shape() -> None:
    lib = load_library()
    families = Counter(str(c.family) for c in lib.competencies.values())
    assert families == {
        "core": 6,
        "software_engineering": 5,
        "customer_support": 5,
        "campus_fresher": 2,
    }
    assert set(lib.templates) == {
        "backend_engineer_sde2",
        "support_associate_l1",
        "graduate_engineer_trainee",
    }


def test_bands_match_the_families_that_use_them() -> None:
    lib = load_library()
    for c in lib.competencies.values():
        bands = set(c.anchors)
        if c.family == "core":
            assert bands == ALL_BANDS, c.id
        elif c.id == "system_design":
            assert bands == {LevelBand.MID, LevelBand.SENIOR}
        elif c.family == "software_engineering":
            assert bands == ALL_BANDS, c.id
        elif c.family == "customer_support":
            assert bands == {LevelBand.ENTRY, LevelBand.MID}, c.id
        else:
            assert bands == {LevelBand.ENTRY}, c.id


def test_every_competency_has_at_least_two_questions() -> None:
    lib = load_library()
    for cid in lib.competencies:
        assert len(lib.questions_for(cid)) >= 2, cid


def test_everything_is_draft_until_reviewed() -> None:
    lib = load_library()
    items = [
        *lib.competencies.values(),
        *lib.questions.values(),
        *lib.screening.values(),
        *lib.templates.values(),
    ]
    assert {i.status for i in items} == {LibraryStatus.DRAFT}


@pytest.mark.parametrize(
    "template_id", ["backend_engineer_sde2", "support_associate_l1", "graduate_engineer_trainee"]
)
def test_starter_templates_validate_with_zero_issues(template_id: str) -> None:
    plan = build_plan_from_template(template_id)
    assert validate_plan(plan) == []
    assert all(q.source is QuestionSource.LIBRARY and q.library_ref for q in plan.questions)
    assert all(c.library_ref for c in plan.competencies)


def test_template_uses_level_band_anchors() -> None:
    lib = load_library()
    plan = build_plan_from_template("backend_engineer_sde2")  # sde2 -> mid band
    td = next(c for c in plan.competencies if c.id == "technical_depth")
    assert td.anchors == lib.competencies["technical_depth"].anchors[LevelBand.MID]


def test_duration_override() -> None:
    plan = build_plan_from_template("backend_engineer_sde2", duration_min=30)
    assert plan.role.duration_min == 30


def test_unknown_template() -> None:
    with pytest.raises(LibraryError):
        build_plan_from_template("astronaut")
