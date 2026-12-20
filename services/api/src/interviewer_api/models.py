"""ORM models for the Stage 0 foundation tables (decisions.md Q1).

The migration ``0001_foundations`` creates these tables plus what the ORM
can't express: row-level security policies and append-only triggers.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, ClassVar

from sqlalchemy import (
    TIMESTAMP,
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

MEMBERSHIP_ROLES = ("admin", "recruiter", "hiring_manager", "viewer")
INTERVIEW_STATUSES = ("draft", "published", "closed")
CONSENT_KINDS = ("grant", "withdraw")
ACTOR_TYPES = ("user", "candidate", "system")
LEGAL_REVIEW_STATES = ("draft", "reviewed")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        uuid.UUID: UUID(as_uuid=True),
        dt.datetime: TIMESTAMP(timezone=True),
        dict[str, Any]: JSONB,
        list[Any]: JSONB,
        bytes: LargeBinary,
    }


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))


def _created_at() -> Mapped[dt.datetime]:
    return mapped_column(server_default=func.now())


def _org_fk(*, nullable: bool = False, index: bool = True) -> Mapped[Any]:
    return mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=nullable, index=index
    )


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(Text, unique=True)
    settings: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    created_at: Mapped[dt.datetime] = _created_at()


class OrgKey(Base):
    """One wrapped data key per organisation (ADR 0005). Deleting it crypto-shreds the org."""

    __tablename__ = "org_keys"

    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    wrapped_dek: Mapped[bytes]
    kek_id: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = _created_at()


class User(Base):
    """Platform-level account (recruiters, hiring managers). Not tenant-scoped."""

    __tablename__ = "users"
    __table_args__ = (CheckConstraint("email = lower(email)", name="email_lowercase"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = _created_at()


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (CheckConstraint(_in("role", MEMBERSHIP_ROLES), name="role"),)

    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = _created_at()


class Interview(Base):
    __tablename__ = "interviews"
    # Fetch server-generated values (updated_at) with RETURNING instead of a lazy load,
    # which async sessions can't do.
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 (SQLAlchemy reads it as-is)
    __table_args__ = (CheckConstraint(_in("status", INTERVIEW_STATUSES), name="status"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk()
    title: Mapped[str] = mapped_column(Text)
    role_family: Mapped[str] = mapped_column(Text)
    level: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'draft'"))
    draft_plan: Mapped[dict[str, Any] | None]
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("interview_versions.id", use_alter=True, ondelete="SET NULL")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = _created_at()
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    # Phase 1a (decisions.md Q15)
    department: Mapped[str | None] = mapped_column(Text)
    job_description: Mapped[str | None] = mapped_column(Text)
    draft_revision: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    """Bumped on every save; a save naming an older revision is refused (D10)."""
    draft_sha256: Mapped[str | None] = mapped_column(Text)
    """Fingerprint of the draft when it is a valid plan; compared with the current version."""
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    closed_at: Mapped[dt.datetime | None]
    # Phase 2 (decisions.md Q18)
    link_rules: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    """Expiry, attempts and return window for new candidate links (D41); {} = defaults."""
    public_slug: Mapped[str | None] = mapped_column(Text, unique=True)
    """The public link's random id (D37). Public by design, so stored as is."""
    public_link_open: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class InterviewVersion(Base):
    """A published, frozen plan. Immutable (trigger); sessions pin to one of these."""

    __tablename__ = "interview_versions"
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 (SQLAlchemy reads it as-is)
    __table_args__ = (UniqueConstraint("interview_id", "version_no"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk()
    interview_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("interviews.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    plan: Mapped[dict[str, Any]]
    plan_schema_version: Mapped[int] = mapped_column(Integer)
    plan_sha256: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    published_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())
    # Phase 1a: what was frozen alongside the plan (D8)
    job_description: Mapped[str | None] = mapped_column(Text)
    acknowledged_warnings: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))


class Candidate(Base):
    """Personal data is stored encrypted (ADR 0005); ``email_bidx`` allows lookups."""

    __tablename__ = "candidates"
    __table_args__ = (UniqueConstraint("org_id", "email_bidx"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk()
    name_enc: Mapped[bytes | None]
    email_enc: Mapped[bytes]
    email_bidx: Mapped[bytes]
    created_at: Mapped[dt.datetime] = _created_at()


class NoticeVersion(Base):
    """Exact notice text shown to candidates. ``org_id`` NULL = platform template. Immutable."""

    __tablename__ = "notice_versions"
    __table_args__ = (
        UniqueConstraint(
            "org_id", "consent_profile", "locale", "version", postgresql_nulls_not_distinct=True
        ),
        CheckConstraint(_in("legal_review", LEGAL_REVIEW_STATES), name="legal_review"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID | None] = _org_fk(nullable=True)
    consent_profile: Mapped[str] = mapped_column(Text)
    locale: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    body_md: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(Text)
    items: Mapped[list[Any]]
    created_at: Mapped[dt.datetime] = _created_at()
    legal_review: Mapped[str] = mapped_column(Text, server_default=text("'draft'"))
    """'draft' until a lawyer has reviewed the wording; candidates then see a note (D38)."""


class Consent(Base):
    """Append-only consent ledger (decisions.md Q7). Withdrawals are new rows."""

    __tablename__ = "consents"
    __table_args__ = (
        CheckConstraint(_in("kind", CONSENT_KINDS), name="kind"),
        Index(None, "org_id", "candidate_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk(index=False)  # covered by (org_id, candidate_id)
    candidate_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("candidates.id"))
    invite_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("candidate_invites.id"))
    notice_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("notice_versions.id"))
    kind: Mapped[str] = mapped_column(Text)
    items: Mapped[list[Any]]
    method: Mapped[str] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(Text)
    locale: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = _created_at()


class AuditLog(Base):
    """Append-only audit trail (idea.md SEC-03). ``org_id`` NULL = platform-level event."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        CheckConstraint(_in("actor_type", ACTOR_TYPES), name="actor_type"),
        Index(None, "org_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    org_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE")
    )
    actor_type: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    target_type: Mapped[str | None] = mapped_column(Text)
    target_id: Mapped[str | None] = mapped_column(Text)
    meta: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, server_default=text("'{}'::jsonb")
    )
    ip: Mapped[str | None] = mapped_column(INET)
    created_at: Mapped[dt.datetime] = _created_at()


class TeamInvite(Base):
    """An Admin's invitation to join the organisation (T5). Tenant-scoped.

    The invitee isn't a member yet, so it is looked up by token through the
    ``app_find_team_invite`` function (migration 0002), not by a tenant query.
    """

    __tablename__ = "team_invites"
    __table_args__ = (
        CheckConstraint(_in("role", MEMBERSHIP_ROLES), name="role"),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk()
    email: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)
    token_hash: Mapped[bytes] = mapped_column(unique=True)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[dt.datetime] = _created_at()
    expires_at: Mapped[dt.datetime]
    accepted_at: Mapped[dt.datetime | None]
    accepted_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    revoked_at: Mapped[dt.datetime | None]


class LoginToken(Base):
    """One-time magic-link token (D2, D11). Only the SHA-256 of the token is stored."""

    __tablename__ = "login_tokens"
    __table_args__ = (
        Index(None, "email", "created_at"),
        Index(None, "requested_ip", "created_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(Text)
    token_hash: Mapped[bytes] = mapped_column(unique=True)
    next_path: Mapped[str | None] = mapped_column(Text)
    requested_ip: Mapped[str | None] = mapped_column(INET)
    created_at: Mapped[dt.datetime] = _created_at()
    expires_at: Mapped[dt.datetime]
    used_at: Mapped[dt.datetime | None]


class UserSession(Base):
    """A signed-in browser (T1, D11). Only the SHA-256 of the cookie value is stored."""

    __tablename__ = "user_sessions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[bytes] = mapped_column(unique=True)
    active_org_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL")
    )
    is_demo: Mapped[bool] = mapped_column(server_default=text("false"))
    ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = _created_at()
    last_seen_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())
    revoked_at: Mapped[dt.datetime | None]


class EmailOutbox(Base):
    """Every email the platform sends. In development this *is* the delivery (T3)."""

    __tablename__ = "email_outbox"
    __table_args__ = (Index(None, "created_at"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    to_email: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(Text)
    body_text: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = _created_at()


INVITE_SOURCES = ("recruiter", "public")
REQUEST_KINDS = ("other_format", "accommodation", "under_18")
REQUEST_STATUSES = ("open", "approved", "declined")
SESSION_STATUSES = (
    "created",
    "live",
    "completed",
    "ended_by_candidate",
    "interrupted",
    "failed",
)
"""``created`` by the consent gate (Phase 2); ``live`` once the interviewer begins
(Phase 3a, decisions.md Q19). The last four are final."""
OPEN_SESSION_STATUSES = ("created", "live")
UTTERANCE_SPEAKERS = ("agent", "candidate")
UTTERANCE_KINDS = (
    "intro",
    "question",
    "probe",
    "repeat",
    "prompt",
    "closing",
    "reply",
    "answer",
    "request",
)
"""Agent: intro (greeting, AI disclosure, readiness question), question (with the
acknowledgement before it), probe (a follow-up; Phase 5a), repeat, prompt (a silence
nudge, hold or mic line, an "I'm an AI" answer; Phase 4), closing. Candidate: reply (to
the readiness question), answer (to an interview question), request ("can you repeat
that?", "give me a minute"; Phase 4)."""
UTTERANCE_SOURCES = ("realtime", "batch")


class CandidateInvite(Base):
    """One candidate's link to one interview (decisions.md Q18, D37, D41). Tenant-scoped.

    Looked up by token through ``app_find_candidate_invite`` (migration 0004): the
    candidate has no account. Only the token's SHA-256 is used for lookups; the
    token itself is kept encrypted with the company's key, so recruiters can copy
    the link again.
    """

    __tablename__ = "candidate_invites"
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 (SQLAlchemy reads it as-is)
    __table_args__ = (
        CheckConstraint(_in("source", INVITE_SOURCES), name="source"),
        Index(None, "interview_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk()
    interview_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("interviews.id"))
    candidate_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("candidates.id"), index=True)
    source: Mapped[str] = mapped_column(Text)
    token_hash: Mapped[bytes] = mapped_column(unique=True)
    token_enc: Mapped[bytes]
    expires_at: Mapped[dt.datetime]
    max_attempts: Mapped[int] = mapped_column(Integer)
    resume_hours: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_ip: Mapped[str | None] = mapped_column(INET)
    created_at: Mapped[dt.datetime] = _created_at()
    email_sent_at: Mapped[dt.datetime | None]
    opened_at: Mapped[dt.datetime | None]
    consented_at: Mapped[dt.datetime | None]
    """Set by a consent, cleared by a withdrawal. The ledger (``consents``) is the record."""
    interview_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("interview_versions.id")
    )
    """The published version the candidate consented to."""
    preflight: Mapped[dict[str, Any] | None]
    preflight_at: Mapped[dt.datetime | None]
    prefs: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    """Self-serve settings from pre-flight (Q7 Tier 1), used by the voice interview."""
    started_at: Mapped[dt.datetime | None]
    revoked_at: Mapped[dt.datetime | None]


class CandidateRequest(Base):
    """A request for another format, an accommodation, or an under-18 referral (D43, D44).

    ``note_enc`` may reveal a disability (Q7), so it is encrypted and shown only to
    people who can manage candidates.
    """

    __tablename__ = "candidate_requests"
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 (SQLAlchemy reads it as-is)
    __table_args__ = (
        CheckConstraint(_in("kind", REQUEST_KINDS), name="kind"),
        CheckConstraint(_in("status", REQUEST_STATUSES), name="status"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk()
    invite_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("candidate_invites.id"), index=True)
    kind: Mapped[str] = mapped_column(Text)
    options: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    note_enc: Mapped[bytes | None]
    status: Mapped[str] = mapped_column(Text, server_default=text("'open'"))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[dt.datetime | None]
    created_at: Mapped[dt.datetime] = _created_at()


class InterviewSession(Base):
    """One attempt at the interview, created by the consent gate (idea.md Phase 2).

    Phase 3 attaches the live voice room to it.
    """

    __tablename__ = "interview_sessions"
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 (SQLAlchemy reads it as-is)
    __table_args__ = (
        CheckConstraint(_in("status", SESSION_STATUSES), name="status"),
        UniqueConstraint("invite_id", "attempt_no"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk()
    invite_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("candidate_invites.id"))
    interview_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("interview_versions.id"))
    consent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("consents.id"))
    attempt_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, server_default=text("'created'"), index=True)
    ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = _created_at()
    # --- the voice room (Phase 3a, decisions.md Q19)
    room_name: Mapped[str | None] = mapped_column(Text, unique=True)
    dispatched_at: Mapped[dt.datetime | None]
    """When LiveKit was asked for this room's interviewer (explicit dispatch, CONV-01)."""
    live_at: Mapped[dt.datetime | None]
    agent_seen_at: Mapped[dt.datetime | None]
    """Last message from the voice worker; counts towards the live-interview limit."""
    ended_at: Mapped[dt.datetime | None]
    end_reason: Mapped[str | None] = mapped_column(Text)
    clock_ms: Mapped[int | None] = mapped_column(Integer)
    speech: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    """Speech setup used: mode (gnani or fake), models, voice, language."""
    latency: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    """Voice-to-voice summary written when the interview ends (P50, P95, turns)."""
    # --- recording and retention (Phase 3b, decisions.md Q20)
    recording: Mapped[bool] = mapped_column(server_default=text("false"))
    """Set at begin, only with recording consent; the API refuses pieces otherwise."""
    recording_deleted_at: Mapped[dt.datetime | None]
    transcript_deleted_at: Mapped[dt.datetime | None]


class SessionUtterance(Base):
    """One line of the transcript (idea.md CONV-16). The text is encrypted with the
    company's key: it is the candidate's own words."""

    __tablename__ = "session_utterances"
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 (SQLAlchemy reads it as-is)
    __table_args__ = (
        CheckConstraint(_in("speaker", UTTERANCE_SPEAKERS), name="speaker"),
        CheckConstraint(_in("kind", UTTERANCE_KINDS), name="kind"),
        CheckConstraint(_in("source", UTTERANCE_SOURCES), name="source"),
        UniqueConstraint("session_id", "seq"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk()
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interview_sessions.id", ondelete="CASCADE")
    )
    seq: Mapped[int] = mapped_column(Integer)
    speaker: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    question_id: Mapped[str | None] = mapped_column(Text)
    text_enc: Mapped[bytes]
    interrupted: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    started_ms: Mapped[int | None] = mapped_column(Integer)
    """Milliseconds from the start of the interview clock."""
    ended_ms: Mapped[int | None] = mapped_column(Integer)
    language: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text, server_default=text("'realtime'"))
    created_at: Mapped[dt.datetime] = _created_at()


class SessionTurn(Base):
    """Timings of one exchange: the candidate stops, the interviewer answers (OBS-01).

    All values are milliseconds; any may be missing when the stage didn't happen.
    """

    __tablename__ = "session_turns"
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 (SQLAlchemy reads it as-is)
    __table_args__ = (UniqueConstraint("session_id", "turn_no"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk()
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interview_sessions.id", ondelete="CASCADE")
    )
    turn_no: Mapped[int] = mapped_column(Integer)
    end_of_turn_ms: Mapped[int | None] = mapped_column(Integer)
    """From the end of the candidate's speech to deciding their answer is finished."""
    transcription_ms: Mapped[int | None] = mapped_column(Integer)
    """From the end of speech to the final transcript."""
    reply_ms: Mapped[int | None] = mapped_column(Integer)
    """Time to the first word of the reply (the script now; an AI model in Phase 5)."""
    tts_first_audio_ms: Mapped[int | None] = mapped_column(Integer)
    voice_to_voice_ms: Mapped[int | None] = mapped_column(Integer)
    """From the end of the candidate's speech to the interviewer's first sound."""
    created_at: Mapped[dt.datetime] = _created_at()


class SessionEvent(Base):
    """Something that happened in a live interview: joined, time warnings, controls used."""

    __tablename__ = "session_events"
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 (SQLAlchemy reads it as-is)

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk()
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interview_sessions.id", ondelete="CASCADE"), index=True
    )
    type: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    clock_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = _created_at()


class RecordingSegment(Base):
    """One 30-second piece of the two-channel recording (idea.md CONV-15, D55). The file is
    encrypted with the company's key; ``sha256`` fingerprints the audio before encryption."""

    __tablename__ = "recording_segments"
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 (SQLAlchemy reads it as-is)
    __table_args__ = (UniqueConstraint("session_id", "segment_no"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk()
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interview_sessions.id", ondelete="CASCADE")
    )
    segment_no: Mapped[int] = mapped_column(Integer)
    start_ms: Mapped[int] = mapped_column(Integer)
    duration_ms: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(Integer)
    storage_key: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = _created_at()


MEDIA_KINDS = ("camera", "screen")
DECISIONS = ("advance", "hold", "reject")


class MediaChunk(Base):
    """A few seconds of the candidate's camera or screen, recorded by their browser
    (decisions.md D74). One recorder run is a ``take``, named by the interview clock when it
    started; its chunks joined in order make one WebM file. Encrypted like the audio."""

    __tablename__ = "media_chunks"
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 (SQLAlchemy reads it as-is)
    __table_args__ = (
        UniqueConstraint("session_id", "kind", "take", "seq"),
        CheckConstraint(_in("kind", MEDIA_KINDS), name="kind"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk()
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interview_sessions.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(Text)
    take: Mapped[int] = mapped_column(Integer)
    """The interview clock (ms) when this recorder started; also where the take begins."""
    seq: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(Integer)
    storage_key: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = _created_at()


class SessionEvaluation(Base):
    """One evaluation of an attempt (idea.md EVAL-12). Never changed: re-evaluating adds a
    version. ``result`` is the scorecard with its verbatim evidence."""

    __tablename__ = "session_evaluations"
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 (SQLAlchemy reads it as-is)
    __table_args__ = (UniqueConstraint("session_id", "version"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk()
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interview_sessions.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    evaluator: Mapped[str] = mapped_column(Text)
    result: Mapped[dict[str, Any]] = mapped_column()
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = _created_at()


class SessionReview(Base):
    """A person's decision on an attempt, and their acknowledgement of its integrity notes."""

    __tablename__ = "session_reviews"
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 (SQLAlchemy reads it as-is)
    __table_args__ = (CheckConstraint(_in("decision", DECISIONS), name="decision"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk()
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interview_sessions.id", ondelete="CASCADE"), unique=True
    )
    decision: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[dt.datetime | None]
    integrity_ack_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    integrity_ack_at: Mapped[dt.datetime | None]
    created_at: Mapped[dt.datetime] = _created_at()


class ScoreOverride(Base):
    """A reviewer changed a competency score, with a reason (idea.md REV-08). Kept for
    calibration: how often people disagree with the evaluator, and which way."""

    __tablename__ = "score_overrides"
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 (SQLAlchemy reads it as-is)

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk()
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interview_sessions.id", ondelete="CASCADE"), index=True
    )
    evaluation_version: Mapped[int] = mapped_column(Integer)
    competency_id: Mapped[str] = mapped_column(Text)
    ai_score: Mapped[int | None] = mapped_column(Integer)
    score: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = _created_at()


TENANT_TABLES = (
    "organizations",
    "org_keys",
    "memberships",
    "interviews",
    "interview_versions",
    "candidates",
    "consents",
    "audit_logs",
    "notice_versions",
    "team_invites",
    "candidate_invites",
    "candidate_requests",
    "interview_sessions",
    "session_utterances",
    "session_turns",
    "session_events",
    "recording_segments",
    "media_chunks",
    "session_evaluations",
    "session_reviews",
    "score_overrides",
)
PLATFORM_TABLES = ("users", "login_tokens", "user_sessions", "email_outbox")
"""Not tenant-scoped: no org_id, no row-level security."""
SECURITY_DEFINER_FUNCTIONS = (
    "app_user_memberships(uuid)",
    "app_find_team_invite(bytea)",
    "app_find_candidate_invite(bytea)",
    "app_find_public_interview(text)",
    "app_find_interview_session(uuid)",
    "app_count_live_sessions(timestamp with time zone)",
    "app_stale_live_sessions(timestamp with time zone)",
    "app_sessions_due_for_deletion(timestamp with time zone)",
)
"""Cross-org lookups that row-level security would otherwise hide (migrations 0002, 0004,
0005, 0006)."""
APPEND_ONLY_TABLES = ("audit_logs", "consents")
IMMUTABLE_TABLES = ("interview_versions", "notice_versions")


AI_RUN_KINDS = ("draft", "chat")
AI_RUN_MODES = ("ai", "library_only", "fake")
AI_RUN_STATUSES = ("running", "done", "failed", "refused", "interrupted")


class AiRun(Base):
    """One assistant request and its result: also the AI usage log (decisions.md D23).

    ``base_plan`` is the draft the suggestions were made against; with the
    ``decisions`` already taken it tells which changes still apply (D26).
    Tenant-scoped (row-level security, migration 0003).
    """

    __tablename__ = "ai_runs"
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 (SQLAlchemy reads it as-is)
    __table_args__ = (
        CheckConstraint(_in("kind", AI_RUN_KINDS), name="kind"),
        CheckConstraint(_in("mode", AI_RUN_MODES), name="mode"),
        CheckConstraint(_in("status", AI_RUN_STATUSES), name="status"),
        Index(None, "org_id", "created_at"),
        Index(None, "interview_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = _org_fk(index=False)
    interview_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("interviews.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'running'"))
    stage: Mapped[str | None] = mapped_column(Text)
    """Progress shown while running, e.g. "Choosing competencies"."""
    model_requested: Mapped[str | None] = mapped_column(Text)
    model_served: Mapped[str | None] = mapped_column(Text)
    """Differs from the requested model when the refusal fallback answered."""
    prompt_version: Mapped[str | None] = mapped_column(Text)
    effort: Mapped[str | None] = mapped_column(Text)
    message: Mapped[str | None] = mapped_column(Text)
    """The recruiter's chat message."""
    base_plan: Mapped[dict[str, Any] | None]
    base_revision: Mapped[int | None] = mapped_column(Integer)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    """Changes, notes, the chat reply and the job description analysis."""
    decisions: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    """``[{change_id, status, by, at}]`` in the order they were taken."""
    input_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    cache_read_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    cache_write_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    request_id: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = _created_at()
    finished_at: Mapped[dt.datetime | None]
