"""Per-organisation settings with the defaults accepted in decisions.md (2026-12-18)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from interviewer_common.plan.models import LanguageTag, Scheduling


class RetentionPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recordings_days: int = Field(default=180, ge=1, le=3650)
    transcripts_days: int = Field(default=180, ge=1, le=3650)
    evaluations_days: int = Field(default=365, ge=1, le=3650)
    decisions_days: int = Field(default=365, ge=1, le=3650)


ReminderChannel = Literal["email", "sms", "whatsapp"]


def _default_reminder_channels() -> list[ReminderChannel]:
    return ["email"]


class OrgSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    retention: RetentionPolicy = Field(default_factory=RetentionPolicy)
    reminder_channels: list[ReminderChannel] = Field(default_factory=_default_reminder_channels)
    require_hiring_manager_approval: bool = False
    default_language: LanguageTag = "en-IN"
    default_consent_profile: str = "india_default@1"
    default_scheduling: Scheduling = Field(default_factory=Scheduling)
