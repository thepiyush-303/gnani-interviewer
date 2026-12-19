"""Models for the starter competency library and question bank (decisions.md Q2, Q3)."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from interviewer_common.plan.models import (
    Anchors,
    Id,
    LevelBand,
    Probe,
    QuestionType,
    RoleFamily,
    RoleLevel,
    ScreeningAnswerType,
    Signal,
    SignalId,
)


class LibraryStatus(StrEnum):
    DRAFT = "draft"
    """Authored, not yet reviewed by a recruiter or I/O psychologist."""
    PILOTED = "piloted"
    """Used in test drives and early interviews; score statistics collected."""
    CALIBRATED = "calibrated"
    """Reviewed and shown to separate strong from weak answers."""
    RETIRED = "retired"


LibraryFamily = Literal["core"] | RoleFamily


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LibraryCompetency(_Strict):
    id: Id
    family: LibraryFamily
    version: int = Field(default=1, ge=1)
    status: LibraryStatus = LibraryStatus.DRAFT
    name: str = Field(min_length=3, max_length=80)
    definition: str = Field(min_length=10, max_length=500)
    signals: list[Signal] = Field(min_length=2, max_length=12)
    insufficient_evidence: str = Field(min_length=10, max_length=400)
    anchors: dict[LevelBand, Anchors] = Field(min_length=1)
    skill_tags: list[str] = Field(default_factory=list)
    language_skill: bool = False

    @property
    def ref(self) -> str:
        return f"{self.family}.{self.id}@{self.version}"


class LibraryQuestion(_Strict):
    id: Id
    version: int = Field(default=1, ge=1)
    status: LibraryStatus = LibraryStatus.DRAFT
    competency_ids: list[Id] = Field(min_length=1, max_length=2)
    type: QuestionType
    bands: list[LevelBand] = Field(min_length=1)
    difficulty: int = Field(default=2, ge=1, le=3)
    default_time_alloc_s: int = Field(default=240, ge=60, le=900)
    text: str = Field(min_length=10, max_length=400)
    variants: list[str] = Field(default_factory=list, max_length=5)
    probes: list[Probe] = Field(default_factory=list, max_length=6)
    expected_signals: list[SignalId] = Field(default_factory=list)

    @property
    def ref(self) -> str:
        return f"question.{self.id}@{self.version}"


class LibraryScreening(_Strict):
    id: Id
    version: int = Field(default=1, ge=1)
    status: LibraryStatus = LibraryStatus.DRAFT
    text: str = Field(min_length=5, max_length=300)
    answer_type: ScreeningAnswerType
    options: list[str] = Field(default_factory=list)
    flag_if: list[str] = Field(default_factory=list)

    @property
    def ref(self) -> str:
        return f"screening.{self.id}@{self.version}"


class TemplateCompetency(_Strict):
    ref: Id = Field(description="Library competency id")
    weight: int = Field(ge=1, le=100)
    must_pass: bool = False
    job_relatedness: str = Field(min_length=10, max_length=500)


class TemplateQuestion(_Strict):
    ref: Id = Field(description="Library question id")
    must_cover: bool = True
    time_alloc_s: int | None = Field(default=None, ge=60, le=900)


class LibraryTemplate(_Strict):
    id: Id
    status: LibraryStatus = LibraryStatus.DRAFT
    title: str = Field(min_length=3, max_length=120)
    description: str = Field(min_length=10, max_length=500)
    family: RoleFamily
    level: RoleLevel
    duration_min: int = Field(ge=10, le=45)
    competencies: list[TemplateCompetency] = Field(min_length=1)
    questions: list[TemplateQuestion] = Field(min_length=1)
    screening: list[Id] = Field(default_factory=list)
