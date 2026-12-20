"""follow-up transcript lines (Phase 5a)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-20

decisions.md Q22: the AI's ``probe`` lines (follow-ups to an answer) join the allowed
kinds of ``session_utterances``.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = ("intro", "question", "repeat", "prompt", "closing", "reply", "answer", "request")
NEW = (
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


def _check(kinds: tuple[str, ...]) -> str:
    return f"kind IN ({', '.join(repr(k) for k in kinds)})"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_session_utterances_kind"), "session_utterances", type_="check")
    op.create_check_constraint(
        op.f("ck_session_utterances_kind"), "session_utterances", _check(NEW)
    )


def downgrade() -> None:
    # A follow-up was asked by the AI about the current question: the nearest old kind.
    op.execute("UPDATE session_utterances SET kind = 'question' WHERE kind = 'probe'")
    op.drop_constraint(op.f("ck_session_utterances_kind"), "session_utterances", type_="check")
    op.create_check_constraint(
        op.f("ck_session_utterances_kind"), "session_utterances", _check(OLD)
    )
