"""Interview Plan schema and stateless checks (decisions.md Q1, Q5)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from interviewer_common.library import LibraryError, build_plan_from_template, load_library
from interviewer_common.plan import InterviewPlan, ValidationReport, validate_report
from interviewer_common.schema_export import interview_plan_schema

router = APIRouter(tags=["interview-plans"])


class FromTemplateRequest(BaseModel):
    template_id: str
    duration_min: int | None = Field(default=None, ge=10, le=45)


class PlanWithReport(BaseModel):
    plan: InterviewPlan
    report: ValidationReport


@router.get("/v1/schema/interview-plan")
async def get_interview_plan_schema() -> dict[str, Any]:
    """JSON Schema for Interview Plan v1 (also used for LLM structured outputs in Phase 1)."""
    return interview_plan_schema()


@router.post("/v1/interview-plans/validate", response_model=ValidationReport)
async def validate_interview_plan(plan: InterviewPlan) -> ValidationReport:
    """Run cross-field validation and the question linter. ``ok`` is false if any error exists."""
    return validate_report(plan)


@router.post("/v1/interview-plans/from-template", response_model=PlanWithReport)
async def plan_from_template(body: FromTemplateRequest) -> PlanWithReport:
    if body.template_id not in load_library().templates:
        raise HTTPException(status_code=404, detail=f"unknown template '{body.template_id}'")
    try:
        plan = build_plan_from_template(body.template_id, duration_min=body.duration_min)
    except LibraryError as exc:  # pragma: no cover - library integrity is tested
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return PlanWithReport(plan=plan, report=validate_report(plan))
