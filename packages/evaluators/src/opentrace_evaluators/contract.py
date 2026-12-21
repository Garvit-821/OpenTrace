"""Reusable contract assertions for evaluator plugins (EVAL-08, ARCH-04, CC-8)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from opentrace_core.domain import (
    CanonicalCase,
    EvaluationResult,
    GenerationResponse,
    MetricDefinition,
    ValidationResult,
)
from opentrace_core.domain._sanitize import MAX_ERROR_MESSAGE_BYTES, redact_secrets, redact_url_userinfo
from opentrace_core.protocols import Evaluator


class EvaluatorContractViolation(AssertionError):
    """Raised when an evaluator plugin violates the normalized contract."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise EvaluatorContractViolation(message)


def _check_redacted_text(text: str, *, context: str) -> None:
    _require("\x00" not in text, f"{context} must not contain NUL bytes")
    _require(len(text.encode("utf-8")) <= MAX_ERROR_MESSAGE_BYTES, f"{context} exceeds {MAX_ERROR_MESSAGE_BYTES} bytes")
    _require(redact_url_userinfo(redact_secrets(text)) == text, f"{context} must be redacted")


def _assert_result_shape(
    results: Any,
    *,
    evaluator: Evaluator,
    defs_by_key: dict[str, MetricDefinition],
    context: str,
) -> list[EvaluationResult]:
    _require(isinstance(results, list) and len(results) >= 1, f"{context}: evaluate() must return non-empty list")
    validated: list[EvaluationResult] = []
    for res in results:
        _require(isinstance(res, EvaluationResult), f"{context}: result must be EvaluationResult")
        _require(res.family == evaluator.family, f"{context}: result family must match evaluator.family")
        defn = defs_by_key.get(res.metric_key)
        _require(defn is not None, f"{context}: undeclared metric_key {res.metric_key!r}")
        if res.scale is not None and defn is not None:
            _require(res.scale == defn.scale, f"{context}: result scale must match declared MetricDefinition")
        if res.direction is not None and defn is not None:
            _require(
                res.direction == defn.direction, f"{context}: result direction must match declared MetricDefinition"
            )
        if res.error_message_redacted is not None:
            _check_redacted_text(res.error_message_redacted, context=f"{context}.error_message_redacted")
        validated.append(res)
    return validated


def run_evaluator_contract(
    evaluator: Evaluator,
    valid_config: dict[str, Any],
    positive_cases: Sequence[tuple[CanonicalCase, GenerationResponse]],
    *,
    negative_cases: Sequence[tuple[CanonicalCase, GenerationResponse]] = (),
    invalid_configs: Sequence[dict[str, Any]] = (),
) -> None:
    """Verify `Evaluator` protocol metadata, config rejection, and normalized result outputs."""
    _require(
        not isinstance(evaluator, type) and isinstance(evaluator, Evaluator),
        "evaluator must be an instance implementing Evaluator protocol",
    )
    _require(isinstance(evaluator.name, str) and bool(evaluator.name.strip()), "evaluator.name must be non-blank")
    _require(
        isinstance(evaluator.version, str) and bool(evaluator.version.strip()), "evaluator.version must be non-blank"
    )
    defs = list(evaluator.metric_definitions)
    _require(len(defs) >= 1, "evaluator must expose at least one MetricDefinition")
    defs_by_key: dict[str, MetricDefinition] = {}
    for m in defs:
        _require(isinstance(m, MetricDefinition), "metric_definitions entries must be MetricDefinition")
        _require(m.family == evaluator.family, "metric_definitions family must match evaluator.family")
        _require(m.key not in defs_by_key, f"duplicate MetricDefinition key {m.key!r}")
        defs_by_key[m.key] = m

    _require(len(positive_cases) >= 1, "run_evaluator_contract requires at least one positive_case")
    _require(len(invalid_configs) >= 1, "run_evaluator_contract requires at least one invalid_config")

    ok_res = evaluator.validate_config(valid_config)
    _require(isinstance(ok_res, ValidationResult) and ok_res.ok is True, f"valid_config rejected: {ok_res}")

    sample_case, sample_resp = positive_cases[0]
    for bad_cfg in invalid_configs:
        bad_res = evaluator.validate_config(bad_cfg)
        _require(isinstance(bad_res, ValidationResult) and bad_res.ok is False, "invalid config must be rejected")
        _require(len(bad_res.issues) >= 1, "rejected config must include ValidationIssue")
        for issue in bad_res.issues:
            _check_redacted_text(issue.message, context="ValidationIssue.message")
        bad_eval_results = _assert_result_shape(
            evaluator.evaluate(sample_case, sample_resp, bad_cfg),
            evaluator=evaluator,
            defs_by_key=defs_by_key,
            context="invalid_config evaluate()",
        )
        for res in bad_eval_results:
            _require(res.status == "error", "invalid config evaluated at runtime must yield status='error'")
            _require(res.score_numeric is None, "invalid config error must not set score_numeric")
            _require(bool(res.error_type and res.error_type.strip()), "invalid config error must set error_type")

    failed_inference = GenerationResponse(status="failed", error_type="timeout", finish_reason="error")
    failed_results = _assert_result_shape(
        evaluator.evaluate(sample_case, failed_inference, valid_config),
        evaluator=evaluator,
        defs_by_key=defs_by_key,
        context="failed_inference evaluate()",
    )
    for res in failed_results:
        _require(
            res.status == "not_applicable" and res.score_numeric is None and res.error_type is None,
            "failed inference outputs must yield not_applicable instead of scored zeros or crashes",
        )

    for case, resp in positive_cases:
        results = _assert_result_shape(
            evaluator.evaluate(case, resp, valid_config),
            evaluator=evaluator,
            defs_by_key=defs_by_key,
            context="positive_case evaluate()",
        )
        _require(all(r.status == "scored" for r in results), "positive_cases must produce status='scored'")

    for case, resp in negative_cases:
        _assert_result_shape(
            evaluator.evaluate(case, resp, valid_config),
            evaluator=evaluator,
            defs_by_key=defs_by_key,
            context="negative_case evaluate()",
        )
