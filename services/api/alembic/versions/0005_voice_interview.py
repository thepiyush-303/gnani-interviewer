"""voice interview: live sessions, transcript, turn timings, events (Phase 3a)

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-19

decisions.md Q19. Added by hand besides the tables:
* row-level security on the three new tenant tables (ADR 0004)
* two SECURITY DEFINER functions for the voice worker and the live-interview limit:
  - ``app_find_interview_session(id)``: a session's company, so the API can open a
    tenant transaction for the voice worker (which has no account).
  - ``app_count_live_sessions(seen_after)``: how many interviews are live across all
    companies (the simple slot counter, idea.md SCALE-03). Returns only a number.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())
NEW_TENANT_TABLES = ("session_utterances", "session_turns", "session_events")
OLD_STATUSES = "status IN ('created')"
NEW_STATUSES = (
    "status IN ('created', 'live', 'completed', 'ended_by_candidate', 'interrupted', 'failed')"
)


def _ts(name: str, *, nullable: bool = True, default_now: bool = False) -> sa.Column[object]:
    return sa.Column(
        name,
        sa.TIMESTAMP(timezone=True),
        server_default=sa.text("now()") if default_now else None,
        nullable=nullable,
    )


def _uuid_pk() -> sa.Column[object]:
    return sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _org_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["org_id"],
        ["organizations.id"],
        name=op.f(f"fk_{table}_org_id_organizations"),
        ondelete="CASCADE",
    )


def _session_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["session_id"],
        ["interview_sessions.id"],
        name=op.f(f"fk_{table}_session_id_interview_sessions"),
        ondelete="CASCADE",
    )


def upgrade() -> None:
    # --- interview_sessions: the live states and the voice room
    op.drop_constraint(op.f("ck_interview_sessions_status"), "interview_sessions", type_="check")
    op.create_check_constraint(
        op.f("ck_interview_sessions_status"), "interview_sessions", NEW_STATUSES
    )
    op.add_column("interview_sessions", sa.Column("room_name", sa.Text(), nullable=True))
    op.add_column("interview_sessions", _ts("dispatched_at"))
    op.add_column("interview_sessions", _ts("live_at"))
    op.add_column("interview_sessions", _ts("agent_seen_at"))
    op.add_column("interview_sessions", _ts("ended_at"))
    op.add_column("interview_sessions", sa.Column("end_reason", sa.Text(), nullable=True))
    op.add_column("interview_sessions", sa.Column("clock_ms", sa.Integer(), nullable=True))
    op.add_column(
        "interview_sessions",
        sa.Column("speech", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
    )
    op.add_column(
        "interview_sessions",
        sa.Column("latency", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
    )
    op.create_unique_constraint(
        op.f("uq_interview_sessions_room_name"), "interview_sessions", ["room_name"]
    )
    op.create_index(op.f("ix_interview_sessions_status"), "interview_sessions", ["status"])

    # --- the transcript (CONV-16)
    op.create_table(
        "session_utterances",
        _uuid_pk(),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("speaker", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("question_id", sa.Text(), nullable=True),
        sa.Column("text_enc", sa.LargeBinary(), nullable=False),
        sa.Column("interrupted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("started_ms", sa.Integer(), nullable=True),
        sa.Column("ended_ms", sa.Integer(), nullable=True),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("source", sa.Text(), server_default=sa.text("'realtime'"), nullable=False),
        _ts("created_at", nullable=False, default_now=True),
        sa.CheckConstraint(
            "speaker IN ('agent', 'candidate')", name=op.f("ck_session_utterances_speaker")
        ),
        sa.CheckConstraint(
            "kind IN ('intro', 'question', 'repeat', 'closing', 'reply', 'answer')",
            name=op.f("ck_session_utterances_kind"),
        ),
        sa.CheckConstraint(
            "source IN ('realtime', 'batch')", name=op.f("ck_session_utterances_source")
        ),
        _org_fk("session_utterances"),
        _session_fk("session_utterances"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_session_utterances")),
        sa.UniqueConstraint("session_id", "seq", name=op.f("uq_session_utterances_session_id_seq")),
    )
    op.create_index(op.f("ix_session_utterances_org_id"), "session_utterances", ["org_id"])

    # --- per-turn timings (OBS-01)
    op.create_table(
        "session_turns",
        _uuid_pk(),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("end_of_turn_ms", sa.Integer(), nullable=True),
        sa.Column("transcription_ms", sa.Integer(), nullable=True),
        sa.Column("reply_ms", sa.Integer(), nullable=True),
        sa.Column("tts_first_audio_ms", sa.Integer(), nullable=True),
        sa.Column("voice_to_voice_ms", sa.Integer(), nullable=True),
        _ts("created_at", nullable=False, default_now=True),
        _org_fk("session_turns"),
        _session_fk("session_turns"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_session_turns")),
        sa.UniqueConstraint(
            "session_id", "turn_no", name=op.f("uq_session_turns_session_id_turn_no")
        ),
    )
    op.create_index(op.f("ix_session_turns_org_id"), "session_turns", ["org_id"])

    # --- what happened during the interview
    op.create_table(
        "session_events",
        _uuid_pk(),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("payload", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("clock_ms", sa.Integer(), nullable=True),
        _ts("created_at", nullable=False, default_now=True),
        _org_fk("session_events"),
        _session_fk("session_events"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_session_events")),
    )
    op.create_index(op.f("ix_session_events_org_id"), "session_events", ["org_id"])
    op.create_index(op.f("ix_session_events_session_id"), "session_events", ["session_id"])

    for table in NEW_TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (org_id = app_current_org()) WITH CHECK (org_id = app_current_org())"
        )

    # --- functions for the voice worker and the live-interview limit (see docstring)
    op.execute(
        """
        CREATE FUNCTION app_find_interview_session(p_id uuid)
        RETURNS TABLE (id uuid, org_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
          SELECT s.id, s.org_id FROM interview_sessions s WHERE s.id = p_id
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION app_count_live_sessions(p_seen_after timestamptz)
        RETURNS integer
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
          SELECT count(*)::integer FROM interview_sessions s
          WHERE (s.status = 'live' AND s.agent_seen_at > p_seen_after)
             OR (s.status = 'created' AND s.dispatched_at > p_seen_after)
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app_find_interview_session(uuid) FROM PUBLIC")
    op.execute(
        "REVOKE ALL ON FUNCTION app_count_live_sessions(timestamp with time zone) FROM PUBLIC"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION app_count_live_sessions(timestamp with time zone)")
    op.execute("DROP FUNCTION app_find_interview_session(uuid)")
    op.drop_table("session_events")
    op.drop_table("session_turns")
    op.drop_table("session_utterances")
    op.drop_index(op.f("ix_interview_sessions_status"), table_name="interview_sessions")
    op.drop_constraint(
        op.f("uq_interview_sessions_room_name"), "interview_sessions", type_="unique"
    )
    for column in (
        "latency",
        "speech",
        "clock_ms",
        "end_reason",
        "ended_at",
        "agent_seen_at",
        "live_at",
        "dispatched_at",
        "room_name",
    ):
        op.drop_column("interview_sessions", column)
    op.drop_constraint(op.f("ck_interview_sessions_status"), "interview_sessions", type_="check")
    op.create_check_constraint(
        op.f("ck_interview_sessions_status"), "interview_sessions", OLD_STATUSES
    )
