"""Liveness never touches dependencies; readiness checks PostgreSQL and Redis (PRD §9.3)."""

from __future__ import annotations

from typing import Any

import redis
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

router = APIRouter(tags=["health"])


@router.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready", responses={503: {"description": "a dependency is unavailable"}})
def ready(request: Request) -> JSONResponse:
    state = request.app.state
    checks: dict[str, Any] = {}
    try:
        with state.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:  # report the dependency, never the connection string
        checks["database"] = "unavailable: " + type(exc).__name__
    try:
        client = redis.Redis.from_url(
            state.settings.redis_url,
            socket_timeout=state.settings.dependency_timeout_seconds,
            socket_connect_timeout=state.settings.dependency_timeout_seconds,
        )
        client.ping()
        checks["redis"] = "ok"
    except Exception as exc:
        checks["redis"] = "unavailable: " + type(exc).__name__
    healthy = all(v == "ok" for v in checks.values())
    return JSONResponse(
        {"status": "ok" if healthy else "unavailable", "checks": checks}, status_code=200 if healthy else 503
    )
