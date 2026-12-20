"""Background clean-up (Phase 3b, decisions.md Q20).

* **Stuck attempts:** a "live" attempt whose voice worker has said nothing for
  ``STALE_AFTER`` (it sends a heartbeat every 30 s) lost its worker, for example to a crash.
  It is marked interrupted (``worker_lost``) so it stops counting as live.
* **Deletion (D58):** once an attempt is older than the company's ``recordings_days``, its
  recording pieces are deleted; after ``transcripts_days``, its transcript lines. The
  attempt row, its timings and the audit trail stay, with the deletion times set.

Runs inside the API (``housekeeping_loop``) and from the command line:
``python -m interviewer_api.housekeeping [sweep|purge]`` (``make purge``).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import datetime as dt
import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import delete, func, select, text

from interviewer_api.audit import record_audit
from interviewer_api.db import (
    SessionMaker,
    make_engine,
    make_sessionmaker,
    platform_session,
    tenant_session,
)
from interviewer_api.models import (
    OPEN_SESSION_STATUSES,
    InterviewSession,
    MediaChunk,
    RecordingSegment,
    SessionEvaluation,
    SessionUtterance,
)
from interviewer_api.recordings import LocalRecordingStore, RecordingStore
from interviewer_api.settings import ApiSettings
from interviewer_api.voice_ops import latency_summary

log = logging.getLogger("interviewer_api.housekeeping")

STALE_AFTER = dt.timedelta(seconds=90)
SWEEP_EVERY_S = 60.0
PURGE_EVERY_S = 6 * 3600.0
ACTOR = "housekeeping"


@dataclass(frozen=True)
class PurgeResult:
    recordings: int = 0
    transcripts: int = 0
    pieces: int = 0
    lines: int = 0


async def _now(sessions: SessionMaker) -> dt.datetime:
    async with platform_session(sessions) as s:
        now: dt.datetime | None = await s.scalar(select(func.now()))
    assert now is not None
    return now


async def sweep_stale_sessions(sessions: SessionMaker, now: dt.datetime | None = None) -> int:
    """Mark live attempts whose worker went quiet as interrupted. Returns how many."""
    now = now or await _now(sessions)
    async with platform_session(sessions) as s:
        rows = (
            await s.execute(
                text("SELECT id, org_id FROM app_stale_live_sessions(:before)"),
                {"before": now - STALE_AFTER},
            )
        ).all()
    done = 0
    for session_id, org_id in rows:
        async with tenant_session(sessions, org_id) as s:
            attempt = await s.scalar(
                select(InterviewSession).where(InterviewSession.id == session_id).with_for_update()
            )
            if attempt is None or attempt.status not in OPEN_SESSION_STATUSES:
                continue
            last = attempt.agent_seen_at or attempt.live_at or attempt.created_at
            if last >= now - STALE_AFTER:
                continue  # the worker spoke up in the meantime
            latency = await latency_summary(s, attempt.id)
            attempt.status = "interrupted"
            attempt.end_reason = "worker_lost"
            attempt.ended_at = now
            if attempt.live_at is not None and attempt.clock_ms is None:
                seen = attempt.agent_seen_at or attempt.live_at
                attempt.clock_ms = max(0, round((seen - attempt.live_at).total_seconds() * 1000))
            attempt.latency = latency.model_dump()
            await record_audit(
                s,
                org_id=org_id,
                actor_type="system",
                actor_id=ACTOR,
                action="interview.session_ended",
                target_type="interview_session",
                target_id=str(attempt.id),
                metadata={"status": "interrupted", "reason": "worker_lost"},
            )
            done += 1
    if done:
        log.warning("marked %d stuck interview attempt(s) as interrupted (worker lost)", done)
    return done


async def purge_expired_content(
    sessions: SessionMaker, store: RecordingStore, now: dt.datetime | None = None
) -> PurgeResult:
    """Delete recordings and transcripts past their retention periods (D58)."""
    now = now or await _now(sessions)
    async with platform_session(sessions) as s:
        rows = (
            await s.execute(
                text(
                    "SELECT id, org_id, recording_due, transcript_due "
                    "FROM app_sessions_due_for_deletion(:now)"
                ),
                {"now": now},
            )
        ).all()
    recordings = transcripts = pieces = lines = 0
    for session_id, org_id, recording_due, transcript_due in rows:
        n_pieces, n_lines = await _purge_one(
            sessions, store, org_id, session_id, now, recording_due, transcript_due
        )
        recordings += int(recording_due)
        transcripts += int(transcript_due)
        pieces += n_pieces
        lines += n_lines
    result = PurgeResult(recordings, transcripts, pieces, lines)
    if rows:
        log.info("retention: %s", result)
    return result


async def _purge_one(
    sessions: SessionMaker,
    store: RecordingStore,
    org_id: uuid.UUID,
    session_id: uuid.UUID,
    now: dt.datetime,
    recording_due: bool,
    transcript_due: bool,
) -> tuple[int, int]:
    async with tenant_session(sessions, org_id) as s:
        attempt = await s.scalar(
            select(InterviewSession).where(InterviewSession.id == session_id).with_for_update()
        )
        if attempt is None:
            return 0, 0
        n_pieces = n_lines = 0
        if recording_due and attempt.recording_deleted_at is None:
            keys = [
                *(
                    await s.scalars(
                        select(RecordingSegment.storage_key).where(
                            RecordingSegment.session_id == attempt.id
                        )
                    )
                ).all(),
                *(
                    await s.scalars(
                        select(MediaChunk.storage_key).where(MediaChunk.session_id == attempt.id)
                    )
                ).all(),
            ]
            # Files first: if this transaction fails, the rows remain and the next run
            # deletes again (deleting a missing file is fine).
            for key in keys:
                await store.delete(key)
            await s.execute(
                delete(RecordingSegment).where(RecordingSegment.session_id == attempt.id)
            )
            await s.execute(delete(MediaChunk).where(MediaChunk.session_id == attempt.id))
            attempt.recording_deleted_at = now
            n_pieces = len(keys)
        if transcript_due and attempt.transcript_deleted_at is None:
            result = await s.execute(
                delete(SessionUtterance).where(SessionUtterance.session_id == attempt.id)
            )
            # Evaluations quote the transcript, so they go with it.
            await s.execute(
                delete(SessionEvaluation).where(SessionEvaluation.session_id == attempt.id)
            )
            attempt.transcript_deleted_at = now
            n_lines = int(getattr(result, "rowcount", 0) or 0)
        await record_audit(
            s,
            org_id=org_id,
            actor_type="system",
            actor_id=ACTOR,
            action="retention.content_deleted",
            target_type="interview_session",
            target_id=str(attempt.id),
            metadata={
                "recording": recording_due,
                "transcript": transcript_due,
                "pieces": n_pieces,
                "lines": n_lines,
            },
        )
        return n_pieces, n_lines


async def housekeeping_loop(sessions: SessionMaker, store: RecordingStore) -> None:
    """Sweep every minute and purge every few hours, until cancelled. Errors are logged,
    never fatal: the next round tries again."""
    since_purge = PURGE_EVERY_S  # purge once soon after start
    while True:
        try:
            await sweep_stale_sessions(sessions)
            if since_purge >= PURGE_EVERY_S:
                await purge_expired_content(sessions, store)
                since_purge = 0.0
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("housekeeping round failed")
        await asyncio.sleep(SWEEP_EVERY_S)
        since_purge += SWEEP_EVERY_S


async def _main(task: str) -> None:
    settings = ApiSettings()
    engine = make_engine(settings.database_url_app)
    try:
        sessions = make_sessionmaker(engine)
        if task in ("sweep", "all"):
            print("stuck attempts marked interrupted:", await sweep_stale_sessions(sessions))
        if task in ("purge", "all"):
            store = LocalRecordingStore(settings.recordings_dir)
            print("deleted:", await purge_expired_content(sessions, store))
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("task", nargs="?", choices=["sweep", "purge", "all"], default="all")
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_main(parser.parse_args().task))


if __name__ == "__main__":
    main()
