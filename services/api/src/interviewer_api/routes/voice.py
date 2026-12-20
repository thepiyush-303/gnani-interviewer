"""Internal endpoints for the voice worker (Phase 3a, decisions.md Q19).

The worker has no database access and no encryption key. It proves itself with the
shared secret ``AGENT_API_TOKEN`` (a Bearer token), names the interview attempt in
the path, and the API does the rest inside that company's tenant transaction:
transcript text is encrypted with the company's key here.

Not part of the public OpenAPI document: no browser ever calls these.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi import Path as Path_
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from interviewer_api.audit import record_audit
from interviewer_api.candidate_ops import (
    CandidatePrefs,
    db_now,
    latest_consent,
    org_cipher,
    reveal,
)
from interviewer_api.db import SessionMaker, platform_session, tenant_session
from interviewer_api.deps import get_sessions, get_settings
from interviewer_api.evaluations import evaluate_attempt
from interviewer_api.interview_ops import api_error
from interviewer_api.models import (
    OPEN_SESSION_STATUSES,
    Candidate,
    CandidateInvite,
    InterviewSession,
    InterviewVersion,
    Organization,
    RecordingSegment,
    SessionEvent,
    SessionTurn,
    SessionUtterance,
)
from interviewer_api.recordings import (
    MAX_PIECE_BYTES,
    RecordingStore,
    piece_key,
    recording_store,
    seal_piece,
    sha256_hex,
)
from interviewer_api.settings import ApiSettings
from interviewer_api.voice_ops import agent_token_ok, latency_summary
from interviewer_common.plan.models import InterviewPlan
from interviewer_common.voice import (
    Ack,
    BeginRequest,
    CandidatePreferences,
    EndRequest,
    EndResponse,
    EventIn,
    InterviewScript,
    ScriptProbe,
    ScriptQuestion,
    TurnIn,
    UtteranceIn,
)

Settings = Annotated[ApiSettings, Depends(get_settings)]
log = logging.getLogger("interviewer_api.voice")
Sessions = Annotated[SessionMaker, Depends(get_sessions)]
Store = Annotated[RecordingStore, Depends(recording_store)]
RECORDING_CONSENT_ITEM = "recording_transcription"


def require_agent(
    settings: Settings, authorization: Annotated[str | None, Header()] = None
) -> None:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not agent_token_ok(settings, token.strip()):
        raise api_error(401, "agent_unauthorized", "Unknown voice worker.")


router = APIRouter(
    prefix="/internal/v1/voice/sessions/{session_id}",
    tags=["internal"],
    include_in_schema=False,
    dependencies=[Depends(require_agent)],
)


@asynccontextmanager
async def _attempt(
    sessions: SessionMaker, session_id: uuid.UUID
) -> AsyncIterator[tuple[AsyncSession, InterviewSession]]:
    """The attempt, locked, inside its company's tenant transaction."""
    async with platform_session(sessions) as s:
        found = (
            await s.execute(
                text("SELECT id, org_id FROM app_find_interview_session(:id)"), {"id": session_id}
            )
        ).first()
    if found is None:
        raise api_error(404, "session_unknown", "No such interview attempt.")
    async with tenant_session(sessions, found.org_id) as s:
        attempt = await s.scalar(
            select(InterviewSession).where(InterviewSession.id == session_id).with_for_update()
        )
        assert attempt is not None
        yield s, attempt


def _require_open(attempt: InterviewSession) -> None:
    if attempt.status not in OPEN_SESSION_STATUSES:
        raise api_error(409, "session_ended", "This interview attempt has already ended.")


async def _seen(s: AsyncSession, attempt: InterviewSession) -> None:
    attempt.agent_seen_at = await db_now(s)


def _first_name(full: str) -> str:
    return full.strip().split(" ")[0] if full.strip() else ""


@router.post("/begin", response_model=InterviewScript)
async def begin(
    session_id: uuid.UUID, body: BeginRequest, request: Request, sessions: Sessions
) -> InterviewScript:
    """The worker joined the room: mark the attempt live and hand over the script."""
    settings: ApiSettings = request.app.state.settings
    async with _attempt(sessions, session_id) as (s, attempt):
        _require_open(attempt)
        resumed = attempt.status == "live"
        now = await db_now(s)
        version = await s.get(InterviewVersion, attempt.interview_version_id)
        invite = await s.get(CandidateInvite, attempt.invite_id)
        org = await s.get(Organization, attempt.org_id)
        assert version is not None and invite is not None and org is not None
        candidate = await s.get(Candidate, invite.candidate_id)
        cipher = await org_cipher(s, settings, attempt.org_id)
        name = reveal(cipher, candidate).name if candidate else ""
        plan = InterviewPlan.model_validate(version.plan)
        prefs = CandidatePrefs.model_validate(invite.prefs or {})
        # Recording starts only with recording consent, checked here (SEC-05, Q20): the
        # latest consent record, so a withdrawal since "Start interview" counts.
        consent = await latest_consent(s, invite.id)
        attempt.recording = bool(
            consent is not None
            and consent.kind == "grant"
            and any(
                i.get("key") == RECORDING_CONSENT_ITEM and i.get("value") is True
                for i in consent.items
            )
        )
        if not resumed:
            attempt.status = "live"
            attempt.live_at = now
            attempt.speech = body.speech.model_dump()
        attempt.agent_seen_at = now
        s.add(
            SessionEvent(
                org_id=attempt.org_id,
                session_id=attempt.id,
                type="agent_joined",
                payload={"resumed": resumed, **body.speech.model_dump()},
            )
        )
        if not resumed:
            await record_audit(
                s,
                org_id=attempt.org_id,
                actor_type="system",
                actor_id="voice-worker",
                action="interview.session_live",
                target_type="interview_session",
                target_id=str(attempt.id),
                metadata={"speech_mode": body.speech.mode, "recording": attempt.recording},
            )
        keyterms = [plan.role.title, *(c.name for c in plan.competencies)]
        return InterviewScript(
            session_id=str(attempt.id),
            company=org.name,
            role=plan.role.title,
            candidate_first_name=_first_name(name),
            duration_min=plan.role.duration_min,
            language="en-IN",
            questions=[
                ScriptQuestion(
                    id=q.id,
                    text=q.text,
                    probes=[ScriptProbe(type=p.type.value, text=p.text) for p in q.probes],
                    variants=list(q.variants),
                    must_cover=q.must_cover,
                    time_alloc_s=q.time_alloc_s,
                )
                for q in plan.questions
            ],
            keyterms=keyterms[:200],
            prefs=CandidatePreferences(
                captions=prefs.captions,
                slower_speech=prefs.slower_speech,
                extra_thinking_time=prefs.extra_thinking_time,
            ),
            recording=attempt.recording,
            resumed=resumed,
            max_probes=plan.settings.max_probes,
            warmup=plan.settings.warmup,
        )


@router.post("/utterances", response_model=Ack)
async def add_utterance(
    session_id: uuid.UUID, body: UtteranceIn, request: Request, sessions: Sessions
) -> Ack:
    """One transcript line. Sending the same ``seq`` again changes nothing."""
    settings: ApiSettings = request.app.state.settings
    async with _attempt(sessions, session_id) as (s, attempt):
        _require_open(attempt)
        cipher = await org_cipher(s, settings, attempt.org_id)
        await s.execute(
            insert(SessionUtterance)
            .values(
                org_id=attempt.org_id,
                session_id=attempt.id,
                seq=body.seq,
                speaker=body.speaker,
                kind=body.kind,
                question_id=body.question_id,
                text_enc=cipher.encrypt(body.text, field="session_utterance.text"),
                interrupted=body.interrupted,
                started_ms=body.started_ms,
                ended_ms=body.ended_ms,
                language=body.language,
            )
            .on_conflict_do_nothing(index_elements=["session_id", "seq"])
        )
        await _seen(s, attempt)
        return Ack()


@router.post("/turns", response_model=Ack)
async def add_turn(session_id: uuid.UUID, body: TurnIn, sessions: Sessions) -> Ack:
    async with _attempt(sessions, session_id) as (s, attempt):
        _require_open(attempt)
        await s.execute(
            insert(SessionTurn)
            .values(org_id=attempt.org_id, session_id=attempt.id, **body.model_dump())
            .on_conflict_do_nothing(index_elements=["session_id", "turn_no"])
        )
        await _seen(s, attempt)
        return Ack()


@router.post("/events", response_model=Ack)
async def add_event(session_id: uuid.UUID, body: EventIn, sessions: Sessions) -> Ack:
    async with _attempt(sessions, session_id) as (s, attempt):
        _require_open(attempt)
        if body.type != "heartbeat":
            s.add(
                SessionEvent(
                    org_id=attempt.org_id,
                    session_id=attempt.id,
                    type=body.type,
                    payload=body.payload,
                    clock_ms=body.clock_ms,
                )
            )
        await _seen(s, attempt)
        return Ack()


@router.post("/end", response_model=EndResponse)
async def end(
    session_id: uuid.UUID, body: EndRequest, request: Request, sessions: Sessions
) -> EndResponse:
    """How the attempt ended. Asking again after it ended returns the first answer."""
    async with _attempt(sessions, session_id) as (s, attempt):
        if attempt.status not in OPEN_SESSION_STATUSES:
            return EndResponse.model_validate(
                {"status": attempt.status, "latency": attempt.latency or {"turns": 0}}
            )
        latency = await latency_summary(s, attempt.id)
        utterances = await s.scalar(
            select(func.count())
            .select_from(SessionUtterance)
            .where(SessionUtterance.session_id == attempt.id)
        )
        pieces = await s.scalar(
            select(func.count())
            .select_from(RecordingSegment)
            .where(RecordingSegment.session_id == attempt.id)
        )
        attempt.status = body.status
        attempt.end_reason = body.reason
        attempt.clock_ms = body.clock_ms
        attempt.ended_at = await db_now(s)
        attempt.latency = latency.model_dump()
        await record_audit(
            s,
            org_id=attempt.org_id,
            actor_type="system",
            actor_id="voice-worker",
            action="interview.session_ended",
            target_type="interview_session",
            target_id=str(attempt.id),
            metadata={
                "status": body.status,
                "reason": body.reason,
                "minutes": round(body.clock_ms / 60_000, 1),
                "utterances": int(utterances or 0),
                "recording_pieces": int(pieces or 0),
                "voice_to_voice_p50_ms": latency.voice_to_voice_p50_ms,
            },
        )
        # The scorecard (D73). A failure here never stops the end being recorded.
        try:
            async with s.begin_nested():
                settings: ApiSettings = request.app.state.settings
                cipher = await org_cipher(s, settings, attempt.org_id)
                await evaluate_attempt(s, attempt, cipher)
        except Exception:
            log.exception("evaluating attempt %s failed", attempt.id)
        return EndResponse(status=body.status, latency=latency)


@router.put("/recording/{segment_no}", response_model=Ack)
async def put_recording_piece(
    session_id: uuid.UUID,
    segment_no: Annotated[int, Path_(ge=0, le=100_000)],
    start_ms: Annotated[int, Query(ge=0)],
    duration_ms: Annotated[int, Query(gt=0, le=120_000)],
    sha256: Annotated[str, Query(pattern=r"^[0-9a-f]{64}$")],
    request: Request,
    sessions: Sessions,
    store: Store,
) -> Ack:
    """One 30-second piece of the recording (D55), as Ogg/Opus bytes.

    Checked against its SHA-256, encrypted with the company's key, then stored. Refused
    unless the attempt records (recording consent, checked at begin). Sending the same
    piece again changes nothing. Pieces may still arrive just after the end is reported.
    """
    declared = request.headers.get("content-length")
    if declared is not None and int(declared) > MAX_PIECE_BYTES:
        raise api_error(413, "piece_too_large", "Recording piece is too large.")
    audio = await request.body()
    if not audio or len(audio) > MAX_PIECE_BYTES:
        raise api_error(413, "piece_too_large", "Recording piece is empty or too large.")
    if sha256_hex(audio) != sha256:
        raise api_error(422, "piece_corrupt", "Recording piece doesn't match its fingerprint.")
    settings: ApiSettings = request.app.state.settings
    async with _attempt(sessions, session_id) as (s, attempt):
        if not attempt.recording or attempt.recording_deleted_at is not None:
            raise api_error(409, "recording_not_allowed", "This attempt is not recorded.")
        existing = await s.scalar(
            select(RecordingSegment).where(
                RecordingSegment.session_id == attempt.id,
                RecordingSegment.segment_no == segment_no,
            )
        )
        if existing is not None:
            if existing.sha256 != sha256:
                raise api_error(409, "piece_conflict", "A different piece has this number.")
            return Ack()
        cipher = await org_cipher(s, settings, attempt.org_id)
        key = piece_key(attempt.org_id, attempt.id, segment_no)
        await store.put(key, seal_piece(cipher, attempt.id, segment_no, audio))
        s.add(
            RecordingSegment(
                org_id=attempt.org_id,
                session_id=attempt.id,
                segment_no=segment_no,
                start_ms=start_ms,
                duration_ms=duration_ms,
                sha256=sha256,
                size_bytes=len(audio),
                storage_key=key,
            )
        )
        if attempt.status in OPEN_SESSION_STATUSES:
            await _seen(s, attempt)
        return Ack()
