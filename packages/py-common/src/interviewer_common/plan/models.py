"""Interview Plan schema v1.

This module is the single source of truth for the interview plan
(decisions.md Q1). Pydantic models -> JSON Schema -> OpenAPI -> TypeScript.

Structural rules (types, ranges, id formats) live here. Cross-field rules
(weights sum to 100, time budget, references) live in ``validate.py`` so the
recruiter UI can show them as a list of issues instead of a parse failure.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION: Literal[1] = 1

Id = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")]
"""Lowercase snake_case id for competencies, questions, slots and screening items."""

SignalId = Annotated[str, Field(pattern=r"^[A-Z]{1,4}[+-][0-9]{1,2}$")]
"""Signal id such as ``OW+1`` (positive indicator) or ``OW-2`` (negative indicator)."""

LanguageTag = Annotated[str, Field(pattern=r"^[a-z]{2,3}(-[A-Z]{2})?$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RoleFamily(StrEnum):
    SOFTWARE_ENGINEERING = "software_engineering"
    CUSTOMER_SUPPORT = "customer_support"
    CAMPUS_FRESHER = "campus_fresher"


class RoleLevel(StrEnum):
    SDE1 = "sde1"
    SDE2 = "sde2"
    SDE3 = "sde3"
    SUPPORT_L1 = "support_l1"
    SUPPORT_L2 = "support_l2"
    FRESHER = "fresher"


class LevelBand(StrEnum):
    """Rubric anchors are written per band, not per level."""

    ENTRY = "entry"
    MID = "mid"
    SENIOR = "senior"


LEVEL_BAND: dict[RoleLevel, LevelBand] = {
    RoleLevel.SDE1: LevelBand.ENTRY,
    RoleLevel.SDE2: LevelBand.MID,
    RoleLevel.SDE3: LevelBand.SENIOR,
    RoleLevel.SUPPORT_L1: LevelBand.ENTRY,
    RoleLevel.SUPPORT_L2: LevelBand.MID,
    RoleLevel.FRESHER: LevelBand.ENTRY,
}

FAMILY_LEVELS: dict[RoleFamily, frozenset[RoleLevel]] = {
    RoleFamily.SOFTWARE_ENGINEERING: frozenset({RoleLevel.SDE1, RoleLevel.SDE2, RoleLevel.SDE3}),
    RoleFamily.CUSTOMER_SUPPORT: frozenset({RoleLevel.SUPPORT_L1, RoleLevel.SUPPORT_L2}),
    RoleFamily.CAMPUS_FRESHER: frozenset({RoleLevel.FRESHER}),
}


class Role(_Strict):
    title: str = Field(min_length=3, max_length=120)
    family: RoleFamily
    level: RoleLevel
    location: str | None = Field(default=None, max_length=120)
    languages: list[LanguageTag] = Field(
        default_factory=lambda: ["en-IN"], min_length=1, max_length=4
    )
    duration_min: int = Field(default=25, ge=10, le=45)


class Signal(_Strict):
    """An observable thing a good (``+``) or weak (``-``) answer contains."""

    id: SignalId
    text: str = Field(min_length=5, max_length=300)

    @property
    def positive(self) -> bool:
        return "+" in self.id


class Anchors(_Strict):
    """Behaviourally anchored rating scale, levels 1 to 4 (decisions.md Q4)."""

    below_bar: str = Field(min_length=10, max_length=600, description="Level 1")
    partially_meets: str = Field(min_length=10, max_length=600, description="Level 2")
    meets: str = Field(min_length=10, max_length=600, description="Level 3")
    exceeds: str = Field(min_length=10, max_length=600, description="Level 4")

    def as_levels(self) -> dict[int, str]:
        return {1: self.below_bar, 2: self.partially_meets, 3: self.meets, 4: self.exceeds}


class DoNotConsider(StrEnum):
    ACCENT = "accent"
    GRAMMAR = "grammar"
    FILLER_WORDS = "filler_words"
    ANSWER_LENGTH = "answer_length"
    TONE_OF_VOICE = "tone_of_voice"
    PACE = "pace"
    NERVOUSNESS = "nervousness"
    VOCABULARY = "vocabulary"


BASE_DO_NOT_CONSIDER: tuple[DoNotConsider, ...] = (
    DoNotConsider.ACCENT,
    DoNotConsider.GRAMMAR,
    DoNotConsider.FILLER_WORDS,
    DoNotConsider.ANSWER_LENGTH,
    DoNotConsider.TONE_OF_VOICE,
    DoNotConsider.PACE,
    DoNotConsider.NERVOUSNESS,
)


class AiOrigin(_Strict):
    """Which AI run wrote an item (decisions.md Q5 provenance, D27).

    Items without it came from the library or from a person. ``reviewed`` turns
    true when a recruiter clicks "Mark reviewed"; until then publishing raises a
    warning for the item that needs its own tick (D8).
    """

    model: str = Field(min_length=1, max_length=80, description="Model that wrote it")
    prompt_version: str = Field(min_length=1, max_length=40, description="e.g. plan-draft@1")
    run_id: str | None = Field(default=None, max_length=64, description="The assistant run")
    reviewed: bool = False


class Competency(_Strict):
    id: Id
    library_ref: str | None = Field(
        default=None, max_length=120, description="e.g. core.ownership@1; null when custom"
    )
    name: str = Field(min_length=3, max_length=80)
    definition: str = Field(min_length=10, max_length=500)
    weight: int = Field(ge=1, le=100)
    must_pass: bool = False
    job_relatedness: str = Field(
        min_length=10,
        max_length=500,
        description="Why this competency matters for this job, ideally quoting the JD",
    )
    signals: list[Signal] = Field(min_length=2, max_length=12)
    anchors: Anchors
    insufficient_evidence: str = Field(min_length=10, max_length=400)
    do_not_consider: list[DoNotConsider] = Field(default_factory=lambda: list(BASE_DO_NOT_CONSIDER))
    language_skill: bool = Field(
        default=False,
        description="Explicit language-skill competency: high bias risk, always human-reviewed",
    )
    ai: AiOrigin | None = Field(default=None, description="Set when the AI assistant wrote it")

    @field_validator("do_not_consider")
    @classmethod
    def _always_include_base(cls, value: list[DoNotConsider]) -> list[DoNotConsider]:
        merged = set(value) | set(BASE_DO_NOT_CONSIDER)
        return sorted(merged, key=lambda item: list(DoNotConsider).index(item))


class QuestionType(StrEnum):
    BEHAVIOURAL = "behavioural"
    SITUATIONAL = "situational"
    TECHNICAL_VERBAL = "technical_verbal"
    PROJECT_DEEP_DIVE = "project_deep_dive"
    MOTIVATION = "motivation"


class QuestionSource(StrEnum):
    LIBRARY = "library"
    AI_GENERATED = "ai_generated"
    RECRUITER = "recruiter"


class ProbeType(StrEnum):
    OWNERSHIP = "ownership"
    SPECIFICITY = "specificity"
    OUTCOME = "outcome"
    REASONING = "reasoning"
    TRADE_OFF = "trade_off"
    FOLLOW_THROUGH = "follow_through"
    CLARIFY = "clarify"
    SCAFFOLD = "scaffold"


class Probe(_Strict):
    type: ProbeType
    text: str = Field(min_length=5, max_length=300)


class Question(_Strict):
    id: Id
    library_ref: str | None = Field(default=None, max_length=120)
    competency_ids: list[Id] = Field(
        min_length=1, max_length=2, description="Primary competency first"
    )
    type: QuestionType
    source: QuestionSource = QuestionSource.RECRUITER
    text: str = Field(min_length=10, max_length=400)
    variants: list[str] = Field(default_factory=list, max_length=5)
    must_cover: bool = True
    time_alloc_s: int = Field(ge=60, le=900)
    difficulty: int = Field(default=2, ge=1, le=3)
    probes: list[Probe] = Field(default_factory=list, max_length=6)
    expected_signals: list[SignalId] = Field(default_factory=list, max_length=12)
    ai: AiOrigin | None = Field(default=None, description="Set when the AI assistant wrote it")


class ResumeSlot(_Strict):
    """A per-candidate question generated from the résumé before the interview starts."""

    id: Id
    competency_id: Id
    time_alloc_s: int = Field(ge=120, le=600)
    fallback_question_id: Id = Field(
        description="Asked instead when there is no résumé or the candidate declines tailoring"
    )


class ScreeningAnswerType(StrEnum):
    ENUM = "enum"
    BOOLEAN = "boolean"
    NUMBER = "number"
    TEXT = "text"


class ScreeningQuestion(_Strict):
    """Eligibility fact (notice period, location...). Never scored; flags never auto-reject."""

    id: Id
    library_ref: str | None = Field(default=None, max_length=120)
    text: str = Field(min_length=5, max_length=300)
    answer_type: ScreeningAnswerType
    options: list[str] = Field(default_factory=list, max_length=10)
    flag_if: list[str] = Field(
        default_factory=list,
        max_length=10,
        description="Answers that raise a knock-out flag for human review",
    )
    ai: AiOrigin | None = Field(default=None, description="Set when the AI assistant wrote it")

    @model_validator(mode="after")
    def _options_match_type(self) -> ScreeningQuestion:
        if self.answer_type is ScreeningAnswerType.ENUM:
            if len(self.options) < 2:
                raise ValueError("enum screening questions need at least 2 options")
            unknown = set(self.flag_if) - set(self.options)
            if unknown:
                raise ValueError(f"flag_if values not in options: {sorted(unknown)}")
        elif self.options:
            raise ValueError("options are only allowed for enum screening questions")
        if self.answer_type is ScreeningAnswerType.BOOLEAN and not set(self.flag_if) <= {
            "true",
            "false",
        }:
            raise ValueError("boolean flag_if values must be 'true' or 'false'")
        return self


class InterviewSettings(_Strict):
    max_probes: int = Field(default=2, ge=0, le=3)
    voice: str | None = Field(default=None, max_length=80)
    warmup: bool = True
    practice_question: bool = True
    candidate_qa: bool = True
    proctoring: bool = True
    """Camera, entire-screen sharing and full screen during the interview (decisions.md D71).
    Every signal is a note for a person to check, never a score."""


class SchedulingMode(StrEnum):
    SELF_BOOK = "self_book"
    ASSIGNED = "assigned"
    OPEN_WINDOW = "open_window"


class ReschedulePolicy(_Strict):
    max_self_serve: int = Field(default=2, ge=0, le=5)
    cutoff_minutes: int = Field(default=60, ge=0, le=10_080)


class Scheduling(_Strict):
    """Defaults from decisions.md Q6."""

    mode: SchedulingMode = SchedulingMode.SELF_BOOK
    start_window_min: int = Field(default=15, ge=5, le=60)
    late_grace_min: int = Field(default=10, ge=0, le=30)
    reschedule: ReschedulePolicy = Field(default_factory=ReschedulePolicy)
    min_notice_business_days: int = Field(default=0, ge=0, le=30)
    allow_start_now: bool = True


class InterviewPlan(_Strict):
    schema_version: Literal[1] = SCHEMA_VERSION
    role: Role
    competencies: list[Competency] = Field(min_length=1, max_length=8)
    questions: list[Question] = Field(min_length=1, max_length=20)
    resume_slots: list[ResumeSlot] = Field(default_factory=list, max_length=2)
    screening: list[ScreeningQuestion] = Field(default_factory=list, max_length=10)
    settings: InterviewSettings = Field(default_factory=InterviewSettings)
    scheduling: Scheduling = Field(default_factory=Scheduling)
    consent_profile: str = Field(default="india_default@1", max_length=60)
