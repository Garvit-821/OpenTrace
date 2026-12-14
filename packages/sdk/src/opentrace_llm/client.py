"""OpenTrace HTTP SDK client with timeouts, bounded jittered retries, and structured errors."""

from __future__ import annotations

import logging
import os
import secrets
import time
import uuid
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

import httpx
from pydantic import ValidationError

from opentrace_core.schemas.common import ErrorEnvelope, Page
from opentrace_llm.errors import OpenTraceApiError, OpenTraceConfigError, OpenTraceTransportError
from opentrace_llm.models import Project, ViolationMode

DEFAULT_BASE_URL = "http://localhost:8000"
_IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE"})
_RETRYABLE_STATUSES = frozenset({429, 502, 503, 504})
log = logging.getLogger(__name__)


def _validate_base_url(raw: str) -> str:
    cleaned = raw.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise OpenTraceConfigError("OPENTRACE_BASE_URL must be a valid http:// or https:// URL.")
    return cleaned


def _parse_api_error(response: httpx.Response) -> OpenTraceApiError:
    header_rid = response.headers.get("X-Request-ID")
    try:
        envelope = ErrorEnvelope.model_validate_json(response.content)
        err = envelope.error
        return OpenTraceApiError(
            status_code=response.status_code,
            code=err.code,
            message=err.message,
            details=err.details,
            request_id=err.request_id or header_rid,
        )
    except (ValidationError, ValueError):
        return OpenTraceApiError(
            status_code=response.status_code,
            code="http_error",
            message=f"HTTP {response.status_code} error from server.",
            request_id=header_rid,
        )


def _retry_after_seconds(response: httpx.Response) -> float | None:
    raw = response.headers.get("Retry-After")
    if raw is None:
        return None
    try:
        val = float(raw)
    except ValueError:
        return None
    return val if val > 0 else None


class ProjectsClient:
    """Project operations under `/api/v1/projects`."""

    def __init__(self, client: OpenTrace) -> None:
        self._client = client

    def list(self, *, limit: int = 50, cursor: str | None = None) -> Page[Project]:
        params: dict[str, str | int] = {"limit": limit}
        if cursor is not None:
            params["cursor"] = cursor
        data = self._client._request("GET", "/api/v1/projects", params=params)
        return Page[Project].model_validate(data)

    def get(self, project_id: uuid.UUID | str) -> Project:
        pid = uuid.UUID(str(project_id))
        data = self._client._request("GET", f"/api/v1/projects/{pid}")
        return Project.model_validate(data)

    def create(
        self,
        *,
        name: str,
        slug: str | None = None,
        description: str | None = None,
        content_capture_enabled: bool | None = None,
        content_capture_violation: ViolationMode = "drop",
        remote_judges_allowed: bool | None = None,
        min_slice_sample_count: int = 30,
        observation_retention_days: int | None = None,
        content_retention_days: int | None = None,
        evaluation_output_retention_days: int | None = None,
    ) -> Project:
        payload: dict[str, Any] = {
            "name": name,
            "content_capture_violation": content_capture_violation,
            "min_slice_sample_count": min_slice_sample_count,
        }
        optional = {
            "slug": slug,
            "description": description,
            "content_capture_enabled": content_capture_enabled,
            "remote_judges_allowed": remote_judges_allowed,
            "observation_retention_days": observation_retention_days,
            "content_retention_days": content_retention_days,
            "evaluation_output_retention_days": evaluation_output_retention_days,
        }
        for key, value in optional.items():
            if value is not None:
                payload[key] = value
        data = self._client._request("POST", "/api/v1/projects", json=payload)
        return Project.model_validate(data)

    def update(self, project_id: uuid.UUID | str, **fields: Any) -> Project:
        pid = uuid.UUID(str(project_id))
        data = self._client._request("PATCH", f"/api/v1/projects/{pid}", json=fields)
        return Project.model_validate(data)


class OpenTrace:
    """Synchronous HTTP client for the OpenTrace API."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float = 10.0,
        max_retries: int = 3,
        backoff_base: float = 0.25,
        backoff_cap: float = 5.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float], float] | None = None,
    ) -> None:
        raw_url = base_url if base_url is not None else os.environ.get("OPENTRACE_BASE_URL", DEFAULT_BASE_URL)
        self.base_url = _validate_base_url(raw_url)
        resolved_key = api_key if api_key is not None else os.environ.get("OPENTRACE_API_KEY", "")
        self._api_key = resolved_key.strip()
        if timeout <= 0:
            raise OpenTraceConfigError("timeout must be positive.")
        if max_retries < 0:
            raise OpenTraceConfigError("max_retries must be non-negative.")
        self._max_retries = max_retries
        self._backoff_base = backoff_base
        self._backoff_cap = backoff_cap
        self._sleep = sleep
        sys_rand = secrets.SystemRandom()
        self._jitter: Callable[[float], float] = jitter or (lambda ceiling: sys_rand.uniform(0.0, ceiling))
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        self._http = httpx.Client(base_url=self.base_url, timeout=timeout, headers=headers, transport=transport)
        self.projects = ProjectsClient(self)

    def __repr__(self) -> str:
        return f"OpenTrace(base_url={self.base_url!r}, api_key_set={bool(self._api_key)})"

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> OpenTrace:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def _is_idempotent(self, method: str, headers: dict[str, str] | None) -> bool:
        upper = method.upper()
        if upper in _IDEMPOTENT_METHODS:
            return True
        if upper == "POST" and headers:
            return any(k.lower() == "idempotency-key" and bool(v) for k, v in headers.items())
        return False

    def _retry_delay(self, attempt: int, response: httpx.Response | None = None) -> float:
        ceiling = min(self._backoff_cap, self._backoff_base * (2**attempt))
        delay = self._jitter(ceiling)
        if response is not None:
            retry_after = _retry_after_seconds(response)
            if retry_after is not None:
                delay = min(self._backoff_cap, retry_after)
        return delay

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str | int] | None = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        idempotent = self._is_idempotent(method, headers)
        attempts = self._max_retries + 1 if idempotent else 1
        for attempt in range(attempts):
            try:
                response = self._http.request(method, path, params=params, json=json, headers=headers)
            except httpx.TransportError as exc:
                log.debug("OpenTrace %s %s transport error (%s)", method, path, type(exc).__name__)
                if attempt + 1 < attempts:
                    self._sleep(self._retry_delay(attempt))
                    continue
                raise OpenTraceTransportError(f"Request {method} {path} failed: {type(exc).__name__}") from exc

            if response.status_code in _RETRYABLE_STATUSES and attempt + 1 < attempts:
                log.debug("OpenTrace %s %s status %s, retrying", method, path, response.status_code)
                self._sleep(self._retry_delay(attempt, response))
                continue

            if response.status_code >= 400:
                raise _parse_api_error(response)
            if response.status_code == 204 or not response.content:
                return None
            return response.json()
        raise OpenTraceTransportError(f"Request {method} {path} exhausted retries.")
