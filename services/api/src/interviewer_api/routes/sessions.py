"""A finished interview for the recruiter: facts, transcript, recording (decisions.md Q20).

Everyone who sees candidates sees the facts (status, length, how it ended, health).
Reading the transcript and playing the recording need ``sessions.content`` (Admins,
Recruiters, Hiring Managers; D56), and every opening is written to the audit log.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, select

from interviewer_api.candidate_ops import org_cipher, reveal
from interviewer_api.deps import Auth, OrgTx, get_settings, org_transaction
from interviewer_api.interview_ops import api_error, load_interview
from interviewer_api.models import (
    Candidate,
    CandidateInvite,
    InterviewSession,
    InterviewVersion,
    MediaChunk,
    RecordingSegment,
    SessionEvent,
    SessionTurn,
    SessionUtterance,
)
from interviewer_api.permissions import Permission
from interviewer_api.recordings import (
    RecordingStore,
    join_pieces,
    media_field,
    open_piece,
    recording_store,
    remux_webm,
    sha256_hex,
)
from interviewer_api.routes.interviews import ERRORS
from interviewer_api.security import require_trusted_origin
from interviewer_api.settings import ApiSettings
from interviewer_common.crypto import CryptoError
from interviewer_common.integrity import CONTENT_EVENT_TYPES
from interviewer_common.plan.models import InterviewPlan
from interviewer_common.voice import RECORDING_PIECE_MS, LatencySummary, UtteranceKind

log = logging.getLogger("interviewer_api.sessions")

router = APIRouter(
    prefix="/v1/interviews/{interview_id}/sessions/{session_id}",
    tags=["sessions"],
    dependencies=[Depends(require_trusted_origin)],
)

Settings = Annotated[ApiSettings, Depends(get_settings)]
Store = Annotated[RecordingStore, Depends(recording_store)]

SessionStatus = Literal[
    "created", "live", "completed", "ended_by_candidate", "interrupted", "failed"
]
Speaker = Literal["agent", "candidate"]
LineKind = UtteranceKind

HIDDEN_EVENTS = {"heartbeat"}
# Notes about the candidate, not the technology: shown only to people who may see the transcript.
CONTENT_EVENTS = CONTENT_EVENT_TYPES
PROBLEM_EVENTS = {"speech_error", "recording_error"}


class AttemptOut(BaseModel):
    id: uuid.UUID
    attempt_no: int
    status: SessionStatus
    created_at: dt.datetime


class TranscriptLine(BaseModel):
    seq: int
    speaker: Speaker
    kind: LineKind
    question_id: str | None
    question_no: int | None
    """1-based position of the question in the plan, for lines that belong to one."""
    text: str
    started_ms: int | None
    ended_ms: int | None
    interrupted: bool


class RecordingOut(BaseModel):
    recorded: bool
    """Recording was on for this attempt (only with recording consent)."""
    pieces: int
    duration_ms: int
    size_bytes: int
    missing_pieces: list[int]
    """Piece numbers that never arrived; they play as silence."""
    deleted_at: dt.datetime | None


class MediaTakeOut(BaseModel):
    """One run of the browser's camera or screen recorder (decisions.md D74)."""

    kind: Literal["camera", "screen"]
    take: int
    """The interview clock (ms) where this video starts."""
    chunks: int
    size_bytes: int


class TurnOut(BaseModel):
    turn_no: int
    end_of_turn_ms: int | None
    transcription_ms: int | None
    reply_ms: int | None
    tts_first_audio_ms: int | None
    voice_to_voice_ms: int | None


class EventOut(BaseModel):
    type: str
    clock_ms: int | None
    payload: dict[str, Any]


class HealthOut(BaseModel):
    speech: dict[str, Any]
    latency: LatencySummary | None
    turns: list[TurnOut]
    events: list[EventOut]
    problems: list[str]
    """Event types that signal trouble (speech or recording errors), once each."""


class SessionDetail(BaseModel):
    id: uuid.UUID
    interview_id: uuid.UUID
    interview_title: str
    candidate_name: str
    invite_id: uuid.UUID
    attempt_no: int
    attempts: list[AttemptOut]
    status: SessionStatus
    end_reason: str | None
    created_at: dt.datetime
    live_at: dt.datetime | None
    ended_at: dt.datetime | None
    clock_ms: int | None
    planned_min: int
    questions_total: int
    questions_asked: int
    repeats: int
    can_view_content: bool
    transcript: list[TranscriptLine] | None
    """None when you may not read it, or after it was deleted (``transcript_deleted_at``)."""
    transcript_deleted_at: dt.datetime | None
    recording: RecordingOut
    media: list[MediaTakeOut]
    """Camera and screen videos; empty when you may not see them or after deletion."""
    health: HealthOut


async def _load(
    tx: OrgTx, interview_id: uuid.UUID, session_id: uuid.UUID
) -> tuple[InterviewSession, CandidateInvite]:
    await load_interview(tx.session, interview_id)
    row = (
        await tx.session.execute(
            select(InterviewSession, CandidateInvite)
            .join(CandidateInvite, CandidateInvite.id == InterviewSession.invite_id)
            .where(InterviewSession.id == session_id, CandidateInvite.interview_id == interview_id)
        )
    ).first()
    if row is None:
        raise api_error(404, "session_unknown", "No such interview attempt.")
    return row[0], row[1]


async def _recording(tx: OrgTx, attempt: InterviewSession) -> RecordingOut:
    pieces = (
        await tx.session.scalars(
            select(RecordingSegment)
            .where(RecordingSegment.session_id == attempt.id)
            .order_by(RecordingSegment.segment_no)
        )
    ).all()
    numbers = {p.segment_no for p in pieces}
    last = max(numbers, default=-1)
    end_ms = max((p.start_ms + p.duration_ms for p in pieces), default=0)
    return RecordingOut(
        recorded=attempt.recording,
        pieces=len(pieces),
        duration_ms=end_ms,
        size_bytes=sum(p.size_bytes for p in pieces),
        missing_pieces=[n for n in range(last + 1) if n not in numbers],
        deleted_at=attempt.recording_deleted_at,
    )


@router.get("", response_model=SessionDetail, responses=ERRORS)
async def get_session(
    interview_id: uuid.UUID,
    session_id: uuid.UUID,
    request: Request,
    auth: Auth,
    settings: Settings,
) -> SessionDetail:
    async with org_transaction(request, auth, Permission.CANDIDATES_READ) as tx:
        interview = await load_interview(tx.session, interview_id)
        attempt, invite = await _load(tx, interview_id, session_id)
        cipher = await org_cipher(tx.session, settings, tx.org_id)
        candidate = await tx.session.get(Candidate, invite.candidate_id)
        version = await tx.session.get(InterviewVersion, attempt.interview_version_id)
        assert candidate is not None and version is not None
        plan = InterviewPlan.model_validate(version.plan)
        order = {q.id: n for n, q in enumerate(plan.questions, start=1)}

        attempts = (
            await tx.session.scalars(
                select(InterviewSession)
                .where(InterviewSession.invite_id == invite.id)
                .order_by(InterviewSession.attempt_no)
            )
        ).all()
        events = (
            await tx.session.scalars(
                select(SessionEvent)
                .where(SessionEvent.session_id == attempt.id)
                .order_by(SessionEvent.clock_ms.nulls_first(), SessionEvent.created_at)
            )
        ).all()
        turns = (
            await tx.session.scalars(
                select(SessionTurn)
                .where(SessionTurn.session_id == attempt.id)
                .order_by(SessionTurn.turn_no)
            )
        ).all()
        asked = {
            str(e.payload.get("question_id"))
            for e in events
            if e.type == "question_asked" and e.payload.get("question_id")
        }

        can_content = tx.can(Permission.SESSIONS_CONTENT)
        transcript: list[TranscriptLine] | None = None
        if can_content and attempt.transcript_deleted_at is None:
            lines = (
                await tx.session.scalars(
                    select(SessionUtterance)
                    .where(SessionUtterance.session_id == attempt.id)
                    .order_by(SessionUtterance.seq)
                )
            ).all()
            transcript = [
                TranscriptLine(
                    seq=u.seq,
                    speaker=u.speaker,
                    kind=u.kind,
                    question_id=u.question_id,
                    question_no=order.get(u.question_id) if u.question_id else None,
                    text=cipher.decrypt(u.text_enc, field="session_utterance.text"),
                    started_ms=u.started_ms,
                    ended_ms=u.ended_ms,
                    interrupted=u.interrupted,
                )
                for u in lines
            ]
            await tx.audit(
                "interview.transcript_opened",
                target_type="interview_session",
                target_id=attempt.id,
                metadata={"lines": len(transcript)},
            )

        media: list[MediaTakeOut] = []
        if can_content and attempt.recording_deleted_at is None:
            rows = await tx.session.execute(
                select(
                    MediaChunk.kind,
                    MediaChunk.take,
                    func.count(),
                    func.sum(MediaChunk.size_bytes),
                )
                .where(MediaChunk.session_id == attempt.id)
                .group_by(MediaChunk.kind, MediaChunk.take)
                .order_by(MediaChunk.kind, MediaChunk.take)
            )
            media = [
                MediaTakeOut(kind=kind, take=take, chunks=int(n), size_bytes=int(size or 0))
                for kind, take, n, size in rows
            ]

        hidden = HIDDEN_EVENTS if can_content else HIDDEN_EVENTS | CONTENT_EVENTS
        shown = [e for e in events if e.type not in hidden]
        return SessionDetail(
            id=attempt.id,
            interview_id=interview.id,
            interview_title=interview.title,
            candidate_name=reveal(cipher, candidate).name,
            invite_id=invite.id,
            attempt_no=attempt.attempt_no,
            attempts=[
                AttemptOut(
                    id=a.id,
                    attempt_no=a.attempt_no,
                    status=a.status,
                    created_at=a.created_at,
                )
                for a in attempts
            ],
            status=attempt.status,
            end_reason=attempt.end_reason,
            created_at=attempt.created_at,
            live_at=attempt.live_at,
            ended_at=attempt.ended_at,
            clock_ms=attempt.clock_ms,
            planned_min=plan.role.duration_min,
            questions_total=len(plan.questions),
            questions_asked=len(asked),
            repeats=sum(1 for e in events if e.type == "repeat_requested"),
            can_view_content=can_content,
            transcript=transcript,
            transcript_deleted_at=attempt.transcript_deleted_at,
            recording=await _recording(tx, attempt),
            media=media,
            health=HealthOut(
                speech=attempt.speech or {},
                latency=LatencySummary.model_validate(attempt.latency) if attempt.latency else None,
                turns=[
                    TurnOut(
                        turn_no=t.turn_no,
                        end_of_turn_ms=t.end_of_turn_ms,
                        transcription_ms=t.transcription_ms,
                        reply_ms=t.reply_ms,
                        tts_first_audio_ms=t.tts_first_audio_ms,
                        voice_to_voice_ms=t.voice_to_voice_ms,
                    )
                    for t in turns
                ],
                events=[
                    EventOut(type=e.type, clock_ms=e.clock_ms, payload=e.payload) for e in shown
                ],
                problems=sorted({e.type for e in shown if e.type in PROBLEM_EVENTS}),
            ),
        )


@router.get(
    "/recording",
    response_class=Response,
    responses={**ERRORS, 200: {"content": {"audio/webm": {}}}, 410: {"model": None}},
)
async def get_recording(
    interview_id: uuid.UUID,
    session_id: uuid.UUID,
    request: Request,
    auth: Auth,
    settings: Settings,
    store: Store,
) -> Response:
    """The whole recording as one WebM/Opus file (two channels: candidate left, AI right)."""
    async with org_transaction(request, auth, Permission.SESSIONS_CONTENT) as tx:
        attempt, _ = await _load(tx, interview_id, session_id)
        if attempt.recording_deleted_at is not None:
            raise api_error(410, "recording_deleted", "This recording was deleted.")
        pieces = (
            await tx.session.scalars(
                select(RecordingSegment)
                .where(RecordingSegment.session_id == attempt.id)
                .order_by(RecordingSegment.segment_no)
            )
        ).all()
        if not pieces:
            raise api_error(404, "no_recording", "There is no recording for this attempt.")
        cipher = await org_cipher(tx.session, settings, tx.org_id)
        audio: list[tuple[int, bytes]] = []
        bad: list[int] = []
        for piece in pieces:
            try:
                data = open_piece(
                    cipher, attempt.id, piece.segment_no, await store.get(piece.storage_key)
                )
            except (OSError, CryptoError):
                data = b""
            if not data or sha256_hex(data) != piece.sha256:
                log.warning("recording piece %s/%s failed its check", attempt.id, piece.segment_no)
                bad.append(piece.segment_no)
                continue
            audio.append((piece.start_ms, data))
        await tx.audit(
            "interview.recording_opened",
            target_type="interview_session",
            target_id=attempt.id,
            metadata={"pieces": len(audio), "failed_check": bad},
        )
    joined = await asyncio.to_thread(join_pieces, audio)
    return Response(
        content=joined,
        media_type="audio/webm",
        headers={
            "Cache-Control": "private, no-store",
            "X-Recording-Piece-Ms": str(RECORDING_PIECE_MS),
            "X-Recording-Failed-Pieces": ",".join(map(str, bad)),
        },
    )


@router.get(
    "/media/{kind}/{take}",
    response_class=Response,
    responses={**ERRORS, 200: {"content": {"video/webm": {}}}, 410: {"model": None}},
)
async def get_media(
    interview_id: uuid.UUID,
    session_id: uuid.UUID,
    kind: Literal["camera", "screen"],
    take: int,
    request: Request,
    auth: Auth,
    settings: Settings,
    store: Store,
) -> Response:
    """One camera or screen video, joined from its chunks (decisions.md D74). Audited."""
    async with org_transaction(request, auth, Permission.SESSIONS_CONTENT) as tx:
        attempt, _ = await _load(tx, interview_id, session_id)
        if attempt.recording_deleted_at is not None:
            raise api_error(410, "recording_deleted", "This recording was deleted.")
        chunks = (
            await tx.session.scalars(
                select(MediaChunk)
                .where(
                    MediaChunk.session_id == attempt.id,
                    MediaChunk.kind == kind,
                    MediaChunk.take == take,
                )
                .order_by(MediaChunk.seq)
            )
        ).all()
        if not chunks:
            raise api_error(404, "no_video", "There is no such video for this attempt.")
        cipher = await org_cipher(tx.session, settings, tx.org_id)
        parts: list[bytes] = []
        for expected, chunk in enumerate(chunks):
            if chunk.seq != expected:
                break  # a lost chunk: the stream can't continue past it
            try:
                data = cipher.decrypt_bytes(
                    await store.get(chunk.storage_key),
                    field=media_field(attempt.id, kind, take, chunk.seq),
                )
            except (OSError, CryptoError):
                break
            if sha256_hex(data) != chunk.sha256:
                log.warning("video chunk %s/%s/%s failed its check", attempt.id, kind, chunk.seq)
                break
            parts.append(data)
        await tx.audit(
            "interview.video_opened",
            target_type="interview_session",
            target_id=attempt.id,
            metadata={"kind": kind, "take": take, "chunks": len(parts), "of": len(chunks)},
        )
    if not parts:
        raise api_error(404, "no_video", "The video couldn't be read.")
    video = await asyncio.to_thread(remux_webm, b"".join(parts))
    return Response(
        content=video, media_type="video/webm", headers={"Cache-Control": "private, no-store"}
    )
