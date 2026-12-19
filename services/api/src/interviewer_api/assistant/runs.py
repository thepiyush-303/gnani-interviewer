"""Assistant runs: start one, do the work in the background, apply what the recruiter accepts.

A run is one request to the assistant (a draft or a chat message) and its
result. It is also the usage log (D23). The flow:

1. ``start_run`` (inside the request's transaction): checks, then an ``ai_runs``
   row. A library-only draft (no AI set up, D21) is built right there.
2. ``execute_run`` (a background task, after the response is sent): calls the
   model, updates the progress stage, turns the reply into proposed changes.
   The browser polls the run (TN: requests through the website time out
   after 30 seconds; a high-effort draft can take a minute or two).
3. ``apply_run``: applies the accepted changes to the draft through the normal
   save (so a teammate's newer edit is never overwritten) and records each
   decision (D26).
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import uuid
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from interviewer_api.assistant.availability import AiAvailability, configured_key
from interviewer_api.assistant.model import (
    FAKE_MODEL_NAME,
    ClaudeModel,
    FakeModel,
    ModelCall,
    ModelError,
    PlanModel,
    Usage,
)
from interviewer_api.assistant.prompts import (
    PROMPT_VERSIONS,
    chat_message,
    draft_message,
    system_blocks,
)
from interviewer_api.db import SessionMaker, tenant_session
from interviewer_api.deps import OrgTx
from interviewer_api.interview_ops import api_error, save_draft
from interviewer_api.models import AiRun, Interview
from interviewer_api.settings import ApiSettings
from interviewer_common.assistant import (
    Change,
    ChangeOutcome,
    JdFinding,
    apply_changes,
    check_jd,
    diff_plans,
    library_draft,
)
from interviewer_common.assistant.ai_output import (
    AiBiasFinding,
    AiChatReply,
    AiDraft,
    assemble_chat,
    assemble_draft,
    base_plan,
)
from interviewer_common.assistant.changes import as_dict, as_list
from interviewer_common.library import load_library
from interviewer_common.plan.models import LEVEL_BAND, AiOrigin, RoleFamily, RoleLevel

log = logging.getLogger(__name__)

RUN_TIMEOUT = dt.timedelta(minutes=10)
"""A run still "running" after this long is shown as interrupted (say, the API restarted)."""
MIN_JD_CHARS = 30
CHAT_HISTORY_TURNS = 4
MAX_AI_FINDINGS = 10

DRAFT_EFFORT, CHAT_EFFORT = "high", "medium"  # D20
# Thinking counts towards max_tokens; only the tokens actually produced are billed.
DRAFT_MAX_TOKENS, CHAT_MAX_TOKENS = 64_000, 32_000

DRAFT_FIRST_STAGE = "Reading the job description"
DRAFT_STAGES = [
    ("competencies", "Choosing competencies"),
    ("questions", "Writing questions"),
    ("screening_ids", "Picking screening questions"),
    ("notes", "Finishing up"),
]
CHAT_FIRST_STAGE = "Reading your request"
CHAT_STAGES = [("changes", "Preparing changes")]
LIBRARY_STAGE = "Building from the library"

INTERRUPTED_MESSAGE = (
    "This run stopped before finishing (the server may have restarted). Start it again."
)
FAILED_MESSAGE = "Something went wrong while preparing suggestions. Try again."


# ---------------------------------------------------------------- which model


def plan_model(state: Any, settings: ApiSettings, mode: str) -> PlanModel:
    """The model for a run. Tests put their own in ``app.state.plan_model``."""
    override: PlanModel | None = getattr(state, "plan_model", None)
    if override is not None:
        return override
    if mode == "fake":
        if getattr(state, "fake_model", None) is None:
            state.fake_model = FakeModel()
        fake: PlanModel = state.fake_model
        return fake
    if getattr(state, "claude_model", None) is None:
        state.claude_model = ClaudeModel(settings.ai_model, configured_key(settings))
    claude: PlanModel = state.claude_model
    return claude


# ---------------------------------------------------------------- limits and usage (D23)


def daily_limit(settings: ApiSettings, kind: str) -> int:
    return settings.ai_daily_drafts if kind == "draft" else settings.ai_daily_chat_edits


async def runs_used(session: AsyncSession, kind: str) -> int:
    """AI runs of ``kind`` in the last 24 hours (rolling).

    Library-only and sample runs don't count. Neither do runs that failed before
    any tokens were used (a wrong key, say), so fixing the setup doesn't leave
    the company locked out for a day.
    """
    count = await session.scalar(
        select(func.count())
        .select_from(AiRun)
        .where(
            AiRun.kind == kind,
            AiRun.mode == "ai",
            AiRun.created_at > func.now() - dt.timedelta(hours=24),
            or_(AiRun.status != "failed", AiRun.input_tokens + AiRun.output_tokens > 0),
        )
    )
    return int(count or 0)


class UsageTotals(BaseModel):
    runs: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int


async def usage_totals(session: AsyncSession, period: dt.timedelta) -> UsageTotals:
    row = (
        await session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(AiRun.input_tokens), 0),
                func.coalesce(func.sum(AiRun.output_tokens), 0),
                func.coalesce(func.sum(AiRun.cache_read_tokens), 0),
                func.coalesce(func.sum(AiRun.cache_write_tokens), 0),
            ).where(AiRun.mode == "ai", AiRun.created_at > func.now() - period)
        )
    ).one()
    return UsageTotals(
        runs=int(row[0]),
        input_tokens=int(row[1]),
        output_tokens=int(row[2]),
        cache_read_tokens=int(row[3]),
        cache_write_tokens=int(row[4]),
    )


async def mark_interrupted(session: AsyncSession) -> None:
    await session.execute(
        update(AiRun)
        .where(AiRun.status == "running", AiRun.created_at < func.now() - RUN_TIMEOUT)
        .values(
            status="interrupted",
            stage=None,
            finished_at=func.now(),
            error_code="interrupted",
            error_message=INTERRUPTED_MESSAGE,
        )
        .execution_options(synchronize_session=False)
    )


# ---------------------------------------------------------------- start


def _role_facts(interview: Interview, plan: dict[str, Any]) -> dict[str, Any]:
    """Family, level, length, title and location for prompts and library drafts.

    The interview's columns always hold a valid family and level (the plan's,
    when valid), so they are used instead of the raw draft.
    """
    role = as_dict(plan.get("role"))
    minutes = role.get("duration_min")
    title = role.get("title")
    location = role.get("location")
    return {
        "family": interview.role_family,
        "level": interview.level,
        "duration_min": minutes if isinstance(minutes, int) and 10 <= minutes <= 45 else 25,
        "title": title.strip() if isinstance(title, str) and title.strip() else interview.title,
        "location": location if isinstance(location, str) and location.strip() else None,
    }


def library_result(interview: Interview, plan: dict[str, Any]) -> dict[str, Any]:
    """A draft from the starter library, as proposed changes (D21: "Made without AI")."""
    facts = _role_facts(interview, plan)
    built, notes = library_draft(
        family=RoleFamily(facts["family"]),
        level=RoleLevel(facts["level"]),
        duration_min=facts["duration_min"],
        title=facts["title"],
        job_description=interview.job_description or "",
        location=facts["location"],
    )
    proposed = base_plan(plan)
    data = built.model_dump(mode="json")
    for key in ("competencies", "questions", "screening"):
        proposed[key] = data[key]
    changes = diff_plans(plan, proposed)
    return {"changes": [c.model_dump(mode="json") for c in changes], "notes": notes}


async def start_run(
    tx: OrgTx,
    interview: Interview,
    *,
    kind: str,
    settings: ApiSettings,
    availability: AiAvailability,
    message: str | None = None,
) -> AiRun:
    """Checks, then the run row. Load ``interview`` FOR UPDATE: one run at a time."""
    session = tx.session
    if interview.status == "closed":
        raise api_error(409, "closed", "This interview is closed and can't be edited.")
    await mark_interrupted(session)
    active = await session.scalar(
        select(AiRun.id)
        .where(AiRun.interview_id == interview.id, AiRun.status == "running")
        .limit(1)
    )
    if active is not None:
        raise api_error(
            409,
            "run_active",
            "The assistant is still working on this interview. Wait for it to finish.",
            run_id=str(active),
        )
    mode = availability.mode
    if kind == "chat" and mode == "library_only":
        raise api_error(503, "ai_not_configured", f"AI isn't set up. {availability.reason}")
    if mode == "ai":
        limit = daily_limit(settings, kind)
        if await runs_used(session, kind) >= limit:
            what = "AI drafts" if kind == "draft" else "AI chat edits"
            raise api_error(
                429,
                "ai_limit_reached",
                f"Your company has used its {limit} {what} for the last 24 hours. "
                "More become available as earlier ones pass the 24-hour mark.",
                limit=limit,
            )
    jd = interview.job_description or ""
    if kind == "draft" and len(jd.strip()) < MIN_JD_CHARS:
        raise api_error(
            422,
            "jd_too_short",
            f"Paste the job description first (at least {MIN_JD_CHARS} characters).",
        )

    plan = interview.draft_plan if isinstance(interview.draft_plan, dict) else {}
    result: dict[str, Any] = {}
    if kind == "draft":
        result["jd_findings"] = [f.model_dump(mode="json") for f in check_jd(jd)]
    run = AiRun(
        org_id=tx.org_id,
        interview_id=interview.id,
        user_id=tx.auth.user_id,
        kind=kind,
        mode=mode,
        status="running",
        stage=DRAFT_FIRST_STAGE if kind == "draft" else CHAT_FIRST_STAGE,
        model_requested=(
            settings.ai_model if mode == "ai" else FAKE_MODEL_NAME if mode == "fake" else None
        ),
        prompt_version=PROMPT_VERSIONS[kind] if mode != "library_only" else None,
        effort=(DRAFT_EFFORT if kind == "draft" else CHAT_EFFORT) if mode == "ai" else None,
        message=message,
        base_plan=plan,
        base_revision=interview.draft_revision,
        result=result,
    )
    if mode == "library_only":
        run.result = {**result, **library_result(interview, plan)}
        run.status = "done"
        run.stage = None
        run.finished_at = func.now()
    session.add(run)
    await session.flush()
    await session.refresh(run)
    return run


# ---------------------------------------------------------------- run (background)


def build_call(
    *,
    kind: str,
    facts: dict[str, Any],
    plan: dict[str, Any],
    job_description: str,
    message: str | None,
    history: list[tuple[str, str]],
) -> ModelCall:
    family = RoleFamily(facts["family"])
    band = LEVEL_BAND[RoleLevel(facts["level"])]
    context = {**facts, "job_description": job_description, "plan": plan, "message": message}
    system = list(system_blocks(family, band))
    if kind == "draft":
        word_list = [f.text for f in check_jd(job_description)]
        return ModelCall(
            kind="draft",
            system=system,
            user=draft_message(plan, job_description, word_list),
            output=AiDraft,
            effort=DRAFT_EFFORT,
            max_tokens=DRAFT_MAX_TOKENS,
            stages=list(DRAFT_STAGES),
            first_stage=DRAFT_FIRST_STAGE,
            context=context,
        )
    return ModelCall(
        kind="chat",
        system=system,
        user=chat_message(plan, job_description, message or "", history),
        output=AiChatReply,
        effort=CHAT_EFFORT,
        max_tokens=CHAT_MAX_TOKENS,
        stages=list(CHAT_STAGES),
        first_stage=CHAT_FIRST_STAGE,
        context=context,
    )


async def chat_history(session: AsyncSession, run: AiRun) -> list[tuple[str, str]]:
    """The last few finished chat turns for this interview, oldest first."""
    rows = await session.scalars(
        select(AiRun)
        .where(
            AiRun.interview_id == run.interview_id,
            AiRun.kind == "chat",
            AiRun.status == "done",
            AiRun.id != run.id,
            AiRun.created_at < run.created_at,
        )
        .order_by(AiRun.created_at.desc())
        .limit(CHAT_HISTORY_TURNS)
    )
    turns = [(r.message or "", str(as_dict(r.result).get("reply") or "")) for r in rows]
    return list(reversed(turns))


def ai_findings(
    found: list[AiBiasFinding], job_description: str, known: list[JdFinding]
) -> list[dict[str, Any]]:
    """The AI's wording warnings that quote the job description (D28).

    A finding whose words aren't in the job description can't be checked or
    highlighted, so it is dropped; so is one the word list already flagged.
    """
    taken = [(f.start, f.end) for f in known]
    out: list[dict[str, Any]] = []
    for finding in found:
        words = finding.text.split()
        if not words or len(finding.text.strip()) < 3:
            continue
        pattern = r"\s+".join(re.escape(w) for w in words)
        match = re.search(pattern, job_description, re.IGNORECASE)
        if match is None:
            continue
        start, end = match.span()
        if any(start < e and s < end for s, e in taken):
            continue
        taken.append((start, end))
        out.append(
            {
                "text": match.group(0),
                "start": start,
                "end": end,
                "why": finding.why.strip()[:400],
                "suggestion": finding.suggestion.strip()[:400],
            }
        )
        if len(out) >= MAX_AI_FINDINGS:
            break
    return out


def assemble_result(
    parsed: AiDraft | AiChatReply,
    *,
    plan: dict[str, Any],
    job_description: str,
    origin: AiOrigin,
) -> dict[str, Any]:
    library = load_library()
    if isinstance(parsed, AiDraft):
        _, changes, notes = assemble_draft(parsed, current=plan, library=library, origin=origin)
        analysis = parsed.jd_analysis
        return {
            "changes": [c.model_dump(mode="json") for c in changes],
            "notes": notes,
            "analysis": analysis.model_dump(mode="json", exclude={"bias_findings"}),
            "ai_findings": ai_findings(
                analysis.bias_findings, job_description, check_jd(job_description)
            ),
        }
    chat_changes, chat_notes = assemble_chat(parsed, current=plan, library=library, origin=origin)
    return {
        "changes": [c.model_dump(mode="json") for c in chat_changes],
        "notes": chat_notes,
        "reply": parsed.reply.strip()[:2000],
    }


async def _finish(
    sessions: SessionMaker,
    org_id: uuid.UUID,
    run_id: uuid.UUID,
    *,
    status: str,
    usage: Usage,
    model_served: str | None = None,
    request_id: str | None = None,
    result: dict[str, Any] | None = None,
    error: tuple[str, str] | None = None,
) -> None:
    async with tenant_session(sessions, org_id) as session:
        run = await session.get(AiRun, run_id, with_for_update=True)
        if run is None or run.status != "running":  # interrupted meanwhile, or deleted
            return
        run.status = status
        run.stage = None
        run.finished_at = func.now()
        run.input_tokens = usage.input_tokens
        run.output_tokens = usage.output_tokens
        run.cache_read_tokens = usage.cache_read_tokens
        run.cache_write_tokens = usage.cache_write_tokens
        run.model_served = model_served
        run.request_id = request_id
        if result is not None:
            run.result = {**as_dict(run.result), **result}
        if error is not None:
            run.error_code, run.error_message = error


async def execute_run(state: Any, run_id: uuid.UUID, org_id: uuid.UUID) -> None:
    """Background task: call the model and store the proposed changes."""
    sessions: SessionMaker = state.sessions
    settings: ApiSettings = state.settings
    async with tenant_session(sessions, org_id) as session:
        run = await session.get(AiRun, run_id)
        if run is None or run.status != "running":
            return
        interview = await session.get(Interview, run.interview_id)
        if interview is None:
            return
        plan = as_dict(run.base_plan)
        job_description = interview.job_description or ""
        call = build_call(
            kind=run.kind,
            facts=_role_facts(interview, plan),
            plan=plan,
            job_description=job_description,
            message=run.message,
            history=await chat_history(session, run) if run.kind == "chat" else [],
        )
        prompt_version = run.prompt_version or PROMPT_VERSIONS[run.kind]
        mode = run.mode

    async def on_stage(label: str) -> None:
        async with tenant_session(sessions, org_id) as s:
            await s.execute(
                update(AiRun)
                .where(AiRun.id == run_id, AiRun.status == "running")
                .values(stage=label)
                .execution_options(synchronize_session=False)
            )

    try:
        reply = await plan_model(state, settings, mode).run(call, on_stage)
    except ModelError as exc:
        await _finish(
            sessions,
            org_id,
            run_id,
            status=exc.status,
            usage=exc.usage,
            error=(exc.code, exc.message),
        )
        return
    except Exception:
        log.exception("assistant run %s failed", run_id)
        await _finish(
            sessions,
            org_id,
            run_id,
            status="failed",
            usage=Usage(),
            error=("ai_error", FAILED_MESSAGE),
        )
        return

    origin = AiOrigin(
        model=reply.model_served[:80] or "unknown",
        prompt_version=prompt_version,
        run_id=str(run_id),
    )
    try:
        result = assemble_result(
            reply.parsed, plan=plan, job_description=job_description, origin=origin
        )
    except Exception:
        log.exception("assistant run %s: could not use the reply", run_id)
        await _finish(
            sessions,
            org_id,
            run_id,
            status="failed",
            usage=reply.usage,
            model_served=reply.model_served,
            request_id=reply.request_id,
            error=("bad_output", "The AI's reply couldn't be turned into changes. Try again."),
        )
        return
    await _finish(
        sessions,
        org_id,
        run_id,
        status="done",
        usage=reply.usage,
        model_served=reply.model_served,
        request_id=reply.request_id,
        result=result,
    )


# ---------------------------------------------------------------- apply (D26)


def run_changes(run: AiRun) -> list[Change]:
    return [Change.model_validate(c) for c in as_list(as_dict(run.result).get("changes"))]


def decision_map(run: AiRun) -> dict[str, str]:
    return {
        str(d.get("change_id")): str(d.get("status"))
        for d in as_list(run.decisions)
        if isinstance(d, dict)
    }


async def apply_run(
    tx: OrgTx,
    interview: Interview,
    run: AiRun,
    *,
    revision: int,
    accept: list[str],
    reject: list[str],
) -> dict[str, int]:
    """Apply accepted changes and record every decision. Load both rows FOR UPDATE.

    Changes already decided are skipped, so a double click does nothing twice.
    Returns how many were applied, stale (the target changed meanwhile) and rejected.
    """
    if run.status != "done":
        raise api_error(409, "run_not_done", "This run has no suggestions to apply.")
    changes = run_changes(run)
    known = {c.id for c in changes}
    accept_ids, reject_ids = set(accept), set(reject)
    if (accept_ids | reject_ids) - known:
        raise api_error(422, "unknown_change", "Some of these suggestions don't exist.")
    if accept_ids & reject_ids:
        raise api_error(
            422, "accept_and_reject", "A suggestion can't be both accepted and rejected."
        )
    decided = decision_map(run)
    earlier = [c for c in changes if decided.get(c.id) == ChangeOutcome.APPLIED.value]
    to_apply = [c for c in changes if c.id in accept_ids and c.id not in decided]
    to_reject = [c for c in changes if c.id in reject_ids and c.id not in decided]

    by = str(tx.auth.user_id)
    at = dt.datetime.now(dt.UTC).isoformat()
    new: list[dict[str, Any]] = []
    counts = {"applied": 0, "stale": 0, "rejected": 0}
    if to_apply:
        plan, outcomes = apply_changes(
            interview.draft_plan, to_apply, base=run.base_plan, earlier=earlier
        )
        if any(o is ChangeOutcome.APPLIED for o in outcomes.values()):
            await save_draft(
                tx.session,
                interview,
                user_id=tx.auth.user_id,
                revision=revision,
                plan=plan,
                department=interview.department,
                job_description=interview.job_description,
            )
        for change in to_apply:
            status = outcomes[change.id].value
            counts[status] += 1
            new.append({"change_id": change.id, "status": status, "by": by, "at": at})
    for change in to_reject:
        counts["rejected"] += 1
        new.append({"change_id": change.id, "status": "rejected", "by": by, "at": at})
    if new:
        run.decisions = [*as_list(run.decisions), *new]
        await tx.session.flush()
    return counts
