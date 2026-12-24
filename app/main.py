from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import authentication, calls, companies, evaluation, health, internal, ops, teams, reports, users
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.services.evaluation_queue import start_evaluation_worker, stop_evaluation_worker

configure_logging()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    app.state.settings = settings
    start_evaluation_worker()
    try:
        yield
    finally:
        stop_evaluation_worker()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        debug=settings.debug,
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router)
    app.include_router(authentication.router)
    app.include_router(evaluation.router)
    app.include_router(companies.router)
    app.include_router(users.router)
    app.include_router(teams.router)
    app.include_router(reports.router)
    app.include_router(calls.router)
    app.include_router(ops.router)
    app.include_router(internal.router)
    return app


app = create_app()
