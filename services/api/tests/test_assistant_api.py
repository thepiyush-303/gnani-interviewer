"""The interview design assistant (decisions.md Q16: D19-D28).

No test calls Claude: a scripted model stands in for it (``app.state.plan_model``).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr, ValidationError
from tests.conftest import (
    ClientFactory,
    Db,
    _client_factory,
    join_as,
    owner_conn,
    sign_up_company,
)

from interviewer_api.assistant import availability
from interviewer_api.assistant.availability import ai_availability
from interviewer_api.assistant.model import (
    FakeModel,
    ModelCall,
    ModelError,
    ModelRefused,
    ModelReply,
    OnStage,
    Usage,
    fake_draft,
    parse_reply,
)
from interviewer_api.main import create_app
from interviewer_api.settings import ApiSettings
from interviewer_common.assistant.ai_output import AiChatReply, AiDraft

JD = (
    "We are hiring a backend engineer to design and run payment APIs in Python and Postgres. "
    "You will own services end to end, debug production incidents and review code. "
    "We want young, energetic people who are digital natives."
)

Script = AiDraft | AiChatReply | Exception


class ScriptedModel:
    """Answers each call with the next scripted reply (or raises it)."""

    name = "scripted"

    def __init__(self, *replies: Script, usage: Usage | None = None) -> None:
        self.replies = list(replies)
        self.usage = usage or Usage(1200, 800, 1000, 0)
        self.calls: list[ModelCall] = []
        self.stages: list[str] = []

    async def run(self, call: ModelCall, on_stage: OnStage) -> ModelReply:
        self.calls.append(call)
        for label in [call.first_stage, *(label for _, label in call.stages)]:
            self.stages.append(label)
            await on_stage(label)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return ModelReply(
            parsed=reply, model_served="claude-opus-5-5", usage=self.usage, request_id="req_1"
        )


def draft_reply(**jd_analysis: Any) -> AiDraft:
    """A realistic reply: library picks plus one custom question (from the sample model)."""
    draft = fake_draft(
        {
            "family": "software_engineering",
            "level": "sde2",
            "duration_min": 25,
            "title": "Backend Engineer",
            "job_description": JD,
        }
    )
    data = draft.model_dump(mode="json")
    data["jd_analysis"] |= {"summary": "Backend payments engineer.", **jd_analysis}
    data["notes"] = ["Check the weights."]
    return AiDraft.model_validate(data)


def chat_reply(text: str, changes: list[dict[str, Any]]) -> AiChatReply:
    return AiChatReply.model_validate({"reply": text, "changes": changes})


def role_change(**fields: Any) -> dict[str, Any]:
    return {
        "op": "replace",
        "section": "role",
        "target_id": None,
        "competency": None,
        "question": None,
        "screening_id": None,
        "role": {"title": None, "level": None, "duration_min": None, **fields},
        "settings": None,
        "reason": "Asked for it.",
    }


# ---------------------------------------------------------------- fixtures


AppFactory = Callable[..., FastAPI]


@pytest.fixture
async def make_app(settings: ApiSettings) -> AsyncIterator[AppFactory]:
    apps: list[FastAPI] = []

    def make(model: Any = None, **overrides: Any) -> FastAPI:
        application = create_app(settings.model_copy(update={"ai_mode": "off", **overrides}))
        application.state.plan_model = model
        apps.append(application)
        return application

    yield make
    for application in apps:
        await application.state.engine.dispose()


async def clients_for(application: FastAPI) -> tuple[AsyncIterator[ClientFactory], ClientFactory]:
    factories = _client_factory(application)
    make = await factories.__anext__()
    return factories, make


AiAdmin = Callable[..., Any]


@pytest.fixture
async def ai_admin(make_app: AppFactory, db: Db) -> AsyncIterator[AiAdmin]:
    """An app with AI "on" (a key in the settings): a signed-up admin, and more clients."""
    gens: list[AsyncIterator[ClientFactory]] = []

    async def make(model: Any = None, **overrides: Any) -> tuple[httpx.AsyncClient, ClientFactory]:
        settings = {"ai_mode": "auto", "anthropic_api_key": SecretStr("test-key"), **overrides}
        application = make_app(model, **settings)
        gen, factory = await clients_for(application)
        gens.append(gen)
        client = factory()
        await sign_up_company(client, db)
        return client, factory

    yield make
    for gen in gens:
        await gen.aclose()


async def new_interview(
    client: httpx.AsyncClient, *, job_description: str | None = JD, template: bool = False
) -> dict[str, Any]:
    body: dict[str, Any] = {"title": "Backend Engineer", "job_description": job_description}
    if template:
        body["template_id"] = "backend_engineer_sde2"
    else:
        body |= {"family": "software_engineering", "level": "sde2", "duration_min": 25}
    r = await client.post("/v1/interviews", json=body)
    assert r.status_code == 201, r.text
    detail: dict[str, Any] = r.json()
    return detail


async def start_draft(client: httpx.AsyncClient, interview_id: str) -> httpx.Response:
    return await client.post(f"/v1/interviews/{interview_id}/assistant/draft")


async def get_run(client: httpx.AsyncClient, interview_id: str, run_id: str) -> dict[str, Any]:
    r = await client.get(f"/v1/interviews/{interview_id}/assistant/runs/{run_id}")
    assert r.status_code == 200, r.text
    run: dict[str, Any] = r.json()
    return run


async def apply(
    client: httpx.AsyncClient,
    interview_id: str,
    run_id: str,
    *,
    revision: int,
    accept: list[str] = (),  # type: ignore[assignment]
    reject: list[str] = (),  # type: ignore[assignment]
) -> httpx.Response:
    return await client.post(
        f"/v1/interviews/{interview_id}/assistant/runs/{run_id}/apply",
        json={"revision": revision, "accept": list(accept), "reject": list(reject)},
    )


def audit_actions(db: Db, interview_id: str) -> list[tuple[str, dict[str, Any]]]:
    with owner_conn(db) as conn:
        rows = conn.execute(
            "SELECT action, metadata FROM audit_logs WHERE target_id = %s AND action LIKE 'ai.%%' "
            "ORDER BY created_at, id",
            (interview_id,),
        ).fetchall()
    return [(r[0], r[1] or {}) for r in rows]


# ---------------------------------------------------------------- availability and settings


def test_availability_modes(settings: ApiSettings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setattr(availability, "_sign_in_found", lambda: False)
    base = settings.model_copy(update={"anthropic_api_key": None})
    assert ai_availability(base.model_copy(update={"ai_mode": "off"})).mode == "library_only"
    assert ai_availability(base.model_copy(update={"ai_mode": "fake"})).mode == "fake"
    nothing = ai_availability(base.model_copy(update={"ai_mode": "auto"}))
    assert nothing.mode == "library_only" and "ant auth login" in nothing.reason
    keyed = base.model_copy(update={"ai_mode": "auto", "anthropic_api_key": SecretStr("k")})
    assert ai_availability(keyed).mode == "ai"
    blank = base.model_copy(update={"ai_mode": "auto", "anthropic_api_key": SecretStr("  ")})
    assert ai_availability(blank).mode == "library_only"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")
    assert ai_availability(base.model_copy(update={"ai_mode": "auto"})).mode == "ai"
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.setattr(availability, "_sign_in_found", lambda: True)
    signed_in = ai_availability(base.model_copy(update={"ai_mode": "auto"}))
    assert signed_in.mode == "ai" and "ant auth login" in signed_in.reason


def test_sample_replies_refused_in_production(settings: ApiSettings) -> None:
    with pytest.raises(ValidationError, match="AI_MODE=fake"):
        ApiSettings(
            **{**settings.model_dump(), "environment": "prod", "ai_mode": "fake"},
        )


def test_parse_reply_rejects_bad_output() -> None:
    call = ModelCall(
        kind="chat",
        system=[],
        user="",
        output=AiChatReply,
        effort="medium",
        max_tokens=10,
        stages=[],
        first_stage="",
    )
    assert parse_reply(call, '{"reply": "ok", "changes": []}', Usage()).reply == "ok"  # type: ignore[union-attr]
    with pytest.raises(ModelError) as caught:
        parse_reply(call, '{"reply": "ok"}', Usage(5, 6))
    assert caught.value.code == "bad_output" and caught.value.usage.output_tokens == 6


# ---------------------------------------------------------------- without AI (D21, D28)


async def test_library_only_draft_and_apply(make_app: AppFactory, db: Db) -> None:
    gen, make = await clients_for(make_app())
    try:
        admin = make()
        await sign_up_company(admin, db)
        status = (await admin.get("/v1/assistant/status")).json()
        assert status["mode"] == "library_only" and status["model"] is None
        assert status["drafts"] == {"used": 0, "limit": 20, "left": 20}
        assert status["usage_24h"]["runs"] == 0

        checked = (await admin.post("/v1/assistant/jd-check", json={"text": JD})).json()
        assert {f["term_id"] for f in checked["findings"]} >= {"young", "digital_native"}

        d = await new_interview(admin)
        r = await start_draft(admin, d["id"])
        assert r.status_code == 202, r.text
        run = r.json()
        assert run["status"] == "done" and run["mode"] == "library_only"
        assert run["model"] is None and run["prompt_version"] is None
        assert run["base_revision"] == 0 and run["usage"]["input_tokens"] == 0
        assert {f["term_id"] for f in run["jd_findings"]} >= {"young"}
        assert run["changes"] and all(c["decision"] == "pending" for c in run["changes"])
        assert all(c["op"] == "add" for c in run["changes"])  # the draft was blank
        assert all(
            "ai" not in (c["after"] or {}) or c["after"]["ai"] is None for c in run["changes"]
        )

        ids = [c["id"] for c in run["changes"]]
        r = await apply(admin, d["id"], run["id"], revision=0, accept=ids[1:], reject=ids[:1])
        assert r.status_code == 200, r.text
        out = r.json()
        assert (out["applied"], out["stale"], out["rejected"]) == (len(ids) - 1, 0, 1)
        assert out["revision"] == 1
        decisions = {c["id"]: c["decision"] for c in out["run"]["changes"]}
        assert decisions[ids[0]] == "rejected" and decisions[ids[1]] == "applied"

        # Deciding again does nothing (a double click), and nothing is saved twice.
        again = await apply(admin, d["id"], run["id"], revision=1, accept=ids[1:])
        assert again.status_code == 200 and again.json()["applied"] == 0
        assert again.json()["revision"] == 1

        actions = [a for a, _ in audit_actions(db, d["id"])]
        assert actions == ["ai.draft_requested", "ai.changes_applied"]

        r = await admin.post(
            f"/v1/interviews/{d['id']}/assistant/chat", json={"message": "make it shorter"}
        )
        assert r.status_code == 503 and r.json()["detail"]["code"] == "ai_not_configured"
    finally:
        await gen.aclose()


async def test_library_only_draft_needs_a_job_description(make_app: AppFactory, db: Db) -> None:
    gen, make = await clients_for(make_app())
    try:
        admin = make()
        await sign_up_company(admin, db)
        d = await new_interview(admin, job_description="Backend role.")
        r = await start_draft(admin, d["id"])
        assert r.status_code == 422 and r.json()["detail"]["code"] == "jd_too_short"
        r = await start_draft(admin, str(uuid.uuid4()))
        assert r.status_code == 404
    finally:
        await gen.aclose()


# ---------------------------------------------------------------- with AI (scripted)


async def test_ai_draft_end_to_end(ai_admin: AiAdmin, db: Db) -> None:
    reply = draft_reply(
        bias_findings=[
            {"text": "ENERGETIC  people", "why": "Age-coded.", "suggestion": "Drop it."},
            {"text": "rockstar", "why": "Not in the text.", "suggestion": "-"},
            {"text": "young", "why": "Already on the word list.", "suggestion": "-"},
        ]
    )
    model = ScriptedModel(reply)
    admin, _ = await ai_admin(model)
    status = (await admin.get("/v1/assistant/status")).json()
    assert status["mode"] == "ai" and status["model"] == "claude-opus-5-5"

    d = await new_interview(admin, template=True)
    r = await start_draft(admin, d["id"])
    assert r.status_code == 202, r.text
    started = r.json()
    assert started["status"] == "running" and started["mode"] == "ai"
    assert started["stage"] == "Reading the job description"

    run = await get_run(admin, d["id"], started["id"])
    assert run["status"] == "done", run
    assert run["model"] == "claude-opus-5-5" and run["prompt_version"] == "plan-draft@1"
    assert run["usage"] == {
        "input_tokens": 1200,
        "output_tokens": 800,
        "cache_read_tokens": 1000,
        "cache_write_tokens": 0,
    }
    assert model.stages[-1] == "Finishing up"
    call = model.calls[0]
    assert call.effort == "high" and "<job_description>" in call.user
    assert call.system[-1].get("cache_control") == {"type": "ephemeral"}

    assert run["analysis"]["summary"] == "Backend payments engineer."
    assert [f["text"] for f in run["ai_findings"]] == ["energetic people"]  # quoted, not invented
    found = run["ai_findings"][0]
    assert JD[found["start"] : found["end"]] == "energetic people"
    assert "Check the weights." in run["notes"]

    custom = [c for c in run["changes"] if (c["after"] or {}).get("ai")]
    assert len(custom) == 1 and custom[0]["section"] == "questions"
    origin = custom[0]["after"]["ai"]
    assert origin == {
        "model": "claude-opus-5-5",
        "prompt_version": "plan-draft@1",
        "run_id": run["id"],
        "reviewed": False,
    }
    assert custom[0]["after"]["source"] == "ai_generated"

    r = await apply(admin, d["id"], run["id"], revision=0, accept=[c["id"] for c in run["changes"]])
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["stale"] == 0 and out["applied"] == len(run["changes"])
    codes = {(i["code"], i["severity"]) for i in out["report"]["issues"]}
    assert ("ai_item_unreviewed", "warning") in codes
    assert any(
        (q.get("ai") or {}).get("run_id") == run["id"] for q in out["draft_plan"]["questions"]
    )

    status = (await admin.get("/v1/assistant/status")).json()
    assert status["drafts"]["used"] == 1 and status["usage_24h"]["output_tokens"] == 800
    actions = audit_actions(db, d["id"])
    assert [a for a, _ in actions] == ["ai.draft_requested", "ai.changes_applied"]
    assert actions[0][1]["mode"] == "ai" and actions[1][1]["applied"] == out["applied"]

    runs = (await admin.get(f"/v1/interviews/{d['id']}/assistant/runs")).json()
    assert [x["id"] for x in runs] == [run["id"]]


async def test_stale_revision_and_stale_changes(ai_admin: AiAdmin, db: Db) -> None:
    admin, _ = await ai_admin(ScriptedModel(draft_reply()))
    d = await new_interview(admin)
    run = (await start_draft(admin, d["id"])).json()
    run = await get_run(admin, d["id"], run["id"])
    comps = [c for c in run["changes"] if c["section"] == "competencies"]
    others = [c for c in run["changes"] if c["section"] != "competencies"]

    # Meanwhile, the recruiter adds a competency with the same id by hand.
    plan = d["draft_plan"]
    plan["competencies"] = [comps[0]["after"] | {"name": "My own version"}]
    r = await admin.put(
        f"/v1/interviews/{d['id']}/draft",
        json={"revision": 0, "plan": plan, "department": None, "job_description": JD},
    )
    assert r.status_code == 200 and r.json()["revision"] == 1

    accept = [comps[0]["id"], *(c["id"] for c in others[:2])]
    r = await apply(admin, d["id"], run["id"], revision=0, accept=accept)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "stale_revision"

    r = await apply(admin, d["id"], run["id"], revision=1, accept=accept)
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["applied"], out["stale"]) == (2, 1)
    decisions = {c["id"]: c["decision"] for c in out["run"]["changes"]}
    assert decisions[comps[0]["id"]] == "stale"
    assert out["draft_plan"]["competencies"][0]["name"] == "My own version"

    r = await apply(admin, d["id"], run["id"], revision=2, accept=["c999"])
    assert r.status_code == 422 and r.json()["detail"]["code"] == "unknown_change"


async def test_model_failures_are_recorded(ai_admin: AiAdmin, db: Db) -> None:
    model = ScriptedModel(
        ModelRefused("refused", "The AI declined this request. Try rewording it.", Usage(10, 2)),
        ModelError("too_long", "The AI's answer was too long.", Usage(10, 64_000)),
        RuntimeError("boom"),
    )
    admin, _ = await ai_admin(model)
    d = await new_interview(admin)
    expected = [
        ("refused", "refused", 2),
        ("failed", "too_long", 64_000),
        ("failed", "ai_error", 0),
    ]
    for status, code, output_tokens in expected:
        run = (await start_draft(admin, d["id"])).json()
        run = await get_run(admin, d["id"], run["id"])
        assert (run["status"], run["error_code"]) == (status, code)
        assert run["usage"]["output_tokens"] == output_tokens
        assert run["changes"] == [] and run["error_message"]
        r = await apply(admin, d["id"], run["id"], revision=0, accept=[])
        assert r.status_code == 409 and r.json()["detail"]["code"] == "run_not_done"


async def test_daily_limits(ai_admin: AiAdmin, db: Db) -> None:
    model = ScriptedModel(
        ModelError("ai_auth", "Claude refused the key."),  # no tokens used: doesn't count
        draft_reply(),
        chat_reply("Done.", [role_change(duration_min=30)]),
    )
    admin, _ = await ai_admin(model, ai_daily_drafts=1, ai_daily_chat_edits=1)
    d = await new_interview(admin)
    assert (await start_draft(admin, d["id"])).status_code == 202
    assert (await start_draft(admin, d["id"])).status_code == 202
    r = await start_draft(admin, d["id"])
    assert r.status_code == 429
    assert r.json()["detail"]["code"] == "ai_limit_reached" and r.json()["detail"]["limit"] == 1

    chat = f"/v1/interviews/{d['id']}/assistant/chat"
    assert (await admin.post(chat, json={"message": "make it 30 minutes"})).status_code == 202
    r = await admin.post(chat, json={"message": "and add a question"})
    assert r.status_code == 429
    status = (await admin.get("/v1/assistant/status")).json()
    assert status["drafts"] == {"used": 1, "limit": 1, "left": 0}
    assert status["chat_edits"]["left"] == 0


async def test_chat_edits_and_history(ai_admin: AiAdmin, db: Db) -> None:
    model = ScriptedModel(
        chat_reply("Set it to 30 minutes.", [role_change(duration_min=30)]),
        chat_reply("Moved to senior.", [role_change(level="sde3")]),
    )
    admin, _ = await ai_admin(model)
    d = await new_interview(admin, template=True)
    chat = f"/v1/interviews/{d['id']}/assistant/chat"

    r = await admin.post(chat, json={"message": "make it 30 minutes"})
    assert r.status_code == 202, r.text
    run = await get_run(admin, d["id"], r.json()["id"])
    assert run["status"] == "done" and run["reply"] == "Set it to 30 minutes."
    assert run["message"] == "make it 30 minutes" and run["prompt_version"] == "plan-chat@1"
    [change] = run["changes"]
    assert change["section"] == "role" and change["after"] == {"duration_min": 30}
    r = await apply(admin, d["id"], run["id"], revision=0, accept=[change["id"]])
    assert r.status_code == 200 and r.json()["draft_plan"]["role"]["duration_min"] == 30

    r = await admin.post(chat, json={"message": "make it more senior"})
    run = await get_run(admin, d["id"], r.json()["id"])
    assert model.calls[1].effort == "medium"
    assert "Recruiter: make it 30 minutes\nYou: Set it to 30 minutes." in model.calls[1].user
    level_changes = [c for c in run["changes"] if c["section"] == "role"]
    assert level_changes[0]["after"] == {"level": "sde3"}


async def test_sample_mode_flow(make_app: AppFactory, db: Db) -> None:
    gen, make = await clients_for(make_app(FakeModel(delay_s=0), ai_mode="fake"))
    try:
        admin = make()
        await sign_up_company(admin, db)
        status = (await admin.get("/v1/assistant/status")).json()
        assert status["mode"] == "fake" and "test mode" in status["model"]
        d = await new_interview(admin)
        run = (await start_draft(admin, d["id"])).json()
        run = await get_run(admin, d["id"], run["id"])
        assert run["status"] == "done" and run["mode"] == "fake"
        assert run["model"] == "sample-replies (test mode)"
        assert any((c["after"] or {}).get("ai") for c in run["changes"])
        r = await admin.post(
            f"/v1/interviews/{d['id']}/assistant/chat", json={"message": "make it 30 minutes"}
        )
        chat = await get_run(admin, d["id"], r.json()["id"])
        assert chat["changes"][0]["after"] == {"duration_min": 30}
        # Sample runs never use the daily allowance.
        status = (await admin.get("/v1/assistant/status")).json()
        assert status["drafts"]["used"] == 0 and status["chat_edits"]["used"] == 0
    finally:
        await gen.aclose()


async def test_one_run_at_a_time_and_interrupted_runs(ai_admin: AiAdmin, db: Db) -> None:
    admin, _ = await ai_admin(ScriptedModel(draft_reply()))
    d = await new_interview(admin)
    with owner_conn(db) as conn:
        org_id = conn.execute("SELECT org_id FROM interviews WHERE id = %s", (d["id"],)).fetchone()
        assert org_id is not None
        stuck = conn.execute(
            "INSERT INTO ai_runs (org_id, interview_id, kind, mode, stage) "
            "VALUES (%s, %s, 'draft', 'ai', 'Writing questions') RETURNING id",
            (org_id[0], d["id"]),
        ).fetchone()
        assert stuck is not None
    r = await start_draft(admin, d["id"])
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "run_active" and detail["run_id"] == str(stuck[0])

    # Ten minutes later (say the API restarted mid-run) it no longer blocks.
    with owner_conn(db) as conn:
        conn.execute(
            "UPDATE ai_runs SET created_at = now() - interval '11 minutes' WHERE id = %s",
            (stuck[0],),
        )
    old = await get_run(admin, d["id"], str(stuck[0]))
    assert old["status"] == "interrupted" and old["error_code"] == "interrupted"
    assert (await start_draft(admin, d["id"])).status_code == 202


async def test_permissions_and_isolation(ai_admin: AiAdmin, db: Db) -> None:
    admin, make = await ai_admin(ScriptedModel(draft_reply()))
    d = await new_interview(admin)
    run = (await start_draft(admin, d["id"])).json()

    # Roles without interviews.write can read runs but not start or apply them.
    for role in ("hiring_manager", "viewer"):
        member = make()
        await join_as(admin, member, db, role)
        assert (await start_draft(member, d["id"])).status_code == 403
        r = await member.post(
            f"/v1/interviews/{d['id']}/assistant/chat", json={"message": "shorter please"}
        )
        assert r.status_code == 403
        assert (await apply(member, d["id"], run["id"], revision=0)).status_code == 403
        assert (await get_run(member, d["id"], run["id"]))["id"] == run["id"]
        assert (await member.get("/v1/assistant/status")).status_code == 200

    # Another company sees nothing (row-level security): 404, not 403.
    other = make()
    await sign_up_company(other, db, company="Other Co")
    r = await other.get(f"/v1/interviews/{d['id']}/assistant/runs/{run['id']}")
    assert r.status_code == 404
    r = await other.get(f"/v1/interviews/{d['id']}/assistant/runs")
    assert r.status_code == 404
    assert (await start_draft(other, d["id"])).status_code == 404
    assert (await other.get("/v1/assistant/status")).json()["drafts"]["used"] == 0

    # Signed out: refused.
    anonymous = make()
    r = await anonymous.post("/v1/assistant/jd-check", json={"text": JD})
    assert r.status_code == 401
