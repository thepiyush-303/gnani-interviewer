"""recruiter setup: login, sessions, team invites, outbox, interview drafts (Phase 1a)

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-19

decisions.md Q15. Added by hand besides the tables:
* row-level security on ``team_invites`` (ADR 0004)
* two SECURITY DEFINER lookups that must see across organisations:
  - ``app_user_memberships(user)``: which companies a person belongs to (login,
    company switcher). Row-level security would show only the current company.
  - ``app_find_team_invite(token_hash)``: an invite, by its token, for someone
    who is not a member yet. Possession of the token is the permission.
  Both run as the owner role, which owns the tables (row-level security is not
  forced, so the owner bypasses it). EXECUTE is revoked from PUBLIC; the runtime
  role gets it from ``grant_runtime_privileges`` after every migration.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def _ts(name: str, *, nullable: bool = False, default_now: bool = False) -> sa.Column[object]:
    return sa.Column(
        name,
        sa.TIMESTAMP(timezone=True),
        server_default=sa.text("now()") if default_now else None,
        nullable=nullable,
    )


def upgrade() -> None:
    # --- interviews: draft editing and details (T6, D9, D10)
    op.add_column("interviews", sa.Column("department", sa.Text(), nullable=True))
    op.add_column("interviews", sa.Column("job_description", sa.Text(), nullable=True))
    op.add_column(
        "interviews",
        sa.Column("draft_revision", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column("interviews", sa.Column("draft_sha256", sa.Text(), nullable=True))
    op.add_column("interviews", sa.Column("updated_by", sa.UUID(), nullable=True))
    op.add_column("interviews", _ts("closed_at", nullable=True))
    op.create_foreign_key(
        op.f("fk_interviews_updated_by_users"), "interviews", "users", ["updated_by"], ["id"]
    )

    # --- interview_versions: frozen alongside the plan (D8)
    op.add_column("interview_versions", sa.Column("job_description", sa.Text(), nullable=True))
    op.add_column(
        "interview_versions",
        sa.Column(
            "acknowledged_warnings", JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
    )

    # --- team_invites (T5): tenant-scoped
    op.create_table(
        "team_invites",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("invited_by", sa.UUID(), nullable=True),
        _ts("created_at", default_now=True),
        _ts("expires_at"),
        _ts("accepted_at", nullable=True),
        sa.Column("accepted_by", sa.UUID(), nullable=True),
        _ts("revoked_at", nullable=True),
        sa.CheckConstraint(
            "role IN ('admin', 'recruiter', 'hiring_manager', 'viewer')",
            name=op.f("ck_team_invites_role"),
        ),
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_team_invites_email_lowercase")),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.id"],
            name=op.f("fk_team_invites_org_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by"],
            ["users.id"],
            name=op.f("fk_team_invites_invited_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["accepted_by"],
            ["users.id"],
            name=op.f("fk_team_invites_accepted_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_team_invites")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_team_invites_token_hash")),
    )
    op.create_index(op.f("ix_team_invites_org_id"), "team_invites", ["org_id"])
    op.execute("ALTER TABLE team_invites ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON team_invites "
        "USING (org_id = app_current_org()) WITH CHECK (org_id = app_current_org())"
    )

    # --- login_tokens (D2, D11, T4): platform-level
    op.create_table(
        "login_tokens",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("next_path", sa.Text(), nullable=True),
        sa.Column("requested_ip", postgresql.INET(), nullable=True),
        _ts("created_at", default_now=True),
        _ts("expires_at"),
        _ts("used_at", nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_login_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_login_tokens_token_hash")),
    )
    op.create_index(
        op.f("ix_login_tokens_email_created_at"), "login_tokens", ["email", "created_at"]
    )
    op.create_index(
        op.f("ix_login_tokens_requested_ip_created_at"),
        "login_tokens",
        ["requested_ip", "created_at"],
    )

    # --- user_sessions (T1, D11): platform-level
    op.create_table(
        "user_sessions",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("active_org_id", sa.UUID(), nullable=True),
        sa.Column("is_demo", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        _ts("created_at", default_now=True),
        _ts("last_seen_at", default_now=True),
        _ts("revoked_at", nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["active_org_id"],
            ["organizations.id"],
            name=op.f("fk_user_sessions_active_org_id_organizations"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_user_sessions_token_hash")),
    )
    op.create_index(op.f("ix_user_sessions_user_id"), "user_sessions", ["user_id"])

    # --- email_outbox (T3): platform-level
    op.create_table(
        "email_outbox",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("to_email", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        _ts("created_at", default_now=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_email_outbox")),
    )
    op.create_index(op.f("ix_email_outbox_created_at"), "email_outbox", ["created_at"])

    # --- cross-org lookups (see module docstring)
    op.execute(
        """
        CREATE FUNCTION app_user_memberships(p_user_id uuid)
        RETURNS TABLE (org_id uuid, org_name text, org_slug text, role text)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
          SELECT o.id, o.name, o.slug, m.role
          FROM memberships m JOIN organizations o ON o.id = m.org_id
          WHERE m.user_id = p_user_id
          ORDER BY o.name, o.id
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION app_find_team_invite(p_token_hash bytea)
        RETURNS TABLE (
          id uuid, org_id uuid, org_name text, email text, role text,
          expires_at timestamptz, accepted_at timestamptz, revoked_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
          SELECT i.id, i.org_id, o.name, i.email, i.role, i.expires_at, i.accepted_at,
                 i.revoked_at
          FROM team_invites i JOIN organizations o ON o.id = i.org_id
          WHERE i.token_hash = p_token_hash
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app_user_memberships(uuid) FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION app_find_team_invite(bytea) FROM PUBLIC")


def downgrade() -> None:
    op.execute("DROP FUNCTION app_find_team_invite(bytea)")
    op.execute("DROP FUNCTION app_user_memberships(uuid)")
    for table in ("email_outbox", "user_sessions", "login_tokens", "team_invites"):
        op.drop_table(table)
    op.drop_column("interview_versions", "acknowledged_warnings")
    op.drop_column("interview_versions", "job_description")
    op.drop_constraint(op.f("fk_interviews_updated_by_users"), "interviews", type_="foreignkey")
    for column in (
        "closed_at",
        "updated_by",
        "draft_sha256",
        "draft_revision",
        "job_description",
        "department",
    ):
        op.drop_column("interviews", column)
