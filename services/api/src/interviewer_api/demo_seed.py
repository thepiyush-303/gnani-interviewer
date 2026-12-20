"""Three finished interviews for the demo video (DEMO_PLAN.md D7): `make demo-seed`.

It goes through the same doors as real use: demo sign-in, an interview from the library,
publish, invite, the candidate's consent and device check, Start. Then it plays the voice
worker's part through the worker's own internal endpoints (begin, transcript lines, events,
end), so the real evaluator scores each interview when it ends.

The answers come from the golden set (interviewer_common.evaluation.golden), so the scores
are the ones the Evaluation quality page reports. There is no audio or video: the transcript,
scorecard and integrity notes are real; the recording panel says no audio arrived.
"""

from __future__ import annotations

import argparse
import asyncio
import secrets
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from interviewer_api.settings import ApiSettings
from interviewer_common.evaluation.golden import AVERAGE, STRONG, TEMPLATE, WEAK

SPEECH = {
    "mode": "fake",
    "stt_model": "demo seed",
    "tts_model": "demo seed",
    "voice": "demo seed",
    "language": "en-IN",
}
PREFLIGHT = {
    "browser_ok": True,
    "mic_ok": True,
    "speaker_ok": True,
    "network": {"rtt_ms": 35, "jitter_ms": 3, "failed": 0, "samples": 10},
    "headphones": True,
    "prefs": {"captions": True, "slower_speech": False, "extra_thinking_time": False},
    "proctoring": {
        "camera_ok": True,
        "screen_ok": True,
        "display_surface": "monitor",
        "extended_display": False,
        "calibrated": True,
        "agreed": True,
    },
}
WARMUP = (
    "Sure. I'm a backend engineer, about five years now, mostly on payments and "
    "notification systems in Python and Go."
)
FOLLOW_UP = "Thanks. What was your own part in that, and how did it turn out?"
LINE_GAP_MS = 25_000


@dataclass
class Persona:
    name: str
    answers: dict[str, list[str]]
    proctor: list[dict[str, Any]] = field(default_factory=list)
    """Events the candidate's page would send (camera, window, eyes)."""
    asks_for_answers_at: int | None = None
    """Seconds in: the candidate asks the interviewer for the answers (an integrity flag)."""


PERSONAS = (
    Persona("Asha Rao", STRONG),
    Persona(
        "Rahul Verma",
        AVERAGE,
        proctor=[{"type": "focus_lost", "clock_ms": 140_000, "payload": {"duration_ms": 3_000}}],
    ),
    Persona(
        "Neha Kapoor",
        WEAK,
        proctor=[
            {"type": "focus_lost", "clock_ms": 60_000, "payload": {"duration_ms": 9_000}},
            {"type": "looking_away", "clock_ms": 95_000, "payload": {"duration_ms": 6_500}},
            {
                "type": "possible_reading",
                "clock_ms": 160_000,
                "payload": {"duration_ms": 12_000, "line_returns": 5},
            },
            {"type": "multiple_faces", "clock_ms": 210_000, "payload": {"faces": 2, "warned": 1}},
            {
                "type": "other_voice",
                "clock_ms": 230_000,
                "payload": {"duration_ms": 4_000, "warned": 2},
            },
        ],
        asks_for_answers_at=120,
    ),
)


def _client(api: str, **headers: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=api, headers=headers, timeout=30)


async def _ok(response: httpx.Response) -> dict[str, Any]:
    if response.is_error:
        where = f"{response.request.method} {response.request.url.path}"
        raise RuntimeError(f"{where}: {response.text}")
    body: dict[str, Any] = response.json()
    return body


async def interview(admin: httpx.AsyncClient) -> str:
    """A published Backend Engineer (SDE-2) interview, proctored, as the library has it."""
    iv = await _ok(
        await admin.post(
            "/v1/interviews",
            json={"title": "Backend Engineer (SDE-2) · demo", "template_id": TEMPLATE},
        )
    )
    await _ok(
        await admin.post(
            f"/v1/interviews/{iv['id']}/publish", json={"revision": iv["draft_revision"]}
        )
    )
    return str(iv["id"])


async def candidate(
    admin: httpx.AsyncClient,
    worker: httpx.AsyncClient,
    cand: httpx.AsyncClient,
    iv: str,
    p: Persona,
) -> str:
    """One candidate from invite to a finished, evaluated interview. Returns the attempt id."""
    email = f"{p.name.split()[0].lower()}+{secrets.token_hex(3)}@example.com"
    r = await _ok(
        await admin.post(
            f"/v1/interviews/{iv}/candidates",
            json={"name": p.name, "email": email, "send_email": False},
        )
    )
    token = r["link"].rsplit("/i/", 1)[1]
    async with cand:
        view = await _ok(await cand.post("/v1/candidate/open", json={"token": token}))
        items = {i["key"]: True for i in view["notice"]["items"]}
        await _ok(
            await cand.post(
                "/v1/candidate/consent",
                json={"token": token, "notice_id": view["notice"]["id"], "items": items},
            )
        )
        await _ok(await cand.post("/v1/candidate/preflight", json={"token": token, **PREFLIGHT}))
        await _ok(await cand.post("/v1/candidate/start", json={"token": token}))

        rows = (await _ok(await admin.get(f"/v1/interviews/{iv}/candidates")))["candidates"]
        sid = next(c for c in rows if c["email"] == email)["attempts"][-1]["id"]
        base = f"/internal/v1/voice/sessions/{sid}"
        script = await _ok(await worker.post(f"{base}/begin", json={"speech": SPEECH}))

        seq, clock = 0, 5_000

        async def say(speaker: str, kind: str, text: str, qid: str | None) -> None:
            nonlocal seq, clock
            await _ok(
                await worker.post(
                    f"{base}/utterances",
                    json={
                        "seq": seq,
                        "speaker": speaker,
                        "kind": kind,
                        "question_id": qid,
                        "text": text,
                        "started_ms": clock,
                        "ended_ms": clock + LINE_GAP_MS - 2_000,
                    },
                )
            )
            seq += 1
            clock += LINE_GAP_MS if speaker == "candidate" else 6_000

        for q in script["questions"]:
            qid = q["id"]
            turns = p.answers.get(qid) or [WARMUP]
            await say("agent", "question", q["text"], qid)
            await say("candidate", "answer", turns[0], qid)
            if len(turns) > 1:
                await _ok(
                    await worker.post(
                        f"{base}/events",
                        json={
                            "type": "probe_asked",
                            "clock_ms": clock,
                            "payload": {"question_id": qid},
                        },
                    )
                )
                await say("agent", "probe", FOLLOW_UP, qid)
                await say("candidate", "answer", turns[1], qid)

        if p.asks_for_answers_at is not None:
            await _ok(
                await worker.post(
                    f"{base}/events",
                    json={
                        "type": "integrity_flag",
                        "clock_ms": p.asks_for_answers_at * 1000,
                        "payload": {"reason": "asked_for_answers"},
                    },
                )
            )
        if p.proctor:
            await _ok(
                await cand.post(
                    "/v1/candidate/proctor/events", json={"token": token, "events": p.proctor}
                )
            )
        await _ok(
            await worker.post(
                f"{base}/end", json={"status": "completed", "reason": "finished", "clock_ms": clock}
            )
        )
    return str(sid)


async def seed(
    admin: httpx.AsyncClient,
    worker: httpx.AsyncClient,
    new_client: Callable[[], httpx.AsyncClient],
    *,
    demo_login: bool = True,
) -> list[tuple[str, str, str | None]]:
    """Returns (name, review page path, band) for each candidate."""
    if demo_login:
        await _ok(await admin.post("/v1/dev/demo-login", json={"role": "admin"}))
    iv = await interview(admin)
    done: list[tuple[str, str, str | None]] = []
    for p in PERSONAS:
        sid = await candidate(admin, worker, new_client(), iv, p)
        review = await _ok(await admin.get(f"/v1/interviews/{iv}/sessions/{sid}/review"))
        done.append((p.name, f"/app/interviews/{iv}/sessions/{sid}", review["band"]))
    return done


async def _run(api: str, origin: str, agent_token: str) -> list[tuple[str, str, str | None]]:
    async with (
        _client(api, origin=origin) as admin,
        _client(api, authorization=f"Bearer {agent_token}") as worker,
    ):
        return await seed(admin, worker, lambda: _client(api, origin=origin))


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed three finished demo interviews")
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--origin", default="http://localhost:3000")
    args = parser.parse_args()
    token = ApiSettings().agent_api_token
    if token is None or len(token.get_secret_value()) < 32:
        sys.exit("AGENT_API_TOKEN is missing in .env: run `make env`")
    try:
        done = asyncio.run(_run(args.api, args.origin, token.get_secret_value()))
    except (httpx.HTTPError, RuntimeError) as e:
        sys.exit(f"Seeding failed: {e}\nIs the API running, and is the database migrated?")
    print("Seeded the demo company (sign in with the Admin demo button):")
    for name, path, band in done:
        print(f"  {name}: {band} · {args.origin}{path}")


if __name__ == "__main__":
    main()
