"""AI assistant runs: suggestions, decisions and the AI usage log (Phase 1b)

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-19

decisions.md Q16. ``ai_runs`` is tenant-scoped (row-level security, ADR 0004).
It is not append-only: a run's status, progress and decisions change while it is
used. The app never deletes runs; they go when their interview or company does.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def _int(name: str) -> sa.Column[object]:
    return sa.Column(name, sa.Integer(), server_default=sa.text("0"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "ai_runs",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("interview_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'running'"), nullable=False),
        sa.Column("stage", sa.Text(), nullable=True),
        sa.Column("model_requested", sa.Text(), nullable=True),
        sa.Column("model_served", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("effort", sa.Text(), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("base_plan", JSONB, nullable=True),
        sa.Column("base_revision", sa.Integer(), nullable=True),
        sa.Column("result", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("decisions", JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False),
        _int("input_tokens"),
        _int("output_tokens"),
        _int("cache_read_tokens"),
        _int("cache_write_tokens"),
        sa.Column("request_id", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('draft', 'chat')", name=op.f("ck_ai_runs_kind")),
        sa.CheckConstraint("mode IN ('ai', 'library_only', 'fake')", name=op.f("ck_ai_runs_mode")),
        sa.CheckConstraint(
            "status IN ('running', 'done', 'failed', 'refused', 'interrupted')",
            name=op.f("ck_ai_runs_status"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.id"],
            name=op.f("fk_ai_runs_org_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["interview_id"],
            ["interviews.id"],
            name=op.f("fk_ai_runs_interview_id_interviews"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_ai_runs_user_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_runs")),
    )
    op.create_index(op.f("ix_ai_runs_org_id_created_at"), "ai_runs", ["org_id", "created_at"])
    op.create_index(
        op.f("ix_ai_runs_interview_id_created_at"), "ai_runs", ["interview_id", "created_at"]
    )
    op.execute("ALTER TABLE ai_runs ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON ai_runs "
        "USING (org_id = app_current_org()) WITH CHECK (org_id = app_current_org())"
    )


def downgrade() -> None:
    op.drop_table("ai_runs")
