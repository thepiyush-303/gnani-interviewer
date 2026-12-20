from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from interviewer_api.db import make_engine, make_sessionmaker
from interviewer_api.housekeeping import housekeeping_loop
from interviewer_api.recordings import LocalRecordingStore
from interviewer_api.routes import (
    assistant,
    audit_log,
    auth,
    candidate,
    candidates,
    dev,
    evaluation,
    health,
    interviews,
    library,
    plans,
    review,
    sessions,
    team,
    voice,
)
from interviewer_api.settings import ApiSettings


def create_app(settings: ApiSettings | None = None) -> FastAPI:
    settings = settings or ApiSettings()
    # Creating the engine does not connect; the first query does.
    engine = make_engine(settings.database_url_app)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Stuck attempts and deletion after the retention periods (decisions.md Q20).
        cleanup = (
            asyncio.create_task(
                housekeeping_loop(
                    app.state.sessions,
                    app.state.recordings or LocalRecordingStore(settings.recordings_dir),
                )
            )
            if settings.housekeeping
            else None
        )
        try:
            yield
        finally:
            if cleanup is not None:
                cleanup.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await cleanup
            await engine.dispose()

    app = FastAPI(
        title="AI Interviewer API",
        version="0.1.0",
        lifespan=lifespan,
        # One schema per model in OpenAPI, so the TypeScript types have one InterviewPlan.
        separate_input_output_schemas=False,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessions = make_sessionmaker(engine)
    # The assistant's model. None: chosen per run from AI_MODE and the credentials
    # found (Claude, or sample replies). Tests put a scripted model here.
    app.state.plan_model = None
    # Cloudflare Turnstile check for the public sign-up form (D39). None: the real
    # check (or none without a secret, outside production). Tests put a stand-in here.
    app.state.turnstile = None
    # The LiveKit server (decisions.md Q19). None: the real server from LIVEKIT_*
    # settings. Tests put a stand-in here.
    app.state.livekit = None
    # Where recording pieces are kept (D52). None: the local folder RECORDINGS_DIR.
    # Tests put an in-memory store here.
    app.state.recordings = None

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["content-type"],
    )
    app.include_router(health.router)
    app.include_router(library.router)
    app.include_router(plans.router)
    app.include_router(auth.router)
    app.include_router(team.router)
    app.include_router(interviews.router)
    app.include_router(assistant.router)
    app.include_router(candidates.router)
    app.include_router(candidate.router)
    app.include_router(audit_log.router)
    app.include_router(voice.router)
    app.include_router(sessions.router)
    app.include_router(review.router)
    app.include_router(evaluation.router)
    # Development-only (D4, T3): every endpoint answers 404 unless ENVIRONMENT=dev.
    app.include_router(dev.router)
    return app


app = create_app()
