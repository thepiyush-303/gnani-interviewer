"""Read-only starter library (decisions.md Q2, Q3). Platform content, not tenant data."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter

from interviewer_common.library import load_library
from interviewer_common.library.models import (
    LibraryCompetency,
    LibraryQuestion,
    LibraryScreening,
    LibraryTemplate,
)
from interviewer_common.plan.models import LevelBand, RoleFamily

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
