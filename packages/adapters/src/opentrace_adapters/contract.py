"""Reusable contract verification helpers shared across adapter implementations and tests (M2-02, M5)."""

from __future__ import annotations

import math
from collections.abc import Sequence

from opentrace_core.domain import (
    AdapterErrorType,
    GenerationRequest,
    GenerationResponse,
    HealthcheckResult,
    ModelCapabilities,
    ModelConfig,
    ValidationResult,
)
from opentrace_core.domain._sanitize import MAX_ERROR_MESSAGE_BYTES, redact_secrets, redact_url_userinfo
from opentrace_core.protocols import ModelAdapter


class ContractViolation(AssertionError):
    """Raised when an adapter fails a contract invariant."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ContractViolation(message)


def _assert_safe_message(text: str, *, field_name: str) -> None:
    _require("\x00" not in text, f"{field_name} must not contain NUL bytes")
    _require(
        len(text.encode("utf-8")) <= MAX_ERROR_MESSAGE_BYTES,
        f"{field_name} must not exceed {MAX_ERROR_MESSAGE_BYTES} UTF-8 bytes",
    )
    _require(
        redact_url_userinfo(redact_secrets(text)) == text,
        f"{field_name} contains unredacted credential or URL userinfo",
    )


def assert_adapter_metadata(adapter: ModelAdapter) -> ModelCapabilities:
    _require(isinstance(adapter, ModelAdapter), "adapter must implement ModelAdapter protocol")
    _require(isinstance(adapter.name, str) and bool(adapter.name.strip()), "adapter.name must be non-blank")
    _require(isinstance(adapter.version, str) and bool(adapter.version.strip()), "adapter.version must be non-blank")
    caps = adapter.capabilities()
    _require(isinstance(caps, ModelCapabilities), "capabilities() must return ModelCapabilities")
    return caps


def assert_valid_config(adapter: ModelAdapter, config: ModelConfig) -> None:
    res = adapter.validate_config(config)
    _require(isinstance(res, ValidationResult), "validate_config must return ValidationResult")
    _require(res.ok is True, f"expected valid config, got issues: {res.issues}")
    _require(res.issues == [], "valid config must have empty issues list")


def assert_invalid_configs_rejected(adapter: ModelAdapter, invalid_configs: Sequence[ModelConfig]) -> None:
    _require(len(invalid_configs) >= 1, "at least one invalid config must be exercised")
    for cfg in invalid_configs:
        res = adapter.validate_config(cfg)
        _require(isinstance(res, ValidationResult), "validate_config must return ValidationResult")
        _require(res.ok is False, "expected invalid config to fail validation")
        _require(len(res.issues) >= 1, "failed validation must include at least one ValidationIssue")
        for issue in res.issues:
            _assert_safe_message(issue.message, field_name="validation issue message")
            if cfg.secret_ref:
                _require(
                    cfg.secret_ref not in issue.message,
                    "validation issue message must not echo secret_ref (D-011)",
                )


def assert_generation_normalized(resp: GenerationResponse) -> None:
    _require(isinstance(resp, GenerationResponse), "generate() must return GenerationResponse")
    _require(resp.status == "succeeded", f"expected succeeded status, got {resp.status!r}")
    _require(resp.output_text is not None, "succeeded response must include output_text")
    _require(resp.finish_reason != "error", "succeeded response must not report finish_reason='error'")
    _require(resp.error_type is None, "succeeded response must not set error_type")
    _require(resp.error_message_redacted is None, "succeeded response must not set error_message_redacted")
    _require(resp.attempt_count >= 1, "attempt_count must be >= 1")
    _require(resp.provider_attempts >= 1, "provider_attempts must be >= 1")

    usage = resp.usage
    _require(
        usage.token_source in {"provider", "estimated", "unknown"},
        f"unexpected token_source: {usage.token_source!r}",
    )
    for count_name, val in (
        ("input_tokens", usage.input_tokens),
        ("output_tokens", usage.output_tokens),
        ("total_tokens", usage.total_tokens),
    ):
        if val is not None:
            _require(val >= 0, f"{count_name} must be non-negative")
    if usage.input_tokens is not None and usage.output_tokens is not None and usage.total_tokens is not None:
        _require(
            usage.total_tokens >= usage.input_tokens + usage.output_tokens,
            "total_tokens must be >= input_tokens + output_tokens",
        )
    if usage.token_source not in {"provider", "estimated"}:
        _require(
            usage.input_tokens is None and usage.output_tokens is None and usage.total_tokens is None,
            "token counts must be omitted when token_source is 'unknown'",
        )

    if resp.latency_ms is not None:
        _require(math.isfinite(resp.latency_ms), "latency_ms must be finite")
        _require(resp.latency_ms >= 0.0, "latency_ms must be non-negative")


def assert_error_normalized(resp: GenerationResponse, expected_error: AdapterErrorType) -> None:
    _require(isinstance(resp, GenerationResponse), "generate() must return GenerationResponse")
    _require(resp.status == "failed", f"expected failed status, got {resp.status!r}")
    _require(resp.output_text is None, "failed response must not carry output_text")
    _require(resp.error_type == expected_error, f"expected error_type {expected_error!r}, got {resp.error_type!r}")
    _require(resp.finish_reason == "error", f"expected finish_reason='error', got {resp.finish_reason!r}")
    _require(resp.attempt_count >= 1, "attempt_count must be >= 1")
    _require(resp.provider_attempts >= 1, "provider_attempts must be >= 1")
    if resp.latency_ms is not None:
        _require(math.isfinite(resp.latency_ms), "failed response latency_ms must be finite")
        _require(resp.latency_ms >= 0.0, "failed response latency_ms must be non-negative")
    if resp.error_message_redacted is not None:
        _assert_safe_message(resp.error_message_redacted, field_name="error_message_redacted")


def assert_capability_consistency(
    adapter: ModelAdapter,
    config: ModelConfig,
    request: GenerationRequest,
) -> None:
    """Verify explicitly unsupported features (D-021) are rejected cleanly instead of dropped."""
    caps = adapter.capabilities()
    unsupported_system = caps.system_messages is False and request.requires_system_messages()
    unsupported_json = caps.json_mode is False and (request.json_mode or config.json_mode)
    if not (unsupported_system or unsupported_json):
        return
    if not adapter.validate_config(config).ok:
        return
    resp = adapter.generate(request, config)
    _require(resp.status == "failed", "unsupported capability request must fail rather than silently drop feature")
    _require(
        resp.error_type in {"unsupported_capability", "invalid_request"},
        f"expected unsupported_capability or invalid_request, got {resp.error_type!r}",
    )


def assert_healthcheck_normalized(adapter: ModelAdapter, config: ModelConfig) -> HealthcheckResult:
    hc = adapter.healthcheck(config)
    _require(isinstance(hc, HealthcheckResult), "healthcheck() must return HealthcheckResult")
    _assert_safe_message(hc.detail, field_name="healthcheck.detail")
    if hc.latency_ms is not None:
        _require(math.isfinite(hc.latency_ms), "healthcheck latency_ms must be finite")
        _require(hc.latency_ms >= 0.0, "healthcheck latency_ms must be non-negative")
    return hc


def run_adapter_contract(
    adapter: ModelAdapter,
    valid_config: ModelConfig,
    sample_request: GenerationRequest,
    *,
    invalid_configs: Sequence[ModelConfig] = (),
    error_scenarios: Sequence[tuple[ModelConfig, GenerationRequest, AdapterErrorType]] = (),
    unsupported_scenarios: Sequence[tuple[ModelConfig, GenerationRequest]] = (),
) -> None:
    """Verify full `ModelAdapter` contract compliance: metadata, config validation, usage, errors, healthcheck."""
    assert_adapter_metadata(adapter)
    assert_valid_config(adapter, valid_config)

    effective_invalid = list(invalid_configs)
    if not effective_invalid:
        # Probe provider mismatch cleanly when caller supplied no explicit invalid configs.
        other_provider = "ollama" if valid_config.provider_type != "ollama" else "fake"
        probe_ref = ":".join(("env", "CONTRACT_PROBE"))
        effective_invalid.append(
            ModelConfig(
                provider_type=other_provider,
                model_identifier=valid_config.model_identifier,
                secret_ref=probe_ref,
            )
        )
    assert_invalid_configs_rejected(adapter, effective_invalid)

    first = adapter.generate(sample_request, valid_config)
    assert_generation_normalized(first)

    for err_cfg, err_req, expected_type in error_scenarios:
        err_resp = adapter.generate(err_req, err_cfg)
        assert_error_normalized(err_resp, expected_type)

    for unsup_cfg, unsup_req in unsupported_scenarios:
        assert_capability_consistency(adapter, unsup_cfg, unsup_req)

    assert_healthcheck_normalized(adapter, valid_config)
