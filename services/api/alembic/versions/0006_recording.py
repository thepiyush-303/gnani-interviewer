"""recording pieces, content deletion, clean-up lookups (Phase 3b)

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-20

decisions.md Q20. Added by hand besides the table:
* row-level security on ``recording_segments`` (ADR 0004)
* two SECURITY DEFINER functions for the API's housekeeping, which works across companies:
  - ``app_stale_live_sessions(seen_before)``: live attempts whose voice worker went quiet
    (crashed or killed), so they can be marked interrupted.
  - ``app_sessions_due_for_deletion(now)``: attempts whose recording or transcript is past
    the company's retention period (``organizations.settings.retention``, 180 days when
    unset). Both return only ids and flags.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "interview_sessions",
        sa.Column("recording", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "interview_sessions",
        sa.Column("recording_deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column(
        "interview_sessions",
        sa.Column("transcript_deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )

    # --- the recording, in 30-second pieces (idea.md CONV-15, D55)
    op.create_table(
        "recording_segments",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("segment_no", sa.Integer(), nullable=False),
        sa.Column("start_ms", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.id"],
            name=op.f("fk_recording_segments_org_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["interview_sessions.id"],
            name=op.f("fk_recording_segments_session_id_interview_sessions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recording_segments")),
        sa.UniqueConstraint(
            "session_id", "segment_no", name=op.f("uq_recording_segments_session_id_segment_no")
        ),
    )
    op.create_index(op.f("ix_recording_segments_org_id"), "recording_segments", ["org_id"])

    op.execute("ALTER TABLE recording_segments ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON recording_segments "
        "USING (org_id = app_current_org()) WITH CHECK (org_id = app_current_org())"
    )

    # --- housekeeping lookups (see docstring)
    op.execute(
        """
        CREATE FUNCTION app_stale_live_sessions(p_seen_before timestamptz)
        RETURNS TABLE (id uuid, org_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
          SELECT s.id, s.org_id FROM interview_sessions s
          WHERE s.status = 'live'
            AND coalesce(s.agent_seen_at, s.live_at, s.created_at) < p_seen_before
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION app_sessions_due_for_deletion(p_now timestamptz)
        RETURNS TABLE (id uuid, org_id uuid, recording_due boolean, transcript_due boolean)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
          SELECT s.id, s.org_id, d.recording_due, d.transcript_due
          FROM interview_sessions s
          JOIN organizations o ON o.id = s.org_id
          CROSS JOIN LATERAL (
            SELECT
              s.recording_deleted_at IS NULL
                AND coalesce(s.ended_at, s.created_at) < p_now - make_interval(
                  days => coalesce((o.settings -> 'retention' ->> 'recordings_days')::int, 180)
                ) AS recording_due,
              s.transcript_deleted_at IS NULL
                AND coalesce(s.ended_at, s.created_at) < p_now - make_interval(
                  days => coalesce((o.settings -> 'retention' ->> 'transcripts_days')::int, 180)
                ) AS transcript_due
          ) d
          WHERE s.status NOT IN ('created', 'live') AND (d.recording_due OR d.transcript_due)
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION app_stale_live_sessions(timestamp with time zone) FROM PUBLIC"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION app_sessions_due_for_deletion(timestamp with time zone) FROM PUBLIC"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION app_sessions_due_for_deletion(timestamp with time zone)")
    op.execute("DROP FUNCTION app_stale_live_sessions(timestamp with time zone)")
    op.drop_table("recording_segments")
    for column in ("transcript_deleted_at", "recording_deleted_at", "recording"):
        op.drop_column("interview_sessions", column)
