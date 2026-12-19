"""Read-only starter library (decisions.md Q2, Q3). Platform content, not tenant data."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from interviewer_common.library import load_library
from interviewer_common.library.models import (
    LibraryCompetency,
    LibraryQuestion,
    LibraryScreening,
    LibraryTemplate,
)
from interviewer_common.plan import validate as plan_rules
from interviewer_common.plan.models import (
    BASE_DO_NOT_CONSIDER,
    FAMILY_LEVELS,
    LEVEL_BAND,
    DoNotConsider,
    LevelBand,
    RoleFamily,
    RoleLevel,
)

router = APIRouter(prefix="/v1/library", tags=["library"])


@router.get("/competencies", response_model=list[LibraryCompetency])
async def list_competencies(
    family: Literal["core"] | RoleFamily | None = None,
    band: LevelBand | None = None,
) -> list[LibraryCompetency]:
    items = load_library().competencies.values()
    return [
        c
        for c in items
        if (family is None or c.family == family) and (band is None or band in c.anchors)
    ]


@router.get("/questions", response_model=list[LibraryQuestion])
async def list_questions(
    competency: str | None = None, band: LevelBand | None = None
) -> list[LibraryQuestion]:
    items = load_library().questions.values()
    return [
        q
        for q in items
        if (competency is None or competency in q.competency_ids)
        and (band is None or band in q.bands)
    ]


@router.get("/screening", response_model=list[LibraryScreening])
async def list_screening() -> list[LibraryScreening]:
    return list(load_library().screening.values())


@router.get("/templates", response_model=list[LibraryTemplate])
async def list_templates() -> list[LibraryTemplate]:
    return list(load_library().templates.values())


class FamilyMeta(BaseModel):
    family: RoleFamily
    levels: list[RoleLevel]


class FixedSegments(BaseModel):
    """Seconds the interview spends outside questions (the time check adds these)."""

    intro_s: int
    warmup_s: int
    candidate_qa_s: int
    close_s: int


class PlanMeta(BaseModel):
    """Rules the plan editor needs, sent from the Python source so they never drift."""

    families: list[FamilyMeta]
    level_band: dict[RoleLevel, LevelBand]
    base_do_not_consider: list[DoNotConsider]
    optional_do_not_consider: list[DoNotConsider]
    fixed_segments: FixedSegments


@router.get("/meta", response_model=PlanMeta)
async def plan_meta() -> PlanMeta:
    level_order = list(RoleLevel)
    return PlanMeta(
        families=[
            FamilyMeta(family=f, levels=sorted(levels, key=level_order.index))
            for f, levels in FAMILY_LEVELS.items()
        ],
        level_band=dict(LEVEL_BAND),
        base_do_not_consider=list(BASE_DO_NOT_CONSIDER),
        optional_do_not_consider=[d for d in DoNotConsider if d not in BASE_DO_NOT_CONSIDER],
        fixed_segments=FixedSegments(
            intro_s=plan_rules.INTRO_S,
            warmup_s=plan_rules.WARMUP_S,
            candidate_qa_s=plan_rules.CANDIDATE_QA_S,
            close_s=plan_rules.CLOSE_S,
        ),
    )
