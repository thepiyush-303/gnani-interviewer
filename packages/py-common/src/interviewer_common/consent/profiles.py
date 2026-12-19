"""Consent profiles (decisions.md Q7).

A profile lists the consent items a candidate sees and which are required.
Notice *text* is versioned separately in the ``notice_versions`` table, and its
body is pending counsel review (Phase 2). The item definitions here are what
the server-side consent gate checks.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class ConsentItemKey(StrEnum):
    AI_INTERACTION = "ai_interaction"
    RECORDING_TRANSCRIPTION = "recording_transcription"
    AI_ASSISTED_EVALUATION = "ai_assisted_evaluation"
    AGE_18_PLUS = "age_18_plus"
    RESUME_TAILORING = "resume_tailoring"
    MESSAGING_REMINDERS = "messaging_reminders"
    SERVICE_IMPROVEMENT = "service_improvement"
    DEMOGRAPHIC_SELF_ID = "demographic_self_id"


class ConsentStage(StrEnum):
    PRE_INTERVIEW = "pre_interview"
    POST_INTERVIEW = "post_interview"


class ConsentItemDef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    key: ConsentItemKey
    required: bool
    stage: ConsentStage = ConsentStage.PRE_INTERVIEW
    summary: str = Field(description="Plain-language summary; final wording is in the notice text")
    why: str = Field(description="Internal note: the reason or law behind the item")


class ConsentProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    name: str
    items: tuple[ConsentItemDef, ...]
    min_notice_business_days: int = Field(
        default=0, ge=0, description="Notice must precede the interview by this many business days"
    )

    def item(self, key: ConsentItemKey) -> ConsentItemDef:
        for item in self.items:
            if item.key is key:
                return item
        raise KeyError(key)

    def required_keys(
        self, stage: ConsentStage = ConsentStage.PRE_INTERVIEW
    ) -> set[ConsentItemKey]:
        return {i.key for i in self.items if i.required and i.stage is stage}

    def missing_required(
        self,
        granted: Mapping[ConsentItemKey, bool],
        stage: ConsentStage = ConsentStage.PRE_INTERVIEW,
    ) -> set[ConsentItemKey]:
        """Required items not explicitly granted. The session-start gate refuses if non-empty."""
        return {key for key in self.required_keys(stage) if granted.get(key) is not True}


_INDIA_DEFAULT_ITEMS: tuple[ConsentItemDef, ...] = (
    ConsentItemDef(
        key=ConsentItemKey.AI_INTERACTION,
        required=True,
        summary="Your interviewer is an AI, not a person. A person at the company makes the "
        "hiring decision.",
        why="EU AI Act Art. 50(1) (applies since 2 Aug 2026); NYC LL144, Illinois HB 3773, "
        "Colorado SB 26-189 and California ADMT pre-use notices; honesty.",
    ),
    ConsentItemDef(
        key=ConsentItemKey.RECORDING_TRANSCRIPTION,
        required=True,
        summary="We record the audio of this interview and turn it into text so the company "
        "can review what you said.",
        why="All-party-consent recording laws; DPDP/GDPR lawful basis; evaluation is built on "
        "verbatim quotes.",
    ),
    ConsentItemDef(
        key=ConsentItemKey.AI_ASSISTED_EVALUATION,
        required=True,
        summary="AI will summarise your answers against the listed skills. It suggests; a "
        "person decides. You can ask for a human review.",
        why="NYC LL144 (characteristics assessed); DPDP purpose-specific consent; GDPR Art. 22 "
        "transparency.",
    ),
    ConsentItemDef(
        key=ConsentItemKey.AGE_18_PLUS,
        required=True,
        summary="I confirm I am 18 or older.",
        why="DPDP Act: under-18s need verifiable parental consent; route them to the human "
        "process (verify).",
    ),
    ConsentItemDef(
        key=ConsentItemKey.RESUME_TAILORING,
        required=False,
        summary="Let the AI ask about a project from your résumé. If you say no, you get a "
        "general question instead. No penalty.",
        why="Separate purpose, so separate consent (purpose limitation).",
    ),
    ConsentItemDef(
        key=ConsentItemKey.MESSAGING_REMINDERS,
        required=False,
        summary="Text me reminders about my interview time (SMS or WhatsApp).",
        why="WhatsApp Business opt-in; TCPA (US); TRAI rules (India).",
    ),
    ConsentItemDef(
        key=ConsentItemKey.SERVICE_IMPROVEMENT,
        required=False,
        summary="Allow anonymised use of my interview to improve question and scoring quality.",
        why="Different purpose from hiring; opt-in, default off.",
    ),
    ConsentItemDef(
        key=ConsentItemKey.DEMOGRAPHIC_SELF_ID,
        required=False,
        stage=ConsentStage.POST_INTERVIEW,
        summary="Optional, used only to check our process is fair. Never seen by the people "
        "deciding.",
        why="Adverse-impact monitoring and bias audits; GDPR Art. 9 explicit consent; asked "
        "after the interview to avoid stereotype threat.",
    ),
)

INDIA_DEFAULT_V1 = ConsentProfile(
    id="india_default@1",
    name="India default (DPDP-ready)",
    items=_INDIA_DEFAULT_ITEMS,
)

PROFILES: dict[str, ConsentProfile] = {INDIA_DEFAULT_V1.id: INDIA_DEFAULT_V1}


def get_profile(profile_id: str) -> ConsentProfile:
    try:
        return PROFILES[profile_id]
    except KeyError as exc:
        raise KeyError(f"unknown consent profile: {profile_id}") from exc
