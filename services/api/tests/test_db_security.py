"""Tenant isolation (ADR 0004) and append-only tables (ADR 0006), tested at the database."""

from __future__ import annotations

import uuid

import psycopg
import pytest
from psycopg import errors
from tests.conftest import Db, app_tx, owner_conn


def seed_org(conn: psycopg.Connection, label: str) -> uuid.UUID:
    org = uuid.uuid4()
    conn.execute(
        "INSERT INTO organizations (id, name, slug) VALUES (%s, %s, %s)",
        (org, f"Org {label}", f"{label}-{org.hex[:8]}"),
    )
    interview = conn.execute(
        "INSERT INTO interviews (org_id, title, role_family, level) VALUES (%s, %s, %s, %s) "
        "RETURNING id",
        (org, f"Role at {label}", "software_engineering", "sde2"),
    ).fetchone()
    assert interview is not None
    conn.execute(
        "INSERT INTO ai_runs (org_id, interview_id, kind, mode) VALUES (%s, %s, 'draft', 'fake')",
        (org, interview[0]),
    )
    candidate = conn.execute(
        "INSERT INTO candidates (org_id, email_enc, email_bidx) VALUES (%s, %s, %s) RETURNING id",
        (org, b"\x01enc", uuid.uuid4().bytes),
    ).fetchone()
    assert candidate is not None
    invite = conn.execute(
        "INSERT INTO candidate_invites (org_id, interview_id, candidate_id, source, token_hash, "
        "token_enc, expires_at, max_attempts, resume_hours) "
        "VALUES (%s, %s, %s, 'recruiter', %s, %s, now() + interval '1 day', 1, 24) RETURNING id",
        (org, interview[0], candidate[0], uuid.uuid4().bytes, b"\x01enc"),
    ).fetchone()
    assert invite is not None
    conn.execute(
        "INSERT INTO candidate_requests (org_id, invite_id, kind) VALUES (%s, %s, 'other_format')",
        (org, invite[0]),
    )
    conn.execute(
        "UPDATE interviews SET public_slug = %s WHERE id = %s", (f"slug-{org.hex}", interview[0])
    )
    # A live interview attempt with a transcript line, a turn and an event (migration 0005).
    version = conn.execute(
        "INSERT INTO interview_versions (org_id, interview_id, version_no, plan, "
        "plan_schema_version, plan_sha256) VALUES (%s, %s, 99, '{}'::jsonb, 1, %s) RETURNING id",
        (org, interview[0], org.hex),
    ).fetchone()
    grant = conn.execute(
        "INSERT INTO consents (org_id, candidate_id, invite_id, kind, notice_version_id, items, "
        "method, locale) SELECT %s, %s, %s, 'grant', id, '[]'::jsonb, 'checkbox', 'en-IN' "
        "FROM notice_versions LIMIT 1 RETURNING id",
        (org, candidate[0], invite[0]),
    ).fetchone()
    assert version is not None and grant is not None
    attempt = conn.execute(
        "INSERT INTO interview_sessions (org_id, invite_id, interview_version_id, consent_id, "
        "attempt_no, status, agent_seen_at) VALUES (%s, %s, %s, %s, 1, 'live', now()) "
        "RETURNING id",
        (org, invite[0], version[0], grant[0]),
    ).fetchone()
    assert attempt is not None
    conn.execute(
        "INSERT INTO session_utterances (org_id, session_id, seq, speaker, kind, text_enc) "
        "VALUES (%s, %s, 0, 'agent', 'intro', %s)",
        (org, attempt[0], b"\x01enc"),
    )
    conn.execute(
        "INSERT INTO session_turns (org_id, session_id, turn_no) VALUES (%s, %s, 0)",
        (org, attempt[0]),
    )
    conn.execute(
        "INSERT INTO session_events (org_id, session_id, type) VALUES (%s, %s, 'agent_joined')",
        (org, attempt[0]),
    )
    conn.execute(
        "INSERT INTO recording_segments (org_id, session_id, segment_no, start_ms, duration_ms, "
        "sha256, size_bytes, storage_key) VALUES (%s, %s, 0, 0, 30000, %s, 10, 'k')",
        (org, attempt[0], "0" * 64),
    )
    conn.execute(
        "INSERT INTO audit_logs (org_id, actor_type, action) VALUES (%s, 'system', 'seeded')",
        (org,),
    )
    conn.execute(
        "INSERT INTO team_invites (org_id, email, role, token_hash, expires_at) "
        "VALUES (%s, %s, 'viewer', %s, now() + interval '1 day')",
        (org, f"invitee-{org.hex[:8]}@example.com", uuid.uuid4().bytes),
    )
    return org


@pytest.fixture
def orgs(db: Db) -> tuple[uuid.UUID, uuid.UUID]:
    with owner_conn(db) as conn:
        return seed_org(conn, "a"), seed_org(conn, "b")


TENANT_SELECTS = {
    "organizations": "SELECT id FROM organizations WHERE id = ANY(%s)",
    "interviews": "SELECT org_id FROM interviews WHERE org_id = ANY(%s)",
    "candidates": "SELECT org_id FROM candidates WHERE org_id = ANY(%s)",
    "audit_logs": "SELECT org_id FROM audit_logs WHERE org_id = ANY(%s)",
    "team_invites": "SELECT org_id FROM team_invites WHERE org_id = ANY(%s)",
    "ai_runs": "SELECT org_id FROM ai_runs WHERE org_id = ANY(%s)",
    "candidate_invites": "SELECT org_id FROM candidate_invites WHERE org_id = ANY(%s)",
    "candidate_requests": "SELECT org_id FROM candidate_requests WHERE org_id = ANY(%s)",
    "interview_sessions": "SELECT org_id FROM interview_sessions WHERE org_id = ANY(%s)",
    "session_utterances": "SELECT org_id FROM session_utterances WHERE org_id = ANY(%s)",
    "session_turns": "SELECT org_id FROM session_turns WHERE org_id = ANY(%s)",
    "session_events": "SELECT org_id FROM session_events WHERE org_id = ANY(%s)",
    "recording_segments": "SELECT org_id FROM recording_segments WHERE org_id = ANY(%s)",
}


@pytest.mark.parametrize("table", list(TENANT_SELECTS))
def test_tenant_sees_only_its_own_rows(
    db: Db, orgs: tuple[uuid.UUID, uuid.UUID], table: str
) -> None:
    a, b = orgs
    with app_tx(db, a) as conn:
        rows = conn.execute(TENANT_SELECTS[table], ([a, b],)).fetchall()
    assert rows and {r[0] for r in rows} == {a}


@pytest.mark.parametrize("table", list(TENANT_SELECTS))
def test_no_org_context_sees_nothing(db: Db, orgs: tuple[uuid.UUID, uuid.UUID], table: str) -> None:
    with app_tx(db, None) as conn:
        assert conn.execute(TENANT_SELECTS[table], (list(orgs),)).fetchall() == []


def test_cannot_insert_into_another_org(db: Db, orgs: tuple[uuid.UUID, uuid.UUID]) -> None:
    a, b = orgs
    with app_tx(db, a) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute(
            "INSERT INTO interviews (org_id, title, role_family, level) VALUES (%s, 'x', 'y', 'z')",
            (b,),
        )


def test_cannot_update_another_orgs_rows(db: Db, orgs: tuple[uuid.UUID, uuid.UUID]) -> None:
    a, b = orgs
    with app_tx(db, a) as conn:
        cur = conn.execute("UPDATE interviews SET title = 'hijacked' WHERE org_id = %s", (b,))
        assert cur.rowcount == 0


def test_cannot_move_a_row_to_another_org(db: Db, orgs: tuple[uuid.UUID, uuid.UUID]) -> None:
    a, b = orgs
    with app_tx(db, a) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("UPDATE interviews SET org_id = %s WHERE org_id = %s", (b, a))


def test_platform_notice_readable_but_not_writable(
    db: Db, orgs: tuple[uuid.UUID, uuid.UUID]
) -> None:
    a, _ = orgs
    version = uuid.uuid4().int % 1_000_000
    # Its own profile name: a newer 'india_default@1' would become every later test's notice.
    with owner_conn(db) as conn:
        notice = conn.execute(
            "INSERT INTO notice_versions (org_id, consent_profile, locale, version, body_md, "
            "sha256, items) VALUES (NULL, 'rls_test@1', 'en-IN', %s, 'draft', 'x', '[]') "
            "RETURNING id",
            (version,),
        ).fetchone()
    assert notice is not None
    with app_tx(db, a) as conn:
        visible = conn.execute("SELECT id FROM notice_versions WHERE id = %s", (notice[0],))
        assert visible.fetchone() is not None
    with app_tx(db, a) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute(
            "INSERT INTO notice_versions (org_id, consent_profile, locale, version, body_md, "
            "sha256, items) VALUES (NULL, 'rls_test@1', 'en-IN', %s, 'x', 'x', '[]')",
            (version + 1,),
        )


def test_platform_audit_event_writable_but_not_readable(
    db: Db, orgs: tuple[uuid.UUID, uuid.UUID]
) -> None:
    a, _ = orgs
    marker = f"login.failed.{uuid.uuid4().hex}"
    with psycopg.connect(db.app_dsn) as conn:
        conn.execute("SELECT set_config('app.org_id', %s, true)", (str(a),))
        conn.execute(
            "INSERT INTO audit_logs (org_id, actor_type, action) VALUES (NULL, 'system', %s)",
            (marker,),
        )
        assert (
            conn.execute("SELECT 1 FROM audit_logs WHERE action = %s", (marker,)).fetchall() == []
        )
        conn.commit()
    with owner_conn(db) as conn:
        assert conn.execute("SELECT 1 FROM audit_logs WHERE action = %s", (marker,)).fetchone()


def test_runtime_role_cannot_bypass_rls_or_touch_migrations(db: Db) -> None:
    with app_tx(db, None) as conn:
        row = conn.execute(
            "SELECT rolbypassrls, rolsuper FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
        assert row == (False, False)
    with app_tx(db, None) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("SELECT * FROM alembic_version")


# --- append-only and immutable tables -------------------------------------------------


def _consent_fixture(conn: psycopg.Connection, org: uuid.UUID) -> uuid.UUID:
    cand = conn.execute("SELECT id FROM candidates WHERE org_id = %s", (org,)).fetchone()
    notice = conn.execute(
        "INSERT INTO notice_versions (org_id, consent_profile, locale, version, body_md, sha256, "
        "items) VALUES (%s, 'india_default@1', 'en-IN', 1, 'draft', 'x', '[]') RETURNING id",
        (org,),
    ).fetchone()
    assert cand is not None and notice is not None
    row = conn.execute(
        "INSERT INTO consents (org_id, candidate_id, notice_version_id, kind, items, method, "
        "locale) VALUES (%s, %s, %s, 'grant', '[]', 'checkbox', 'en-IN') RETURNING id",
        (org, cand[0], notice[0]),
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def _version_fixture(conn: psycopg.Connection, org: uuid.UUID) -> uuid.UUID:
    interview = conn.execute("SELECT id FROM interviews WHERE org_id = %s", (org,)).fetchone()
    assert interview is not None
    row = conn.execute(
        "INSERT INTO interview_versions (org_id, interview_id, version_no, plan, "
        "plan_schema_version, plan_sha256) VALUES (%s, %s, 1, '{}', 1, 'x') RETURNING id",
        (org, interview[0]),
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_logs SET action = 'tampered' WHERE org_id = %(org)s",
        "DELETE FROM audit_logs WHERE org_id = %(org)s",
        "UPDATE consents SET kind = 'withdraw' WHERE id = %(consent)s",
        "DELETE FROM consents WHERE id = %(consent)s",
        "UPDATE interview_versions SET plan = '{\"x\": 1}' WHERE id = %(version)s",
        "DELETE FROM interview_versions WHERE id = %(version)s",
        "TRUNCATE audit_logs",
    ],
)
def test_append_only_even_for_the_owner(
    db: Db, orgs: tuple[uuid.UUID, uuid.UUID], statement: str
) -> None:
    a, _ = orgs
    with owner_conn(db) as conn:
        params = {
            "org": a,
            "consent": _consent_fixture(conn, a),
            "version": _version_fixture(conn, a),
        }
        with pytest.raises(errors.RaiseException, match="append-only"):
            conn.execute(statement, params)


def test_runtime_role_has_no_update_rights_on_audit(
    db: Db, orgs: tuple[uuid.UUID, uuid.UUID]
) -> None:
    a, _ = orgs
    with app_tx(db, a) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("UPDATE audit_logs SET action = 'x' WHERE org_id = %s", (a,))


def test_inserts_still_work(db: Db, orgs: tuple[uuid.UUID, uuid.UUID]) -> None:
    a, _ = orgs
    with app_tx(db, a) as conn:
        conn.execute(
            "INSERT INTO audit_logs (org_id, actor_type, action) VALUES (%s, 'user', 'viewed')",
            (a,),
        )
        count = conn.execute("SELECT count(*) FROM audit_logs WHERE org_id = %s", (a,)).fetchone()
        assert count is not None and count[0] == 2


# --- cross-org lookup functions (migration 0002) ------------------------------------


def test_lookup_functions_cross_orgs_only_for_the_runtime_role(
    db: Db, orgs: tuple[uuid.UUID, uuid.UUID]
) -> None:
    a, b = orgs
    user = uuid.uuid4()
    with owner_conn(db) as conn:
        conn.execute(
            "INSERT INTO users (id, email) VALUES (%s, %s)", (user, f"{user.hex}@example.com")
        )
        for org in (a, b):
            conn.execute(
                "INSERT INTO memberships (org_id, user_id, role) VALUES (%s, %s, 'viewer')",
                (org, user),
            )
        token_hash = conn.execute(
            "SELECT token_hash FROM team_invites WHERE org_id = %s", (b,)
        ).fetchone()
        assert token_hash is not None
    # Scoped to org A, plain queries see only A ...
    with app_tx(db, a) as conn:
        plain = conn.execute("SELECT org_id FROM memberships WHERE user_id = %s", (user,))
        assert {r[0] for r in plain} == {a}
        # ... while the lookup lists every company the person belongs to,
        found = conn.execute("SELECT org_id FROM app_user_memberships(%s)", (user,))
        assert {r[0] for r in found} == {a, b}
        # and finds an invite by its token alone.
        invite = conn.execute(
            "SELECT org_id FROM app_find_team_invite(%s)", (token_hash[0],)
        ).fetchone()
        assert invite is not None and invite[0] == b
        # Candidate links and public links are found the same way (migration 0004).
        link = conn.execute(
            "SELECT org_id FROM app_find_candidate_invite("
            "(SELECT token_hash FROM candidate_invites LIMIT 0))"
        ).fetchone()
        assert link is None  # sanity: an unknown token finds nothing
        found = conn.execute(
            "SELECT org_id FROM app_find_public_interview(%s)", (f"slug-{b.hex}",)
        ).fetchone()
        assert found is not None and found[0] == b
        # The voice worker's session lookup and the live-interview count (migration 0005).
        attempt = conn.execute(
            "SELECT id FROM interview_sessions WHERE org_id = ANY(%s)", ([a, b],)
        ).fetchall()
        assert len(attempt) == 1  # only A's own attempt is visible
        live = conn.execute(
            "SELECT app_count_live_sessions(now() - interval '1 minute')"
        ).fetchone()
        assert live is not None and live[0] >= 2  # counts both companies' live attempts
    with owner_conn(db) as conn:
        b_attempt = conn.execute(
            "SELECT id FROM interview_sessions WHERE org_id = %s", (b,)
        ).fetchone()
    assert b_attempt is not None
    with app_tx(db, a) as conn:
        found = conn.execute(
            "SELECT org_id FROM app_find_interview_session(%s)", (b_attempt[0],)
        ).fetchone()
        assert found is not None and found[0] == b
        # The clean-up job's lists cover every company (migration 0006).
        stale = conn.execute(
            "SELECT org_id FROM app_stale_live_sessions(now() + interval '1 minute')"
        ).fetchall()
        assert {a, b} <= {r[0] for r in stale}
        due = conn.execute("SELECT org_id FROM app_sessions_due_for_deletion(now())").fetchall()
        assert not {a, b} & {r[0] for r in due}  # live attempts are never deleted


def test_lookup_functions_are_not_public(db: Db) -> None:
    with owner_conn(db) as conn:
        rows = conn.execute(
            "SELECT p.proname, p.prosecdef, has_function_privilege('public', p.oid, 'EXECUTE'), "
            "p.proconfig FROM pg_proc p WHERE p.proname IN "
            "('app_user_memberships', 'app_find_team_invite', 'app_find_candidate_invite', "
            "'app_find_public_interview', 'app_find_interview_session', "
            "'app_count_live_sessions', 'app_stale_live_sessions', "
            "'app_sessions_due_for_deletion') ORDER BY p.proname"
        ).fetchall()
    assert [(name, definer, public) for name, definer, public, _ in rows] == [
        ("app_count_live_sessions", True, False),
        ("app_find_candidate_invite", True, False),
        ("app_find_interview_session", True, False),
        ("app_find_public_interview", True, False),
        ("app_find_team_invite", True, False),
        ("app_sessions_due_for_deletion", True, False),
        ("app_stale_live_sessions", True, False),
        ("app_user_memberships", True, False),
    ]
    # A fixed search_path stops a caller from swapping in look-alike tables.
    assert all(cfg == ["search_path=pg_catalog, public"] for *_, cfg in rows)
