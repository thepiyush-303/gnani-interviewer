"""How trustworthy the evaluator is (DEMO_PLAN.md D6, idea.md §6.11).

Two views:
- the golden set: hand-scored sample answers, adversarial cases and counterfactual swaps
  (same answer, different name, gender words or university), run through the evaluator;
- calibration from this company's own interviews: how scores spread per competency and
  how often people changed them, and which way.

Only counts, no candidate's words, so anyone who can read interviews may see it.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from functools import cache
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy import select

from interviewer_api.deps import Auth, org_transaction
from interviewer_api.models import ScoreOverride, SessionEvaluation
from interviewer_api.permissions import Permission
from interviewer_api.routes.interviews import ERRORS
from interviewer_api.security import require_trusted_origin
from interviewer_common.evaluation import quality
from interviewer_common.evaluation.quality import QualityReport

router = APIRouter(
    prefix="/v1/evaluation",
    tags=["evaluation"],
    dependencies=[Depends(require_trusted_origin)],
)


class CompetencySpread(BaseModel):
    competency_id: str
    name: str
    scores: dict[str, int]
    """"1".."4", plus "insufficient_evidence" and "not_assessed"."""
    mean: float | None
    overrides: int
    raised: int
    lowered: int


class Calibration(BaseModel):
    evaluated: int
    """Attempts with a scorecard (their latest version)."""
    bands: dict[str, int]
    competencies: list[CompetencySpread]
    rated_scores: int
    overrides: int
    raised: int
    lowered: int
    override_rate: float | None


class QualityOut(BaseModel):
    golden: QualityReport
    calibration: Calibration


@cache
def _golden() -> QualityReport:
    # The golden set and the evaluator are fixed in code, so the answer never changes.
    return quality.run()


@router.get("/quality", response_model=QualityOut, responses=ERRORS)
async def evaluation_quality(request: Request, auth: Auth) -> QualityOut:
    golden = await run_in_threadpool(_golden)
    async with org_transaction(request, auth, Permission.INTERVIEWS_READ) as tx:
        latest: dict[Any, dict[str, Any]] = {}
        for sid, result in await tx.session.execute(
            select(SessionEvaluation.session_id, SessionEvaluation.result).order_by(
                SessionEvaluation.version
            )
        ):
            latest[sid] = result
        overrides = (await tx.session.scalars(select(ScoreOverride))).all()

    bands: Counter[str] = Counter()
    names: dict[str, str] = {}
    spread: dict[str, Counter[str]] = defaultdict(Counter)
    for card in latest.values():
        bands[card.get("band", "incomplete")] += 1
        for c in card.get("competencies", []):
            names.setdefault(c["competency_id"], c["name"])
            key = str(c["score"]) if c.get("status") == "rated" else c.get("status", "not_assessed")
            spread[c["competency_id"]][key] += 1

    moved: dict[str, Counter[str]] = defaultdict(Counter)
    for o in overrides:
        if o.ai_score is None or o.score > o.ai_score:
            moved[o.competency_id]["raised"] += 1
        elif o.score < o.ai_score:
            moved[o.competency_id]["lowered"] += 1
        moved[o.competency_id]["total"] += 1

    rows: list[CompetencySpread] = []
    for cid, counts in sorted(spread.items(), key=lambda kv: names.get(kv[0], kv[0])):
        rated = [(int(k), n) for k, n in counts.items() if k.isdigit()]
        total = sum(n for _, n in rated)
        rows.append(
            CompetencySpread(
                competency_id=cid,
                name=names.get(cid, cid),
                scores=dict(counts),
                mean=round(sum(k * n for k, n in rated) / total, 2) if total else None,
                overrides=moved[cid]["total"],
                raised=moved[cid]["raised"],
                lowered=moved[cid]["lowered"],
            )
        )
    rated_scores = sum(n for c in spread.values() for k, n in c.items() if k.isdigit())
    raised = sum(m["raised"] for m in moved.values())
    lowered = sum(m["lowered"] for m in moved.values())
    return QualityOut(
        golden=golden,
        calibration=Calibration(
            evaluated=len(latest),
            bands=dict(bands),
            competencies=rows,
            rated_scores=rated_scores,
            overrides=len(overrides),
            raised=raised,
            lowered=lowered,
            override_rate=round(len(overrides) / rated_scores, 3) if rated_scores else None,
        ),
    )
