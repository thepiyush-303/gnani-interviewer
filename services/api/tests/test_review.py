"""Scorecard, integrity notes and the decision (DEMO_PLAN.md D4-D5)."""

# ruff: noqa: F811  (fixtures are imported and used as arguments)

from __future__ import annotations

import httpx
from tests.conftest import ClientFactory, Db
from tests.test_recording import actions, interview_started
from tests.test_voice import (  # noqa: F401 (pytest fixtures)
    SPEECH,
    join,
    livekit,
    make,
    voice_app,
    worker,
)

from interviewer_common.evaluation.golden import STRONG


async def test_scorecard_decision_override_and_integrity(
    make: ClientFactory, db: Db, worker: httpx.AsyncClient
) -> None:
    team, iv, cand, token = await interview_started(make, db)
    sid = (await join(cand, token))["session"]["id"]
    base = f"/internal/v1/voice/sessions/{sid}"
    script = (await worker.post(f"{base}/begin", json={"speech": SPEECH})).json()
    seq = 0
    for q in script["questions"]:
        qid = q["id"]
        for line in (
            {"speaker": "agent", "kind": "question", "text": q["text"]},
            {"speaker": "candidate", "kind": "answer", "text": STRONG.get(qid, ["Not sure."])[0]},
        ):
            r = await worker.post(
                f"{base}/utterances",
                json={**line, "seq": seq, "question_id": qid, "started_ms": seq * 30_000},
            )
            assert r.status_code == 200
            seq += 1
    await worker.post(
        f"{base}/events",
        json={"type": "integrity_flag", "clock_ms": 90_000, "payload": {"reason": "gaming"}},
    )
    await cand.post(
        "/v1/candidate/proctor/events",
        json={
            "token": token,
            "events": [
                {"type": "focus_lost", "clock_ms": 50_000, "payload": {"duration_ms": 4000}}
            ],
        },
    )
    r = await worker.post(
        f"{base}/end", json={"status": "completed", "reason": "finished", "clock_ms": 1_500_000}
    )
    assert r.status_code == 200

    url = f"/v1/interviews/{iv}/sessions/{sid}"
    rec = team["recruiter"]
    review = (await rec.get(f"{url}/review")).json()
    card = review["evaluation"]["result"]
    assert review["versions"] == [1] and review["evaluation"]["evaluator"] == "rules-v1"
    assert card["band"] == "strong_advance" and card["coverage"] == 1.0
    assert all(c["status"] == "rated" for c in card["competencies"])
    assert all(e["verified"] for c in card["competencies"] for e in c["evidence"])
    flags = [f["type"] for f in review["integrity"]["flags"]]
    assert flags == ["focus_lost", "integrity_flag"]  # in time order
    assert review["decision"] is None

    # A person decides, with a reason; overrides keep the evaluator's own scores.
    r = await rec.post(
        f"{url}/decision", json={"decision": "advance", "reason": "Strong ownership."}
    )
    assert r.status_code == 200 and r.json()["decision"]["decision"] == "advance"
    assert (
        await rec.post(f"{url}/decision", json={"decision": "advance", "reason": ""})
    ).status_code == 422
    r = await rec.post(
        f"{url}/overrides",
        json={"competency_id": "system_design", "score": 2, "reason": "No capacity numbers."},
    )
    body = r.json()
    assert body["overall"] < card["overall"] and body["overrides"][0]["ai_score"] == 4
    assert body["evaluation"]["result"]["overall"] == card["overall"]
    r = await rec.post(f"{url}/integrity-ack")
    assert r.json()["integrity"]["acknowledged_at"] is not None
    r = await rec.post(f"{url}/evaluate")
    assert r.json()["versions"] == [1, 2]
    assert {
        "interview.decision_made",
        "interview.score_overridden",
        "interview.re_evaluated",
    } <= set(actions(db, sid))

    # The candidates list carries the headline: band after overrides, flags, decision.
    rows = (await rec.get(f"/v1/interviews/{iv}/candidates")).json()["candidates"]
    attempt = next(a for c in rows for a in c["attempts"] if a["id"] == sid)
    assert attempt["overall"] == body["overall"] and attempt["band"]
    assert attempt["flags"] == 2 and attempt["decision"] == "advance"

    # Calibration counts the change and its direction (only numbers, so Viewers may see it).
    cal = (await team["viewer"].get("/v1/evaluation/quality")).json()["calibration"]
    assert cal["evaluated"] == 1 and cal["overrides"] == 1 and cal["lowered"] == 1

    # Viewers see none of it.
    rows = (await team["viewer"].get(f"/v1/interviews/{iv}/candidates")).json()["candidates"]
    attempt = next(a for c in rows for a in c["attempts"] if a["id"] == sid)
    assert attempt["band"] is None and attempt["flags"] is None
    assert (await team["viewer"].get(f"{url}/review")).status_code == 403
    assert (
        await team["viewer"].post(
            f"{url}/decision", json={"decision": "reject", "reason": "nope nope"}
        )
    ).status_code == 403


async def test_evaluation_quality(make: ClientFactory, db: Db) -> None:
    team, *_ = await interview_started(make, db)
    r = await team["viewer"].get("/v1/evaluation/quality")
    assert r.status_code == 200
    body = r.json()
    assert body["golden"]["kappa"] > 0.8
    assert all(s["passed"] for s in body["golden"]["swaps"])
    assert body["calibration"]["evaluated"] == 0 and body["calibration"]["override_rate"] is None
