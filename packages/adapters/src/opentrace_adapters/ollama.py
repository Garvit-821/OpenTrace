"""Ollama local model adapter (`provider_type='ollama'`, M5 / ARCH-03)."""

from __future__ import annotations

import ipaddress
import math
import socket
import time
from typing import Any
from urllib.parse import urlparse

import httpx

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

DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
_USAGE_ORIGIN_PROVIDER: TokenSource = "provider"
_USAGE_ORIGIN_UNKNOWN: TokenSource = "unknown"


def _is_valid_http_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return False
    return bool(parsed.hostname)


def _unwrap_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return ip_obj.ipv4_mapped
    return ip_obj


def is_local_endpoint(url: str, *, resolve_dns: bool = False) -> bool:
    """Return True when the URL resolves strictly to loopback addresses without credentials."""
    parsed = urlparse(url)
    if parsed.username is not None or parsed.password is not None:
        return False
    host = (parsed.hostname or "").strip().rstrip(".").lower()
    if not host:
        return False
    try:
        return _unwrap_ip(ipaddress.ip_address(host)).is_loopback
    except ValueError:
        pass
    if host != "localhost" and not host.endswith(".localhost"):
        return False
    if not resolve_dns:
        return True
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, ValueError):
        return False
    if not infos:
        return False
    for _family, _socktype, _proto, _canonname, sockaddr in infos:
        raw_ip = str(sockaddr[0]).split("%", 1)[0]
        try:
            ip_obj = _unwrap_ip(ipaddress.ip_address(raw_ip))
        except ValueError:
            return False
        if not ip_obj.is_loopback:
            return False
    return True


def _normalize_base_url(endpoint_url: str | None) -> str:
    base = (endpoint_url or DEFAULT_OLLAMA_BASE_URL).strip().rstrip("/")
    return base


def _map_finish_reason(raw: str | None, *, done: bool) -> FinishReason:
    if raw == "stop":
        return "stop"
    if raw == "length":
        return "length"
    if done:
        return "stop"
    return "unknown"


def _safe_error(msg: str) -> str:
    return sanitize_error_message(msg) or "provider error"


def _error_response(
    error_type: AdapterErrorType,
    message: str,
    *,
    latency_ms: float | None = None,
    attempt_count: int = 1,
    model_identifier: str | None = None,
) -> GenerationResponse:
    safe_latency = latency_ms if (latency_ms is not None and math.isfinite(latency_ms) and latency_ms >= 0.0) else None
    return GenerationResponse(
        status="failed",
        output_text=None,
        finish_reason="error",
        latency_ms=safe_latency,
        usage=TokenUsage(token_source=_USAGE_ORIGIN_UNKNOWN),
        attempt_count=max(1, attempt_count),
        provider_attempts=max(1, attempt_count),
        model_identifier=model_identifier,
        error_type=error_type,
        error_message_redacted=_safe_error(message),
    )


class OllamaAdapter:
    """Calls a local or self-hosted Ollama `/api/chat` and `/api/tags` server."""

    name = "ollama"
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
        if config.provider_type != "ollama":
            issues.append(
                ValidationIssue(
                    loc=("provider_type",),
                    code="provider_mismatch",
                    message=f"OllamaAdapter requires provider_type='ollama', got {config.provider_type!r}.",
                )
            )
        base_url = _normalize_base_url(config.endpoint_url)
        if not _is_valid_http_url(base_url):
            issues.append(
                ValidationIssue(
                    loc=("endpoint_url",),
                    code="invalid_url",
                    message="endpoint_url must be a valid http:// or https:// URL.",
                )
            )
        if config.endpoint_scope == "local" and _is_valid_http_url(base_url) and not is_local_endpoint(base_url):
            issues.append(
                ValidationIssue(
                    loc=("endpoint_url",),
                    code="egress_denied",
                    message="Local scope allows only loopback Ollama endpoints (localhost/127.0.0.1/::1).",
                )
            )
        return ValidationResult.invalid(*issues) if issues else ValidationResult.valid()

    def _client(self, timeout_seconds: float) -> httpx.Client:
        return httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            transport=self._transport,
            follow_redirects=False,
        )

    def _build_payload(self, request: GenerationRequest, config: ModelConfig) -> dict[str, Any]:
        options: dict[str, Any] = {}
        temp = request.temperature if request.temperature is not None else config.temperature
        top_p = request.top_p if request.top_p is not None else config.top_p
        max_tokens = request.max_tokens if request.max_tokens is not None else config.max_tokens
        seed = request.seed if request.seed is not None else config.seed
        stop = request.stop if request.stop is not None else config.stop

        if temp is not None:
            options["temperature"] = temp
        if top_p is not None:
            options["top_p"] = top_p
        if max_tokens is not None:
            options["num_predict"] = max_tokens
        if seed is not None:
            options["seed"] = seed
        if stop:
            options["stop"] = list(stop)
        if config.extra_params:
            for key, value in config.extra_params.items():
                if key not in options:
                    options[key] = value

        payload: dict[str, Any] = {
            "model": config.model_identifier,
            "stream": False,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
        }
        if options:
            payload["options"] = options
        if request.response_schema is not None:
            payload["format"] = request.response_schema
        elif config.response_schema is not None:
            payload["format"] = config.response_schema
        elif request.json_mode or config.json_mode:
            payload["format"] = "json"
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

        base_url = _normalize_base_url(config.endpoint_url)
        if config.endpoint_scope == "local" and not is_local_endpoint(base_url, resolve_dns=True):
            return _error_response(
                "egress_denied",
                "Local Ollama endpoint did not resolve strictly to a loopback address.",
                model_identifier=config.model_identifier,
            )
        url = f"{base_url}/api/chat"
        payload = self._build_payload(request, config)
        started = time.perf_counter()

        try:
            with self._client(config.timeout_seconds) as client:
                resp = client.post(url, json=payload)
        except httpx.TimeoutException:
            return _error_response(
                "timeout",
                "Ollama request timed out.",
                latency_ms=(time.perf_counter() - started) * 1000.0,
                model_identifier=config.model_identifier,
            )
        except httpx.ConnectError:
            return _error_response(
                "connection_error",
                "Could not connect to Ollama server.",
                latency_ms=(time.perf_counter() - started) * 1000.0,
                model_identifier=config.model_identifier,
            )
        except httpx.HTTPError as exc:
            return _error_response(
                "provider_error",
                f"Ollama transport error: {type(exc).__name__}",
                latency_ms=(time.perf_counter() - started) * 1000.0,
                model_identifier=config.model_identifier,
            )

        latency_ms = (time.perf_counter() - started) * 1000.0
        if resp.status_code == 404:
            return _error_response(
                "model_not_found",
                f"Ollama model {config.model_identifier!r} was not found.",
                latency_ms=latency_ms,
                model_identifier=config.model_identifier,
            )
        if resp.status_code in {401, 403}:
            return _error_response(
                "auth_error",
                f"Ollama returned HTTP {resp.status_code}.",
                latency_ms=latency_ms,
                model_identifier=config.model_identifier,
            )
        if resp.status_code == 429:
            return _error_response(
                "rate_limited",
                "Ollama returned HTTP 429.",
                latency_ms=latency_ms,
                model_identifier=config.model_identifier,
            )
        if resp.status_code >= 400:
            return _error_response(
                "provider_error",
                f"Ollama returned HTTP {resp.status_code}.",
                latency_ms=latency_ms,
                model_identifier=config.model_identifier,
            )

        try:
            body = resp.json()
        except ValueError:
            return _error_response(
                "provider_error",
                "Ollama returned invalid JSON.",
                latency_ms=latency_ms,
                model_identifier=config.model_identifier,
            )
        if not isinstance(body, dict):
            return _error_response(
                "provider_error",
                "Ollama response body must be a JSON object.",
                latency_ms=latency_ms,
                model_identifier=config.model_identifier,
            )

        message_obj = body.get("message")
        content = message_obj.get("content", "") if isinstance(message_obj, dict) else body.get("response", "")
        if not isinstance(content, str):
            content = str(content)

        prompt_eval = body.get("prompt_eval_count")
        eval_count = body.get("eval_count")
        in_tok = (
            prompt_eval
            if isinstance(prompt_eval, int) and not isinstance(prompt_eval, bool) and prompt_eval >= 0
            else None
        )
        out_tok = (
            eval_count if isinstance(eval_count, int) and not isinstance(eval_count, bool) and eval_count >= 0 else None
        )
        if in_tok is not None or out_tok is not None:
            total = (in_tok or 0) + (out_tok or 0)
            usage = TokenUsage(
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=total,
                token_source=_USAGE_ORIGIN_PROVIDER,
            )
        else:
            usage = TokenUsage(token_source=_USAGE_ORIGIN_UNKNOWN)

        raw_meta: dict[str, Any] = {}
        for key in ("model", "created_at", "total_duration", "load_duration", "eval_duration"):
            val = body.get(key)
            if isinstance(val, (str, int, float, bool)):
                raw_meta[key] = val

        return GenerationResponse(
            status="succeeded",
            output_text=content,
            finish_reason=_map_finish_reason(
                body.get("done_reason") if isinstance(body.get("done_reason"), str) else None,
                done=bool(body.get("done", True)),
            ),
            latency_ms=latency_ms,
            usage=usage,
            attempt_count=1,
            provider_attempts=1,
            model_identifier=str(body.get("model") or config.model_identifier),
            provider_revision=config.provider_revision,
            raw_metadata=raw_meta,
        )

    def list_models(
        self,
        *,
        endpoint_url: str | None = None,
        timeout_seconds: float = 5.0,
        require_local: bool = True,
    ) -> list[dict[str, Any]]:
        """Query Ollama `/api/tags` and return lightweight local model descriptors."""
        base_url = _normalize_base_url(endpoint_url)
        if not _is_valid_http_url(base_url):
            raise ValueError("Invalid Ollama endpoint URL.")
        if require_local and not is_local_endpoint(base_url, resolve_dns=True):
            raise ValueError("Ollama endpoint did not resolve strictly to loopback.")
        with self._client(timeout_seconds) as client:
            resp = client.get(f"{base_url}/api/tags")
            resp.raise_for_status()
            payload = resp.json()
        models_raw = payload.get("models") if isinstance(payload, dict) else None
        if not isinstance(models_raw, list):
            return []
        result: list[dict[str, Any]] = []
        for item in models_raw:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            raw_details = item.get("details")
            details: dict[str, Any] = raw_details if isinstance(raw_details, dict) else {}
            result.append(
                {
                    "name": name,
                    "size_bytes": item.get("size") if isinstance(item.get("size"), int) else None,
                    "modified_at": item.get("modified_at") if isinstance(item.get("modified_at"), str) else None,
                    "digest": item.get("digest") if isinstance(item.get("digest"), str) else None,
                    "family": details.get("family") if isinstance(details.get("family"), str) else None,
                    "parameter_size": (
                        details.get("parameter_size") if isinstance(details.get("parameter_size"), str) else None
                    ),
                    "quantization_level": (
                        details.get("quantization_level")
                        if isinstance(details.get("quantization_level"), str)
                        else None
                    ),
                }
            )
        return result

    def healthcheck(self, config: ModelConfig) -> HealthcheckResult:
        validation = self.validate_config(config)
        if not validation.ok:
            return HealthcheckResult(healthy=False, detail=validation.issues[0].message)
        started = time.perf_counter()
        try:
            models = self.list_models(
                endpoint_url=config.endpoint_url,
                timeout_seconds=min(config.timeout_seconds, 5.0),
                require_local=config.endpoint_scope == "local",
            )
        except httpx.TimeoutException:
            return HealthcheckResult(
                healthy=False,
                detail="Ollama healthcheck timed out.",
                latency_ms=(time.perf_counter() - started) * 1000.0,
            )
        except httpx.HTTPError as exc:
            return HealthcheckResult(
                healthy=False,
                detail=f"Ollama unreachable ({type(exc).__name__}).",
                latency_ms=(time.perf_counter() - started) * 1000.0,
            )
        except ValueError:
            return HealthcheckResult(
                healthy=False,
                detail="Ollama returned invalid JSON from /api/tags.",
                latency_ms=(time.perf_counter() - started) * 1000.0,
            )

        latency_ms = (time.perf_counter() - started) * 1000.0
        for item in models:
            if item["name"] == config.model_identifier:
                return HealthcheckResult(
                    healthy=True,
                    detail=f"Ollama model {config.model_identifier!r} is installed.",
                    latency_ms=latency_ms,
                    resolved_revision=item.get("digest"),
                )
        return HealthcheckResult(
            healthy=False,
            detail=f"Ollama reachable ({len(models)} models), but {config.model_identifier!r} is not installed.",
            latency_ms=latency_ms,
        )
