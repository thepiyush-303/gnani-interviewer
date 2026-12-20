"""Evaluating a finished attempt (decisions.md D73; DEMO_PLAN.md D4).

Runs the rules evaluator on the decrypted transcript and stores the scorecard as a new,
never-changed version. Called when the voice worker reports the end, and again whenever a
reviewer asks to re-evaluate.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from interviewer_api.candidate_ops import reveal
from interviewer_api.models import (
    Candidate,
    CandidateInvite,
    InterviewSession,
    InterviewVersion,
    SessionEvaluation,
    SessionEvent,
    SessionUtterance,
)
from interviewer_common.crypto import FieldCipher
from interviewer_common.evaluation.rules import Event, Line, RulesEvaluator
from interviewer_common.plan.models import InterviewPlan

log = logging.getLogger("interviewer_api.evaluations")

EVALUATOR = RulesEvaluator()


async def evaluate_attempt(
    s: AsyncSession,
    attempt: InterviewSession,
    cipher: FieldCipher,
    *,
    created_by: uuid.UUID | None = None,
) -> SessionEvaluation | None:
    """A new evaluation version; None when the transcript was deleted."""
    if attempt.transcript_deleted_at is not None:
        return None
    version = await s.get(InterviewVersion, attempt.interview_version_id)
    assert version is not None
    plan = InterviewPlan.model_validate(version.plan)
    utterances = (
        await s.scalars(
            select(SessionUtterance)
            .where(SessionUtterance.session_id == attempt.id)
            .order_by(SessionUtterance.seq)
        )
    ).all()
    events = (
        await s.scalars(select(SessionEvent).where(SessionEvent.session_id == attempt.id))
    ).all()
    invite = await s.get(CandidateInvite, attempt.invite_id)
    candidate = await s.get(Candidate, invite.candidate_id) if invite else None
    name = reveal(cipher, candidate).name if candidate else ""
    card = EVALUATOR.evaluate(
        plan,
        [
            Line(
                seq=u.seq,
                speaker=u.speaker,  # type: ignore[arg-type]
                kind=u.kind,
                question_id=u.question_id,
                text=cipher.decrypt(u.text_enc, field="session_utterance.text"),
                started_ms=u.started_ms,
            )
            for u in utterances
        ],
        [Event(type=e.type, clock_ms=e.clock_ms, payload=e.payload) for e in events],
        clock_ms=attempt.clock_ms,
        # Blind evaluation (EVAL-09): the candidate's name never reaches a quote.
        redact=[name] if name else [],
    )
    latest = await s.scalar(
        select(func.max(SessionEvaluation.version)).where(
            SessionEvaluation.session_id == attempt.id
        )
    )
    row = SessionEvaluation(
        org_id=attempt.org_id,
        session_id=attempt.id,
        version=int(latest or 0) + 1,
        evaluator=EVALUATOR.name,
        result=card.model_dump(mode="json"),
        created_by=created_by,
    )
    s.add(row)
    await s.flush()
    return row
