"""OpenAI-compatible HTTP adapter (`provider_type='openai_compatible'`, M5 / ARCH-03)."""

from __future__ import annotations

import math
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from opentrace_adapters.ollama import is_local_endpoint
from opentrace_core.domain import (
    AdapterErrorType,
    FinishReason,
    GenerationRequest,
    GenerationResponse,
    HealthcheckResult,
    ModelCapabilities,
    ModelConfig,
    TokenSource,
    TokenUsage,
    ValidationIssue,
    ValidationResult,
)
from opentrace_core.domain._sanitize import sanitize_error_message

DEFAULT_OPENAI_COMPAT_BASE_URL = "http://127.0.0.1:11434"
_USAGE_ORIGIN_PROVIDER: TokenSource = "provider"
_USAGE_ORIGIN_UNKNOWN: TokenSource = "unknown"


def _is_valid_http_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.hostname)


def _normalize_base(endpoint_url: str | None) -> str:
    raw = (endpoint_url or DEFAULT_OPENAI_COMPAT_BASE_URL).strip().rstrip("/")
    if raw.endswith("/v1"):
        raw = raw[:-3].rstrip("/")
    return raw


def _resolve_secret(secret_ref: str | None) -> str | None:
    if not secret_ref:
        return None
    if secret_ref.startswith("env:"):
        env_name = secret_ref[4:]
        val = os.environ.get(env_name)
        return val if val else None
    if secret_ref.startswith("file:"):
        file_path = Path(secret_ref[5:])
        try:
            content = file_path.read_text(encoding="utf-8").strip()
            return content or None
        except OSError:
            return None
    return None


def _map_finish_reason(raw: Any) -> FinishReason:
    if raw == "stop":
        return "stop"
    if raw == "length":
        return "length"
    if raw == "tool_calls":
        return "tool_calls"
    if raw == "content_filter":
        return "content_filter"
    return "unknown"


def _error_response(
    error_type: AdapterErrorType,
    message: str,
    *,
    latency_ms: float | None = None,
    model_identifier: str | None = None,
) -> GenerationResponse:
    safe_latency = latency_ms if (latency_ms is not None and math.isfinite(latency_ms) and latency_ms >= 0.0) else None
    return GenerationResponse(
        status="failed",
        output_text=None,
        finish_reason="error",
        latency_ms=safe_latency,
        usage=TokenUsage(token_source=_USAGE_ORIGIN_UNKNOWN),
        attempt_count=1,
        provider_attempts=1,
        model_identifier=model_identifier,
        error_type=error_type,
        error_message_redacted=sanitize_error_message(message) or "provider error",
    )


class OpenAICompatibleAdapter:
    """Calls any `/v1/chat/completions` compatible server (Ollama, vLLM, llama.cpp, LM Studio, OpenAI)."""

    name = "openai_compatible"
    version = "0.1.0"

    def __init__(self, *, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport

    def capabilities(self) -> ModelCapabilities:
        return ModelCapabilities(
            chat=True,
            system_messages=True,
            json_mode=True,
            seed=True,
            streaming=False,
            tool_calls=False,
            max_context_tokens=None,
        )

    def validate_config(self, config: ModelConfig) -> ValidationResult:
        issues: list[ValidationIssue] = []
        if config.provider_type != "openai_compatible":
            issues.append(
                ValidationIssue(
                    loc=("provider_type",),
                    code="provider_mismatch",
                    message=(
                        "OpenAICompatibleAdapter requires provider_type='openai_compatible', "
                        f"got {config.provider_type!r}."
                    ),
                )
            )
        base = _normalize_base(config.endpoint_url)
        if not _is_valid_http_url(base):
            issues.append(
                ValidationIssue(
                    loc=("endpoint_url",),
                    code="invalid_url",
                    message="endpoint_url must be a valid http:// or https:// URL.",
                )
            )
        if config.endpoint_scope == "local" and _is_valid_http_url(base) and not is_local_endpoint(base):
            issues.append(
                ValidationIssue(
                    loc=("endpoint_url",),
                    code="egress_denied",
                    message="Local scope allows only loopback OpenAI-compatible endpoints.",
                )
            )
        return ValidationResult.invalid(*issues) if issues else ValidationResult.valid()

    def _client(self, timeout_seconds: float, secret_ref: str | None) -> httpx.Client:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        token = _resolve_secret(secret_ref)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            headers=headers,
            transport=self._transport,
            follow_redirects=False,
        )

    def _build_payload(self, request: GenerationRequest, config: ModelConfig) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": config.model_identifier,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "stream": False,
        }
        temp = request.temperature if request.temperature is not None else config.temperature
        top_p = request.top_p if request.top_p is not None else config.top_p
        max_tokens = request.max_tokens if request.max_tokens is not None else config.max_tokens
        seed = request.seed if request.seed is not None else config.seed
        stop = request.stop if request.stop is not None else config.stop

        if temp is not None:
            payload["temperature"] = temp
        if top_p is not None:
            payload["top_p"] = top_p
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if seed is not None:
            payload["seed"] = seed
        if stop:
            payload["stop"] = list(stop)
        if request.response_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "opentrace_output", "schema": request.response_schema},
            }
        elif config.response_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "opentrace_output", "schema": config.response_schema},
            }
        elif request.json_mode or config.json_mode:
            payload["response_format"] = {"type": "json_object"}
        if config.extra_params:
            for key, value in config.extra_params.items():
                if key not in payload:
                    payload[key] = value
        return payload

    def generate(self, request: GenerationRequest, config: ModelConfig) -> GenerationResponse:
        validation = self.validate_config(config)
        if not validation.ok:
            first_code = validation.issues[0].code
            err_type: AdapterErrorType = "egress_denied" if first_code == "egress_denied" else "invalid_request"
            return _error_response(
                err_type,
                validation.issues[0].message,
                model_identifier=config.model_identifier,
            )

        base = _normalize_base(config.endpoint_url)
        url = f"{base}/v1/chat/completions"
        payload = self._build_payload(request, config)
        started = time.perf_counter()

        try:
            with self._client(config.timeout_seconds, config.secret_ref) as client:
                resp = client.post(url, json=payload)
        except httpx.TimeoutException:
            return _error_response(
                "timeout",
                "OpenAI-compatible request timed out.",
                latency_ms=(time.perf_counter() - started) * 1000.0,
                model_identifier=config.model_identifier,
            )
        except httpx.ConnectError:
            return _error_response(
                "connection_error",
                "Could not connect to OpenAI-compatible server.",
                latency_ms=(time.perf_counter() - started) * 1000.0,
                model_identifier=config.model_identifier,
            )
        except httpx.HTTPError as exc:
            return _error_response(
                "provider_error",
                f"OpenAI-compatible transport error: {type(exc).__name__}",
                latency_ms=(time.perf_counter() - started) * 1000.0,
                model_identifier=config.model_identifier,
            )

        latency_ms = (time.perf_counter() - started) * 1000.0
        if resp.status_code == 404:
            return _error_response(
                "model_not_found",
                f"Model {config.model_identifier!r} was not found at endpoint.",
                latency_ms=latency_ms,
                model_identifier=config.model_identifier,
            )
        if resp.status_code in {401, 403}:
            return _error_response(
                "auth_error",
                f"Endpoint returned HTTP {resp.status_code}.",
                latency_ms=latency_ms,
                model_identifier=config.model_identifier,
            )
        if resp.status_code == 429:
            return _error_response(
                "rate_limited",
                "Endpoint returned HTTP 429.",
                latency_ms=latency_ms,
                model_identifier=config.model_identifier,
            )
        if resp.status_code >= 400:
            return _error_response(
                "provider_error",
                f"Endpoint returned HTTP {resp.status_code}.",
                latency_ms=latency_ms,
                model_identifier=config.model_identifier,
            )

        try:
            body = resp.json()
        except ValueError:
            return _error_response(
                "provider_error",
                "Endpoint returned invalid JSON.",
                latency_ms=latency_ms,
                model_identifier=config.model_identifier,
            )
        choices = body.get("choices") if isinstance(body, dict) else None
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            return _error_response(
                "provider_error",
                "Endpoint response missing choices[0].",
                latency_ms=latency_ms,
                model_identifier=config.model_identifier,
            )
        choice = choices[0]
        message = choice.get("message")
        content = message.get("content", "") if isinstance(message, dict) else ""
        if content is None:
            content = ""
        if not isinstance(content, str):
            content = str(content)

        usage_raw = body.get("usage") if isinstance(body.get("usage"), dict) else {}
        in_tok = usage_raw.get("prompt_tokens")
        out_tok = usage_raw.get("completion_tokens")
        tot_tok = usage_raw.get("total_tokens")
        in_ok = in_tok if isinstance(in_tok, int) and not isinstance(in_tok, bool) and in_tok >= 0 else None
        out_ok = out_tok if isinstance(out_tok, int) and not isinstance(out_tok, bool) and out_tok >= 0 else None
        tot_ok = tot_tok if isinstance(tot_tok, int) and not isinstance(tot_tok, bool) and tot_tok >= 0 else None
        if in_ok is not None or out_ok is not None or tot_ok is not None:
            computed_total = max(tot_ok or 0, (in_ok or 0) + (out_ok or 0))
            usage = TokenUsage(
                input_tokens=in_ok,
                output_tokens=out_ok,
                total_tokens=computed_total,
                token_source=_USAGE_ORIGIN_PROVIDER,
            )
        else:
            usage = TokenUsage(token_source=_USAGE_ORIGIN_UNKNOWN)

        return GenerationResponse(
            status="succeeded",
            output_text=content,
            finish_reason=_map_finish_reason(choice.get("finish_reason")),
            latency_ms=latency_ms,
            usage=usage,
            attempt_count=1,
            provider_attempts=1,
            model_identifier=str(body.get("model") or config.model_identifier),
            provider_revision=config.provider_revision,
            raw_metadata={"id": str(body["id"])} if isinstance(body.get("id"), str) else {},
        )

    def healthcheck(self, config: ModelConfig) -> HealthcheckResult:
        validation = self.validate_config(config)
        if not validation.ok:
            return HealthcheckResult(healthy=False, detail=validation.issues[0].message)
        base = _normalize_base(config.endpoint_url)
        started = time.perf_counter()
        try:
            with self._client(min(config.timeout_seconds, 5.0), config.secret_ref) as client:
                resp = client.get(f"{base}/v1/models")
        except httpx.TimeoutException:
            return HealthcheckResult(
                healthy=False,
                detail="OpenAI-compatible healthcheck timed out.",
                latency_ms=(time.perf_counter() - started) * 1000.0,
            )
        except httpx.HTTPError as exc:
            return HealthcheckResult(
                healthy=False,
                detail=f"OpenAI-compatible endpoint unreachable ({type(exc).__name__}).",
                latency_ms=(time.perf_counter() - started) * 1000.0,
            )

        latency_ms = (time.perf_counter() - started) * 1000.0
        if resp.status_code >= 400:
            return HealthcheckResult(
                healthy=False,
                detail=f"OpenAI-compatible endpoint returned HTTP {resp.status_code}.",
                latency_ms=latency_ms,
            )
        return HealthcheckResult(
            healthy=True,
            detail="OpenAI-compatible endpoint reachable.",
            latency_ms=latency_ms,
        )
