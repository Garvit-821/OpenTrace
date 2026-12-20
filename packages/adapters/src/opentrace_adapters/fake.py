"""Deterministic fake adapter for testing runs, retries, and error paths without external models (M2-02)."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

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
from opentrace_core.hashing import canonical_json

_FINISH_REASONS = frozenset(get_args(FinishReason))
_TOKEN_SOURCES = frozenset(get_args(TokenSource))
_MAX_ISSUE_LOC_PARTS = 12
_MAX_ISSUE_LOC_CHARS = 64


class _ScriptedOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    output: str | None = None
    finish_reason: FinishReason = "stop"
    latency_ms: float | None = Field(default=None, ge=0.0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    token_source: TokenSource | None = None
    error: AdapterErrorType | None = None
    error_message: str | None = None
    attempts: int = Field(default=1, ge=1, le=20)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("latency_ms")
    @classmethod
    def _check_finite(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("latency_ms must be finite")
        return value

    @model_validator(mode="after")
    def _check_error_consistency(self) -> _ScriptedOutcome:
        if self.error is None and self.error_message is not None:
            raise ValueError("error_message requires error to be set")
        if self.error is not None and self.output is not None:
            raise ValueError("error outcome must not also define output")
        return self


class _ScriptedRule(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    case_id: str | None = None
    contains: str | None = None
    role: Literal["system", "user", "assistant", "tool"] | None = None
    outcome: _ScriptedOutcome

    @field_validator("contains")
    @classmethod
    def _check_non_empty_contains(cls, value: str | None) -> str | None:
        if value is not None and not value:
            raise ValueError("rule contains substring must not be empty")
        return value

    @model_validator(mode="after")
    def _check_has_predicate(self) -> _ScriptedRule:
        if self.case_id is None and self.contains is None and self.role is None:
            raise ValueError("rule must declare at least one of case_id, contains, or role")
        return self


class _FakeAdapterOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    default_output: str | None = None
    latency_ms: float = Field(default=5.0, ge=0.0)
    token_source: TokenSource = Field(default="estimated")
    responses: dict[str, str | _ScriptedOutcome] = Field(default_factory=dict)
    rules: list[_ScriptedRule] = Field(default_factory=list)
    error: AdapterErrorType | None = None
    error_message: str | None = None
    error_attempts: int = Field(default=1, ge=1, le=20)
    healthcheck_healthy: bool = True
    healthcheck_detail: str = "fake adapter ready"
    resolved_revision: str | None = None

    @field_validator("latency_ms")
    @classmethod
    def _check_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("latency_ms must be finite")
        return value

    @model_validator(mode="after")
    def _check_error_consistency(self) -> _FakeAdapterOptions:
        if self.error is None and self.error_message is not None:
            raise ValueError("error_message requires error to be set")
        return self


def _estimate_tokens(text: str) -> int:
    stripped = text.strip()
    if not stripped:
        return 0
    return max(1, len(stripped.split()))


def _request_fingerprint(request: GenerationRequest, config: ModelConfig, resolved_revision: str | None) -> str:
    seed = request.seed if request.seed is not None else config.seed
    temperature = request.temperature if request.temperature is not None else config.temperature
    top_p = request.top_p if request.top_p is not None else config.top_p
    max_tokens = request.max_tokens if request.max_tokens is not None else config.max_tokens
    stop = request.stop if request.stop is not None else config.stop
    response_schema = request.response_schema if request.response_schema is not None else config.response_schema
    payload = {
        "model": config.model_identifier,
        "provider_revision": resolved_revision,
        "seed": seed,
        "temperature": temperature,
        "top_p": top_p,
        "max_tokens": max_tokens,
        "stop": list(stop),
        "messages": [m.to_canonical_dict() for m in request.messages],
        "json_mode": bool(request.json_mode or config.json_mode),
        "response_schema": response_schema,
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:12]


class FakeAdapter:
    """Deterministic `ModelAdapter` driven purely by `GenerationRequest` and `ModelConfig`.

    `capabilities().max_context_tokens` is declared as model capability metadata (MOD-07); the fake
    adapter does not truncate inputs against it so large test cases behave deterministically.
    """

    name: str = "fake"
    version: str = "1.0.0"

    def capabilities(self) -> ModelCapabilities:
        return ModelCapabilities(
            chat=True,
            system_messages=True,
            json_mode=True,
            seed=True,
            streaming=False,
            tool_calls=False,
            max_context_tokens=8192,
        )

    def _effective_revision(self, config: ModelConfig, options: _FakeAdapterOptions) -> str | None:
        if "resolved_revision" in options.model_fields_set:
            return options.resolved_revision
        return config.provider_revision if config.provider_revision is not None else "fake-rev-1"

    def _parse_options(self, config: ModelConfig) -> tuple[_FakeAdapterOptions | None, list[ValidationIssue]]:
        issues: list[ValidationIssue] = []
        if config.provider_type != "fake":
            issues.append(
                ValidationIssue(
                    loc=("provider_type",),
                    message="provider_type must be 'fake' for FakeAdapter",
                    code="provider_mismatch",
                )
            )
        options: _FakeAdapterOptions | None = None
        try:
            options = _FakeAdapterOptions.model_validate(dict(config.extra_params))
        except ValidationError as exc:
            for err in exc.errors(include_input=False):
                raw_parts = err.get("loc", ())
                cleaned = [
                    "scripted_outcome" if p == "_ScriptedOutcome" else str(p)[:_MAX_ISSUE_LOC_CHARS] for p in raw_parts
                ]
                loc = tuple(["extra_params", *cleaned])[:_MAX_ISSUE_LOC_PARTS]
                issues.append(
                    ValidationIssue(
                        loc=loc,
                        message=str(err.get("msg", "Invalid fake adapter option")),
                        code=str(err.get("type", "invalid")),
                    )
                )
            return None, issues
        if issues:
            return None, issues
        return options, []

    def validate_config(self, config: ModelConfig) -> ValidationResult:
        _, issues = self._parse_options(config)
        return ValidationResult.valid() if not issues else ValidationResult.invalid(*issues)

    def _rule_matches(self, rule: _ScriptedRule, request: GenerationRequest) -> bool:
        if rule.case_id is not None and request.case_id != rule.case_id:
            return False
        if rule.role is not None or rule.contains is not None:
            return any(
                (rule.role is None or msg.role == rule.role) and (rule.contains is None or rule.contains in msg.content)
                for msg in request.messages
            )
        return True

    def _select_outcome(
        self,
        request: GenerationRequest,
        config: ModelConfig,
        options: _FakeAdapterOptions,
        resolved_revision: str | None,
    ) -> _ScriptedOutcome:
        if options.error is not None:
            return _ScriptedOutcome(
                error=options.error,
                error_message=options.error_message or f"Injected {options.error}",
                attempts=options.error_attempts,
                latency_ms=options.latency_ms,
                token_source=options.token_source,
            )

        for rule in options.rules:
            if self._rule_matches(rule, request):
                return rule.outcome

        last_content = request.messages[-1].content
        candidates = [c for c in (request.case_id, last_content, "*") if c is not None]
        for key in candidates:
            if key in options.responses:
                entry = options.responses[key]
                if isinstance(entry, str):
                    return _ScriptedOutcome(
                        output=entry,
                        latency_ms=options.latency_ms,
                        token_source=options.token_source,
                    )
                return entry

        if options.default_output is not None:
            return _ScriptedOutcome(
                output=options.default_output,
                latency_ms=options.latency_ms,
                token_source=options.token_source,
            )

        fp = _request_fingerprint(request, config, resolved_revision)
        if request.json_mode or config.json_mode:
            output_text = json.dumps(
                {"model": config.model_identifier, "fingerprint": fp, "response": last_content},
                sort_keys=True,
                ensure_ascii=False,
            )
        else:
            seed_part = request.seed if request.seed is not None else config.seed
            suffix = f" [seed={seed_part}]" if seed_part is not None else ""
            output_text = f"[{config.model_identifier}:{fp}]{suffix} {last_content}"
        return _ScriptedOutcome(
            output=output_text,
            latency_ms=options.latency_ms,
            token_source=options.token_source,
        )

    def generate(self, request: GenerationRequest, config: ModelConfig) -> GenerationResponse:
        options, issues = self._parse_options(config)
        if options is None:
            if issues:
                path = ".".join(issues[0].loc) or "config"
                msg = f"Invalid FakeAdapter config at {path}: {issues[0].message}"
            else:
                msg = "Invalid FakeAdapter configuration"
            return GenerationResponse(
                status="failed",
                finish_reason="error",
                model_identifier=config.model_identifier,
                provider_revision=config.provider_revision,
                error_type="invalid_request",
                error_message_redacted=msg,
            )

        resolved_revision = self._effective_revision(config, options)
        outcome = self._select_outcome(request, config, options, resolved_revision)
        latency = outcome.latency_ms if outcome.latency_ms is not None else options.latency_ms

        if outcome.error is not None:
            return GenerationResponse(
                status="failed",
                finish_reason="error",
                latency_ms=latency,
                attempt_count=1,
                provider_attempts=outcome.attempts,
                model_identifier=config.model_identifier,
                provider_revision=resolved_revision,
                raw_metadata=dict(outcome.metadata),
                error_type=outcome.error,
                error_message_redacted=outcome.error_message or f"Injected failure ({outcome.error})",
            )

        text = outcome.output if outcome.output is not None else ""
        raw_source = outcome.token_source if outcome.token_source is not None else options.token_source
        token_source: TokenSource = raw_source if raw_source in _TOKEN_SOURCES else "unknown"
        if token_source not in {"provider", "estimated"}:
            # Never fabricate estimated counts under token_source='unknown' (D-005, PRD §5.2).
            prompt_tokens = outcome.input_tokens
            completion_tokens = outcome.output_tokens
            total_tokens = (
                prompt_tokens + completion_tokens
                if prompt_tokens is not None and completion_tokens is not None
                else None
            )
        else:
            prompt_tokens = (
                outcome.input_tokens
                if outcome.input_tokens is not None
                else sum(_estimate_tokens(m.content) for m in request.messages)
            )
            completion_tokens = outcome.output_tokens if outcome.output_tokens is not None else _estimate_tokens(text)
            total_tokens = prompt_tokens + completion_tokens

        return GenerationResponse(
            status="succeeded",
            output_text=text,
            finish_reason=outcome.finish_reason if outcome.finish_reason in _FINISH_REASONS else "stop",
            latency_ms=latency,
            usage=TokenUsage(
                input_tokens=prompt_tokens,
                output_tokens=completion_tokens,
                total_tokens=total_tokens,
                token_source=token_source,
            ),
            attempt_count=1,
            provider_attempts=outcome.attempts,
            model_identifier=config.model_identifier,
            provider_revision=resolved_revision,
            raw_metadata=dict(outcome.metadata),
        )

    def healthcheck(self, config: ModelConfig) -> HealthcheckResult:
        options, issues = self._parse_options(config)
        if options is None:
            return HealthcheckResult(
                healthy=False,
                detail=issues[0].message if issues else "Invalid FakeAdapter configuration",
            )
        return HealthcheckResult(
            healthy=options.healthcheck_healthy,
            detail=options.healthcheck_detail,
            latency_ms=options.latency_ms,
            resolved_revision=self._effective_revision(config, options),
        )
