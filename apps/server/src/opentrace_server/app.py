"""Application factory."""

from __future__ import annotations

from fastapi import FastAPI

import opentrace_server
from opentrace_core.schemas.common import ErrorEnvelope
from opentrace_server import errors, logs
from opentrace_server.api import (
    api_keys,
    artifacts,
    auth,
    datasets,
    evaluations,
    health,
    members,
    models,
    projects,
    web,
)
from opentrace_server.db.session import make_engine, make_sessionmaker
from opentrace_server.security.ratelimit import Limiter
from opentrace_server.settings import Settings, get_settings
from opentrace_server.storage import make_store

API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    logs.configure(settings.log_level, settings.log_exception_messages)
    app = FastAPI(
        title="OpenTrace API",
        version=opentrace_server.__version__,
        openapi_url=API_PREFIX + "/openapi.json",
        docs_url=API_PREFIX + "/docs",
        redoc_url=None,
        # Every failure uses the error envelope, including request validation (docs/architecture.md §3).
        responses={422: {"model": ErrorEnvelope, "description": "Validation error"}},
    )
    app.state.settings = settings
    app.state.engine = make_engine(settings.database_url, settings.dependency_timeout_seconds)
    app.state.sessions = make_sessionmaker(app.state.engine)
    app.state.limiter = Limiter(settings.redis_url, settings.dependency_timeout_seconds)
    app.state.storage = make_store(settings)
    web.install(app, settings.web_dist)
    errors.install(app)
    app.include_router(health.router, prefix=API_PREFIX)
    app.include_router(auth.router, prefix=API_PREFIX)
    app.include_router(api_keys.router, prefix=API_PREFIX)
    app.include_router(members.router, prefix=API_PREFIX)
    app.include_router(projects.router, prefix=API_PREFIX)
    app.include_router(models.router, prefix=API_PREFIX)
    app.include_router(datasets.router, prefix=API_PREFIX)
    app.include_router(evaluations.router, prefix=API_PREFIX)
    app.include_router(artifacts.router, prefix=API_PREFIX)
    return app
