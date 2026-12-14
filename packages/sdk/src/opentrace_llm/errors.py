"""Structured SDK exceptions (never exposing secret values)."""

from __future__ import annotations

from typing import Any


class OpenTraceError(Exception):
    """Base error for all OpenTrace SDK failures."""


class OpenTraceConfigError(OpenTraceError):
    """Invalid or missing SDK configuration."""


class OpenTraceTransportError(OpenTraceError):
    """Network, timeout, or connection failure communicating with the OpenTrace server."""


class OpenTraceApiError(OpenTraceError):
    """Structured error returned by the OpenTrace HTTP API envelope."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}
        self.request_id = request_id
        suffix = f" (request_id={request_id})" if request_id else ""
        super().__init__(f"[{status_code}] {code}: {message}{suffix}")
