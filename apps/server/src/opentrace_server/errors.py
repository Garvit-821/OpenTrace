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


MAX_VALIDATION_PROBLEMS = 50
MAX_LOC_PARTS = 12
MAX_LOC_CHARS = 64
# Context values that come from the schema, never from the request.
_SCHEMA_CONTEXT = frozenset({
    "expected", "expected_tags", "discriminator", "pattern", "min_length", "max_length", "gt", "ge", "lt", "le",
    "multiple_of", "max_digits", "max_decimal_places", "max_whole_digits", "decimal_places", "class_name",
    "field_type", "expected_plural", "error",
})  # fmt: skip


def _echoes(value: object, message: str) -> bool:
    text = value if isinstance(value, str) else value.decode("utf-8", "replace") if isinstance(value, bytes) else ""
    return len(text) >= 4 and text in message


def validation_problem(error: Any) -> dict[str, Any]:
    """Location, type and message of one validation error, never the submitted value (D-011).

    Most messages describe the schema ("String should have at least 12 characters"), but a few quote
    the input, such as an unknown discriminator tag. Those are replaced with a generic message.
    Locations can include submitted dictionary keys, which are truncated.
    """
    message = str(error.get("msg", ""))
    context = error.get("ctx") or {}
    untrusted = [error.get("input"), *(v for k, v in context.items() if k not in _SCHEMA_CONTEXT)]
    kind = str(error.get("type", ""))
    if any(_echoes(value, message) for value in untrusted):
        message = f"Invalid value ({kind})."
    location = [str(part)[:MAX_LOC_CHARS] for part in error.get("loc", ())][:MAX_LOC_PARTS]
    return {"loc": location, "msg": message, "type": kind}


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
        problems = [validation_problem(e) for e in exc.errors()[:MAX_VALIDATION_PROBLEMS]]
        return envelope(422, "validation_error", "The request is invalid.", {"errors": problems})

    @app.exception_handler(StarletteHTTPException)
    async def _http(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        codes = {404: "not_found", 405: "method_not_allowed", 401: "unauthenticated", 403: "forbidden"}
        return envelope(exc.status_code, codes.get(exc.status_code, "http_error"), str(exc.detail))

    app.add_middleware(RequestIdMiddleware)
