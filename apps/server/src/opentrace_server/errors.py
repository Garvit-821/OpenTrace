"""The error envelope (PRD §8.1.1) for every failure, and request IDs."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from opentrace_core.ids import new_id
from opentrace_core.schemas.common import ErrorBody, ErrorEnvelope
from opentrace_server.logs import request_id_var

log = logging.getLogger(__name__)
REQUEST_ID_HEADER = "X-Request-ID"


class ApiError(Exception):
    """An expected failure with a stable code. Messages must never contain secrets or content."""

    def __init__(self, status: int, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details or {}


def not_found(resource: str) -> ApiError:
    # Also used for resources in other tenants, so existence never leaks (docs/architecture.md §3).
    return ApiError(404, "not_found", f"{resource} not found")


def envelope(status: int, code: str, message: str, details: dict[str, Any] | None = None) -> JSONResponse:
    body = ErrorEnvelope(
        error=ErrorBody(code=code, message=message, details=details or {}, request_id=request_id_var.get())
    )
    return JSONResponse(body.model_dump(mode="json"), status_code=status)


class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        rid = incoming if 0 < len(incoming) <= 64 and incoming.replace("-", "").replace("_", "").isalnum() else None
        token = request_id_var.set(rid or "req_" + new_id().hex)
        try:
            try:
                response = await call_next(request)
            except Exception as exc:
                # Handled here, inside the request-ID scope, so the log line and the response both carry
                # the ID. (A FastAPI `Exception` handler runs outside this middleware and loses it.)
                log.exception("unhandled error: %s", type(exc).__name__)
                response = envelope(500, "internal_error", "An unexpected error occurred.")
            response.headers[REQUEST_ID_HEADER] = request_id_var.get() or ""
            return response
        finally:
            request_id_var.reset(token)


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return envelope(exc.status, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def _validation(_request: Request, exc: RequestValidationError) -> JSONResponse:
        # Field locations and messages only: never echo the submitted values back.
        problems = [
            {"loc": [str(p) for p in e.get("loc", ())], "msg": e.get("msg", ""), "type": e.get("type", "")}
            for e in exc.errors()
        ]
        return envelope(422, "validation_error", "The request is invalid.", {"errors": problems})

    @app.exception_handler(StarletteHTTPException)
    async def _http(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        codes = {404: "not_found", 405: "method_not_allowed", 401: "unauthenticated", 403: "forbidden"}
        return envelope(exc.status_code, codes.get(exc.status_code, "http_error"), str(exc.detail))

    app.add_middleware(RequestIdMiddleware)
