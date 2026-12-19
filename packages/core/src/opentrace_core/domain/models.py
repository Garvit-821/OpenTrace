"""Model configuration, capabilities, generation request/response, and adapter checks (ARCH-03, D-021)."""

from __future__ import annotations

import math
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from opentrace_core.domain._sanitize import (
    MAX_ERROR_MESSAGE_BYTES,
    check_clean_text,
    redact_url_userinfo,
    sanitize_error_message,
)
from opentrace_core.domain.cases import ChatMessage
from opentrace_core.hashing import canonical_json

ProviderType = Literal["fake", "ollama", "openai_compatible", "transformers"]
EndpointScope = Literal["local", "remote"]
TokenSource = Literal["provider", "estimated", "unknown"]
FinishReason = Literal["stop", "length", "tool_calls", "content_filter", "error", "unknown"]
AdapterErrorType = Literal[
    "timeout",
    "rate_limited",
    "auth_error",
    "model_not_found",
    "invalid_request",
    "unsupported_capability",
    "egress_denied",
    "provider_error",
    "connection_error",
]

MAX_ERROR_MESSAGE_CHARS = MAX_ERROR_MESSAGE_BYTES
_SECRET_REF_RE = re.compile(r"^(?:env:[A-Za-z_][A-Za-z0-9_]*|file:/[^\s\x00]+)$")


class ValidationIssue(BaseModel):
    """Single validation problem without echoing raw secret inputs."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    loc: tuple[str, ...] = ()
    message: str
    code: str = "invalid"


class ValidationResult(BaseModel):
    """Outcome of adapter or evaluator configuration validation."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    ok: bool
    issues: list[ValidationIssue] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_consistency(self) -> ValidationResult:
        if self.ok and self.issues:
            raise ValueError("ok=True cannot carry validation issues")
        if not self.ok and not self.issues:
            raise ValueError("ok=False requires at least one issue")
        return self

    @classmethod
    def valid(cls) -> ValidationResult:
        return cls(ok=True, issues=[])

    @classmethod
    def invalid(cls, *issues: ValidationIssue) -> ValidationResult:
        return cls(ok=False, issues=list(issues))


class HealthcheckResult(BaseModel):
    """Result of probing a configured model adapter/target."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    healthy: bool
    detail: str = ""
    latency_ms: float | None = Field(default=None, ge=0.0)
    resolved_revision: str | None = None

    @field_validator("latency_ms")
    @classmethod
    def _finite_latency(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("latency_ms must be finite")
        return value

    @field_validator("detail")
    @classmethod
    def _sanitize_detail(cls, value: str) -> str:
        return sanitize_error_message(value) or ""


class ModelCapabilities(BaseModel):
    """Declared or discovered adapter/model capabilities (`None` means unknown, per D-021)."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    chat: bool | None = None
    system_messages: bool | None = None
    json_mode: bool | None = None
    seed: bool | None = None
    streaming: bool | None = None
    tool_calls: bool | None = None
    max_context_tokens: int | None = Field(default=None, ge=1)


class ModelConfig(BaseModel):
    """Normalized model and inference configuration passed to adapters."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    provider_type: ProviderType
    model_identifier: str = Field(min_length=1, max_length=256)
    endpoint_url: str | None = None
    endpoint_scope: EndpointScope = "local"
    provider_revision: str | None = None
    timeout_seconds: float = Field(default=60.0, gt=0.0, le=600.0)
    max_retries: int = Field(default=2, ge=0, le=10)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    top_p: float | None = Field(default=None, gt=0.0, le=1.0)
    max_tokens: int | None = Field(default=None, ge=1)
    seed: int | None = None
    stop: list[str] = Field(default_factory=list)
    json_mode: bool = False
    response_schema: dict[str, Any] | None = None
    secret_ref: str | None = Field(default=None, repr=False)
    extra_params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("model_identifier")
    @classmethod
    def _check_identifier(cls, value: str) -> str:
        return check_clean_text(value, field_name="model_identifier", allow_empty=False)

    @field_validator("endpoint_url", "provider_revision")
    @classmethod
    def _check_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return check_clean_text(value, field_name="config field", allow_empty=False)

    @field_validator("stop")
    @classmethod
    def _check_stop(cls, value: list[str]) -> list[str]:
        for idx, item in enumerate(value):
            check_clean_text(item, field_name=f"stop[{idx}]", allow_empty=False)
        return value

    @field_validator("secret_ref")
    @classmethod
    def _check_secret_ref(cls, value: str | None) -> str | None:
        if value is not None:
            check_clean_text(value, field_name="secret_ref", allow_empty=False)
            if not _SECRET_REF_RE.match(value):
                raise ValueError("secret_ref must be 'env:NAME' or 'file:/abs/path'")
        return value

    @field_validator("timeout_seconds", "temperature", "top_p")
    @classmethod
    def _check_finite(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("numeric config values must be finite")
        return value

    @field_validator("response_schema", "extra_params")
    @classmethod
    def _check_json_safe(cls, value: Any) -> Any:
        if value is not None:
            canonical_json(value)
        return value

    def safe_snapshot(self) -> dict[str, Any]:
        """Serializable snapshot omitting `secret_ref` and redacting URL userinfo credentials (D-009, D-011)."""
        snap = self.model_dump(mode="json", exclude={"secret_ref"})
        if isinstance(snap.get("endpoint_url"), str):
            snap["endpoint_url"] = redact_url_userinfo(snap["endpoint_url"])
        return snap


class GenerationRequest(BaseModel):
    """Normalized adapter inference request."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    messages: list[ChatMessage] = Field(min_length=1)
    case_id: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    top_p: float | None = Field(default=None, gt=0.0, le=1.0)
    max_tokens: int | None = Field(default=None, ge=1)
    seed: int | None = None
    stop: list[str] | None = None
    json_mode: bool = False
    response_schema: dict[str, Any] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("temperature", "top_p")
    @classmethod
    def _check_finite(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("numeric request values must be finite")
        return value

    @field_validator("response_schema", "metadata")
    @classmethod
    def _check_json_safe(cls, value: Any) -> Any:
        if value is not None:
            canonical_json(value)
        return value

    def requires_system_messages(self) -> bool:
        return any(msg.role == "system" for msg in self.messages)


class TokenUsage(BaseModel):
    """Token counts paired with explicit provenance (D-005, ARCH-03)."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    token_source: TokenSource = Field(default="unknown")


class GenerationResponse(BaseModel):
    """Normalized inference outcome separate from evaluator scores (PRD §5.1)."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    status: Literal["succeeded", "failed"] = "succeeded"
    output_text: str | None = None
    finish_reason: FinishReason = "unknown"
    latency_ms: float | None = Field(default=None, ge=0.0)
    usage: TokenUsage = Field(default_factory=TokenUsage)
    attempt_count: int = Field(default=1, ge=1)
    provider_attempts: int = Field(default=1, ge=1)
    model_identifier: str | None = None
    provider_revision: str | None = None
    raw_metadata: dict[str, Any] = Field(default_factory=dict)
    error_type: AdapterErrorType | None = None
    error_message_redacted: str | None = None

    @field_validator("output_text")
    @classmethod
    def _check_output_unicode(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("output_text must be valid Unicode") from None
        return value

    @field_validator("latency_ms")
    @classmethod
    def _check_latency(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("latency_ms must be finite")
        return value

    @field_validator("raw_metadata")
    @classmethod
    def _check_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
        canonical_json(value)
        return value

    @field_validator("error_message_redacted")
    @classmethod
    def _cap_error_message(cls, value: str | None) -> str | None:
        return sanitize_error_message(value)

    @model_validator(mode="after")
    def _check_status_fields(self) -> GenerationResponse:
        if self.status == "succeeded":
            if self.output_text is None:
                raise ValueError("succeeded response must include output_text (use '' for empty text)")
            if self.error_type is not None or self.error_message_redacted is not None:
                raise ValueError("succeeded response must not set error_type or error_message_redacted")
        elif self.error_type is None:
            raise ValueError("failed response must declare error_type")
        return self
