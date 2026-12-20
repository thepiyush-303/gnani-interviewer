"""transcript line kinds for natural conversation (Phase 4)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-20

decisions.md Q21: the AI's ``prompt`` lines (silence nudges, hold and mic lines, "I'm an
AI" answers) and the candidate's ``request`` lines ("can you repeat that?", "give me a
minute") join the allowed kinds of ``session_utterances``.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = ("intro", "question", "repeat", "closing", "reply", "answer")
NEW = ("intro", "question", "repeat", "prompt", "closing", "reply", "answer", "request")


def _check(kinds: tuple[str, ...]) -> str:
    return f"kind IN ({', '.join(repr(k) for k in kinds)})"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_session_utterances_kind"), "session_utterances", type_="check")
    op.create_check_constraint(
        op.f("ck_session_utterances_kind"), "session_utterances", _check(NEW)
    )


def downgrade() -> None:
    # Lines of the new kinds can't be kept under the old rule: they become their nearest
    # old kind (a prompt was said by the AI between questions; a request was an answer).
    op.execute("UPDATE session_utterances SET kind = 'repeat' WHERE kind = 'prompt'")
    op.execute("UPDATE session_utterances SET kind = 'answer' WHERE kind = 'request'")
    op.drop_constraint(op.f("ck_session_utterances_kind"), "session_utterances", type_="check")
    op.create_check_constraint(
        op.f("ck_session_utterances_kind"), "session_utterances", _check(OLD)
    )
