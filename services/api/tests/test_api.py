from __future__ import annotations

from typing import Any

import httpx
import pytest

from interviewer_api.main import create_app
from interviewer_api.settings import ApiSettings
from interviewer_common.library import build_plan_from_template
from interviewer_common.schema_export import interview_plan_schema


def template_plan() -> dict[str, Any]:
    return build_plan_from_template("backend_engineer_sde2").model_dump(mode="json")


async def test_healthz(client: httpx.AsyncClient) -> None:
    r = await client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


async def test_readyz_with_database(client: httpx.AsyncClient) -> None:
    r = await client.get("/readyz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "database": "ok"}


async def test_readyz_without_database(settings: ApiSettings) -> None:
    broken = settings.model_copy(
        update={"database_url_app": "postgresql+asyncpg://nobody:x@127.0.0.1:1/none"}
    )
    app = create_app(broken)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        r = await c.get("/readyz")
    await app.state.engine.dispose()
    assert r.status_code == 503
    assert r.json() == {"status": "unavailable", "database": "error"}


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("/v1/library/templates", 3),
        ("/v1/library/competencies", 18),
        ("/v1/library/competencies?family=core", 6),
        ("/v1/library/competencies?family=customer_support", 5),
        ("/v1/library/competencies?band=senior", 11),
        ("/v1/library/questions?competency=ownership", 2),
        ("/v1/library/screening", 6),
    ],
)
async def test_library(client: httpx.AsyncClient, url: str, expected: int) -> None:
    r = await client.get(url)
    assert r.status_code == 200
    assert len(r.json()) == expected


async def test_library_rejects_unknown_family(client: httpx.AsyncClient) -> None:
    r = await client.get("/v1/library/competencies?family=astronauts")
    assert r.status_code == 422


async def test_schema_endpoint(client: httpx.AsyncClient) -> None:
    r = await client.get("/v1/schema/interview-plan")
    assert r.json() == interview_plan_schema()


async def test_from_template(client: httpx.AsyncClient) -> None:
    r = await client.post(
        "/v1/interview-plans/from-template", json={"template_id": "graduate_engineer_trainee"}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["report"] == {"ok": True, "issues": []}
    assert body["plan"]["role"]["level"] == "fresher"


async def test_from_unknown_template(client: httpx.AsyncClient) -> None:
    r = await client.post("/v1/interview-plans/from-template", json={"template_id": "nope"})
    assert r.status_code == 404


async def test_validate_clean_plan(client: httpx.AsyncClient) -> None:
    r = await client.post("/v1/interview-plans/validate", json=template_plan())
    assert r.status_code == 200
    assert r.json() == {"ok": True, "issues": []}


async def test_validate_flags_protected_question(client: httpx.AsyncClient) -> None:
    plan = template_plan()
    plan["questions"][0]["text"] = "How old are you?"
    r = await client.post("/v1/interview-plans/validate", json=plan)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False
    issue = next(i for i in body["issues"] if i["code"] == "protected_topic")
    assert issue["severity"] == "error"
    assert issue["path"] == "questions[0].text"


async def test_validate_rejects_malformed_plan(client: httpx.AsyncClient) -> None:
    r = await client.post("/v1/interview-plans/validate", json={"role": {}})
    assert r.status_code == 422


async def test_openapi_has_one_interview_plan_schema(client: httpx.AsyncClient) -> None:
    schemas = (await client.get("/openapi.json")).json()["components"]["schemas"]
    assert "InterviewPlan" in schemas
    assert not any(name.startswith("InterviewPlan-") for name in schemas)


async def test_cors_allows_the_web_app(client: httpx.AsyncClient) -> None:
    r = await client.options(
        "/v1/library/templates",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"},
    )
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3000"
