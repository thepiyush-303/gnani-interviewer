"""candidate entry: links, requests, sessions, public link, draft notice v1 (Phase 2)

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-19

decisions.md Q18. Added by hand besides the tables:
* row-level security on the three new tenant tables (ADR 0004)
* two SECURITY DEFINER lookups, for candidates who have no account:
  - ``app_find_candidate_invite(token_hash)``: a candidate link, by its token.
  - ``app_find_public_interview(slug)``: an interview, by its public link id.
  Possession of the token or link is the permission. Both return only ids, and the
  API then works inside a tenant transaction for that company.
* the platform's draft notice, version 1 (D38). ``notice_versions`` is immutable,
  so the text lives here, frozen; a reviewed text will be a new version.
"""

import hashlib
import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())
NEW_TENANT_TABLES = ("candidate_invites", "candidate_requests", "interview_sessions")

# Placeholders in {{double braces}} are filled in when the page is shown.
NOTICE_V1_BODY = """\
## Who is interviewing you

Your interviewer is an AI, not a person. It asks the questions {{company}} chose for the \
{{role}} role, by voice in your browser, in about {{duration}} minutes. A person at \
{{company}} makes the hiring decision.

## What we record

We record the audio of the interview and turn it into text, so {{company}} can review what \
you said. We also note basic details about your device and connection, to keep the interview \
running. We don't use your camera. We don't identify you by your voice, and we don't judge \
your emotions, personality or accent.

## How your answers are assessed

After the interview, AI summarises your answers against these skills: {{skills}}. Each \
summary quotes what you said. The AI suggests; a person at {{company}} decides. You can ask \
for a human review.

## Integrity

We note if the interview tab loses focus, and we check answers for signs of outside help. A \
person reviews any flag. A flag never rejects you automatically.

## Your data

{{company}} decides how your data is used, and we process it for them. Recordings and \
transcripts are kept for {{retention_days}} days, then deleted. Our speech, AI and hosting \
providers handle the data only to run the interview.

## Your rights

You can ask {{company}} for a copy of your data, to correct or delete it, and for a human \
review. You can withdraw your consent at any time, as easily as you gave it; the interview \
then stops.

## Prefer another format?

You can ask for a different format, such as a conversation with a person, or for changes such \
as extra time. Asking never counts against you.
"""

NOTICE_V1_ITEMS = [
    {
        "key": "ai_interaction",
        "required": True,
        "label": "I understand my interviewer is an AI, not a person, and that a person at "
        "{{company}} makes the hiring decision.",
    },
    {
        "key": "recording_transcription",
        "required": True,
        "label": "I agree that the audio of this interview is recorded and turned into text, "
        "so {{company}} can review what I said.",
    },
    {
        "key": "ai_assisted_evaluation",
        "required": True,
        "label": "I agree that AI summarises my answers against the skills listed above. It "
        "suggests; a person decides, and I can ask for a human review.",
    },
    {"key": "age_18_plus", "required": True, "label": "I confirm I am 18 or older."},
    {
        "key": "service_improvement",
        "required": False,
        "label": "Optional: allow anonymised use of my interview to improve question and "
        "scoring quality. Saying no changes nothing.",
    },
]


def _notice_sha256(body: str, items: list[dict[str, object]]) -> str:
    payload = json.dumps({"body_md": body, "items": items}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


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


def upgrade() -> None:
    # --- interviews: link rules and the public link (D37, D41)
    op.add_column(
        "interviews",
        sa.Column("link_rules", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
    )
    op.add_column("interviews", sa.Column("public_slug", sa.Text(), nullable=True))
    op.add_column(
        "interviews",
        sa.Column(
            "public_link_open", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.create_unique_constraint(op.f("uq_interviews_public_slug"), "interviews", ["public_slug"])

    # --- notice_versions: draft or reviewed wording (D38)
    op.add_column(
        "notice_versions",
        sa.Column("legal_review", sa.Text(), server_default=sa.text("'draft'"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_notice_versions_legal_review"),
        "notice_versions",
        "legal_review IN ('draft', 'reviewed')",
    )

    # --- candidate_invites
    op.create_table(
        "candidate_invites",
        _uuid_pk(),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("interview_id", sa.UUID(), nullable=False),
        sa.Column("candidate_id", sa.UUID(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("token_enc", sa.LargeBinary(), nullable=False),
        _ts("expires_at", nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("resume_hours", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("created_ip", postgresql.INET(), nullable=True),
        _ts("created_at", nullable=False, default_now=True),
        _ts("email_sent_at"),
        _ts("opened_at"),
        _ts("consented_at"),
        sa.Column("interview_version_id", sa.UUID(), nullable=True),
        sa.Column("preflight", JSONB, nullable=True),
        _ts("preflight_at"),
        sa.Column("prefs", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        _ts("started_at"),
        _ts("revoked_at"),
        sa.CheckConstraint(
            "source IN ('recruiter', 'public')", name=op.f("ck_candidate_invites_source")
        ),
        sa.ForeignKeyConstraint(
            ["interview_id"],
            ["interviews.id"],
            name=op.f("fk_candidate_invites_interview_id_interviews"),
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            ["candidates.id"],
            name=op.f("fk_candidate_invites_candidate_id_candidates"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_candidate_invites_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["interview_version_id"],
            ["interview_versions.id"],
            name=op.f("fk_candidate_invites_interview_version_id_interview_versions"),
        ),
        _org_fk("candidate_invites"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_candidate_invites")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_candidate_invites_token_hash")),
    )
    op.create_index(op.f("ix_candidate_invites_org_id"), "candidate_invites", ["org_id"])
    op.create_index(
        op.f("ix_candidate_invites_candidate_id"), "candidate_invites", ["candidate_id"]
    )
    op.create_index(
        op.f("ix_candidate_invites_interview_id_created_at"),
        "candidate_invites",
        ["interview_id", "created_at"],
    )
    op.create_foreign_key(
        op.f("fk_consents_invite_id_candidate_invites"),
        "consents",
        "candidate_invites",
        ["invite_id"],
        ["id"],
    )

    # --- candidate_requests (D43, D44)
    op.create_table(
        "candidate_requests",
        _uuid_pk(),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("invite_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("options", JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("note_enc", sa.LargeBinary(), nullable=True),
        sa.Column("status", sa.Text(), server_default=sa.text("'open'"), nullable=False),
        sa.Column("decided_by", sa.UUID(), nullable=True),
        _ts("decided_at"),
        _ts("created_at", nullable=False, default_now=True),
        sa.CheckConstraint(
            "kind IN ('other_format', 'accommodation', 'under_18')",
            name=op.f("ck_candidate_requests_kind"),
        ),
        sa.CheckConstraint(
            "status IN ('open', 'approved', 'declined')",
            name=op.f("ck_candidate_requests_status"),
        ),
        sa.ForeignKeyConstraint(
            ["invite_id"],
            ["candidate_invites.id"],
            name=op.f("fk_candidate_requests_invite_id_candidate_invites"),
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"],
            ["users.id"],
            name=op.f("fk_candidate_requests_decided_by_users"),
            ondelete="SET NULL",
        ),
        _org_fk("candidate_requests"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_candidate_requests")),
    )
    op.create_index(op.f("ix_candidate_requests_org_id"), "candidate_requests", ["org_id"])
    op.create_index(op.f("ix_candidate_requests_invite_id"), "candidate_requests", ["invite_id"])

    # --- interview_sessions (the consent gate's output)
    op.create_table(
        "interview_sessions",
        _uuid_pk(),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("invite_id", sa.UUID(), nullable=False),
        sa.Column("interview_version_id", sa.UUID(), nullable=False),
        sa.Column("consent_id", sa.UUID(), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'created'"), nullable=False),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        _ts("created_at", nullable=False, default_now=True),
        sa.CheckConstraint("status IN ('created')", name=op.f("ck_interview_sessions_status")),
        sa.ForeignKeyConstraint(
            ["invite_id"],
            ["candidate_invites.id"],
            name=op.f("fk_interview_sessions_invite_id_candidate_invites"),
        ),
        sa.ForeignKeyConstraint(
            ["interview_version_id"],
            ["interview_versions.id"],
            name=op.f("fk_interview_sessions_interview_version_id_interview_versions"),
        ),
        sa.ForeignKeyConstraint(
            ["consent_id"],
            ["consents.id"],
            name=op.f("fk_interview_sessions_consent_id_consents"),
        ),
        _org_fk("interview_sessions"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_interview_sessions")),
        sa.UniqueConstraint(
            "invite_id", "attempt_no", name=op.f("uq_interview_sessions_invite_id_attempt_no")
        ),
    )
    op.create_index(op.f("ix_interview_sessions_org_id"), "interview_sessions", ["org_id"])

    for table in NEW_TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (org_id = app_current_org()) WITH CHECK (org_id = app_current_org())"
        )

    # --- cross-org lookups for candidates (see module docstring)
    op.execute(
        """
        CREATE FUNCTION app_find_candidate_invite(p_token_hash bytea)
        RETURNS TABLE (id uuid, org_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
          SELECT i.id, i.org_id FROM candidate_invites i WHERE i.token_hash = p_token_hash
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION app_find_public_interview(p_slug text)
        RETURNS TABLE (id uuid, org_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
          SELECT i.id, i.org_id FROM interviews i WHERE i.public_slug = p_slug
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app_find_candidate_invite(bytea) FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION app_find_public_interview(text) FROM PUBLIC")

    # --- the platform's draft notice, version 1 (D38)
    notices = sa.table(
        "notice_versions",
        sa.column("org_id", sa.UUID()),
        sa.column("consent_profile", sa.Text()),
        sa.column("locale", sa.Text()),
        sa.column("version", sa.Integer()),
        sa.column("body_md", sa.Text()),
        sa.column("sha256", sa.Text()),
        sa.column("items", JSONB),
        sa.column("legal_review", sa.Text()),
    )
    op.bulk_insert(
        notices,
        [
            {
                "org_id": None,
                "consent_profile": "india_default@1",
                "locale": "en-IN",
                "version": 1,
                "body_md": NOTICE_V1_BODY,
                "sha256": _notice_sha256(NOTICE_V1_BODY, NOTICE_V1_ITEMS),
                "items": NOTICE_V1_ITEMS,
                "legal_review": "draft",
            }
        ],
    )


def downgrade() -> None:
    # notice_versions is append-only (a trigger blocks DELETE), so the seeded notice is
    # removed with the trigger briefly disabled. Only the owner role can do this.
    op.execute("ALTER TABLE notice_versions DISABLE TRIGGER notice_versions_no_update_delete")
    op.execute(
        "DELETE FROM notice_versions WHERE org_id IS NULL AND consent_profile = 'india_default@1' "
        "AND locale = 'en-IN' AND version = 1"
    )
    op.execute("ALTER TABLE notice_versions ENABLE TRIGGER notice_versions_no_update_delete")
    op.execute("DROP FUNCTION app_find_public_interview(text)")
    op.execute("DROP FUNCTION app_find_candidate_invite(bytea)")
    op.drop_constraint(
        op.f("fk_consents_invite_id_candidate_invites"), "consents", type_="foreignkey"
    )
    for table in ("interview_sessions", "candidate_requests", "candidate_invites"):
        op.drop_table(table)
    op.drop_constraint(op.f("ck_notice_versions_legal_review"), "notice_versions", type_="check")
    op.drop_column("notice_versions", "legal_review")
    op.drop_constraint(op.f("uq_interviews_public_slug"), "interviews", type_="unique")
    for column in ("public_link_open", "public_slug", "link_rules"):
        op.drop_column("interviews", column)
