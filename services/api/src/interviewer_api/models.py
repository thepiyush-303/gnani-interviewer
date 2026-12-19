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


class InterviewVersion(Base):
    """A published, frozen plan. Immutable (trigger); sessions pin to one of these."""

    __tablename__ = "interview_versions"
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
    invite_id: Mapped[uuid.UUID | None]  # foreign key added with the invites table (Phase 2)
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
)
APPEND_ONLY_TABLES = ("audit_logs", "consents")
IMMUTABLE_TABLES = ("interview_versions", "notice_versions")
