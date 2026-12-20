"""camera and screen recording, evaluations, reviews (demo track)

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-20

decisions.md Q23. Row-level security on every new table (ADR 0004), added by hand.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import SchemaItem

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("media_chunks", "session_evaluations", "session_reviews", "score_overrides")


def _id() -> sa.Column:
    return sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _org(table: str) -> list[SchemaItem]:
    return [
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.id"],
            name=op.f(f"fk_{table}_org_id_organizations"),
            ondelete="CASCADE",
        ),
    ]


def _session(table: str) -> list[SchemaItem]:
    return [
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["interview_sessions.id"],
            name=op.f(f"fk_{table}_session_id_interview_sessions"),
            ondelete="CASCADE",
        ),
    ]


def _user(table: str, column: str, *, nullable: bool = True) -> list[SchemaItem]:
    return [
        sa.Column(column, sa.UUID(), nullable=nullable),
        sa.ForeignKeyConstraint([column], ["users.id"], name=op.f(f"fk_{table}_{column}_users")),
    ]


def _created() -> sa.Column:
    return sa.Column(
        "created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "media_chunks",
        _id(),
        *_org("media_chunks"),
        *_session("media_chunks"),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("take", sa.Integer(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        _created(),
        sa.CheckConstraint("kind IN ('camera', 'screen')", name=op.f("ck_media_chunks_kind")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_chunks")),
        sa.UniqueConstraint(
            "session_id",
            "kind",
            "take",
            "seq",
            name=op.f("uq_media_chunks_session_id_kind_take_seq"),
        ),
    )
    op.create_index(op.f("ix_media_chunks_org_id"), "media_chunks", ["org_id"])
    op.create_index(op.f("ix_media_chunks_session_id"), "media_chunks", ["session_id"])

    op.create_table(
        "session_evaluations",
        _id(),
        *_org("session_evaluations"),
        *_session("session_evaluations"),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("evaluator", sa.Text(), nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        *_user("session_evaluations", "created_by"),
        _created(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_session_evaluations")),
        sa.UniqueConstraint(
            "session_id", "version", name=op.f("uq_session_evaluations_session_id_version")
        ),
    )
    op.create_index(op.f("ix_session_evaluations_org_id"), "session_evaluations", ["org_id"])
    op.create_index(
        op.f("ix_session_evaluations_session_id"), "session_evaluations", ["session_id"]
    )

    op.create_table(
        "session_reviews",
        _id(),
        *_org("session_reviews"),
        *_session("session_reviews"),
        sa.Column("decision", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        *_user("session_reviews", "decided_by"),
        sa.Column("decided_at", sa.TIMESTAMP(timezone=True), nullable=True),
        *_user("session_reviews", "integrity_ack_by"),
        sa.Column("integrity_ack_at", sa.TIMESTAMP(timezone=True), nullable=True),
        _created(),
        sa.CheckConstraint(
            "decision IN ('advance', 'hold', 'reject')", name=op.f("ck_session_reviews_decision")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_session_reviews")),
        sa.UniqueConstraint("session_id", name=op.f("uq_session_reviews_session_id")),
    )
    op.create_index(op.f("ix_session_reviews_org_id"), "session_reviews", ["org_id"])

    op.create_table(
        "score_overrides",
        _id(),
        *_org("score_overrides"),
        *_session("score_overrides"),
        sa.Column("evaluation_version", sa.Integer(), nullable=False),
        sa.Column("competency_id", sa.Text(), nullable=False),
        sa.Column("ai_score", sa.Integer(), nullable=True),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        *_user("score_overrides", "created_by", nullable=False),
        _created(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_score_overrides")),
    )
    op.create_index(op.f("ix_score_overrides_org_id"), "score_overrides", ["org_id"])
    op.create_index(op.f("ix_score_overrides_session_id"), "score_overrides", ["session_id"])

    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (org_id = app_current_org()) WITH CHECK (org_id = app_current_org())"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
