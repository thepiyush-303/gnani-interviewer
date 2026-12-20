"""`make demo-seed` (DEMO_PLAN.md D7): three finished, evaluated interviews."""

from __future__ import annotations

import httpx
from tests.conftest import ClientFactory, Db, sign_up_company
from tests.test_voice import (  # noqa: F401 (pytest fixtures)
    livekit,
    make,
    voice_app,
    worker,
)

from interviewer_api.demo_seed import seed


async def test_demo_seed(
    make: ClientFactory,  # noqa: F811
    db: Db,
    worker: httpx.AsyncClient,  # noqa: F811
) -> None:
    admin = make()
    await sign_up_company(admin, db)
    done = await seed(admin, worker, make, demo_login=False)
    bands = {name: band for name, _, band in done}
    assert bands["Asha Rao"] == "strong_advance"
    assert bands["Neha Kapoor"] in {"do_not_advance", "incomplete"}
    iv, sid = done[2][1].split("/")[3], done[2][1].split("/")[5]
    review = (await admin.get(f"/v1/interviews/{iv}/sessions/{sid}/review")).json()
    assert {f["type"] for f in review["integrity"]["flags"]} >= {
        "possible_reading",
        "looking_away",
        "integrity_flag",
        "other_voice",
    }
    voice = next(f for f in review["integrity"]["flags"] if f["type"] == "other_voice")
    assert voice["label"] == "Another voice heard" and voice["detail"]["warned"] == 2
