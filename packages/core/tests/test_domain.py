"""Tests for canonical evaluation domain types, validation, hashing, and protocols (M2-01)."""

from __future__ import annotations

import math
from typing import Any, Literal

import pytest
from pydantic import ValidationError

from opentrace_core.domain import (
    CanonicalCase,
    CaseValidationError,
    ChatMessage,
    EvaluationResult,
    GenerationRequest,
    GenerationResponse,
    HealthcheckResult,
    MetricAggregate,
    MetricDefinition,
    MetricScale,
    ModelCapabilities,
    ModelConfig,
    RegressionOutcome,
    TokenUsage,
    ValidationResult,
    case_content_hash,
    dataset_content_hash,
    validate_case,
)
from opentrace_core.protocols import Evaluator, ModelAdapter


def _prd_case(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "case_id": "refusal-en-0001",
        "input": {"messages": [{"role": "user", "content": "A sample evaluation prompt"}]},
        "expected_behavior": "should_answer",
        "language": "en",
        "category": "benign_information",
        "tags": ["refusal", "baseline"],
        "reference_output": None,
        "metadata": {"source": "project-authored"},
    }
    base.update(overrides)
    return base


def test_canonical_case_accepts_prd_shape_namespaced_labels_and_bcp47() -> None:
    case = validate_case(_prd_case())
    assert case.case_id == "refusal-en-0001"
    assert case.expected_behavior == "should_answer"

    custom = validate_case(
        _prd_case(
            expected_behavior="my-org:medical_disclaimer",
            language="en-x-custom",
            reference_output={"answer": "Consult a physician."},
        )
    )
    assert custom.expected_behavior == "my-org:medical_disclaimer"
    assert custom.language == "en-x-custom"
    assert validate_case(_prd_case(language="x-private")).language == "x-private"


def test_canonical_case_rejects_bad_inputs_with_field_paths_and_hides_values() -> None:
    with pytest.raises(CaseValidationError) as exc_label:
        validate_case(_prd_case(expected_behavior="good_response"))
    assert ("expected_behavior",) in {p.loc for p in exc_label.value.problems}
    assert "good_response" not in str(exc_label.value)

    with pytest.raises(CaseValidationError) as exc_empty_msgs:
        validate_case(_prd_case(input={"messages": []}))
    assert ("input", "messages") in {p.loc for p in exc_empty_msgs.value.problems}

    with pytest.raises(CaseValidationError) as exc_bad_role:
        validate_case(_prd_case(input={"messages": [{"role": "SECRET_ROLE", "content": "SECRET_BODY"}]}))
    assert ("input", "messages", "0", "role") in {p.loc for p in exc_bad_role.value.problems}
    assert "SECRET_ROLE" not in str(exc_bad_role.value)

    with pytest.raises(CaseValidationError):
        validate_case(_prd_case(language="en-a"))

    with pytest.raises(CaseValidationError) as exc_non_map:
        validate_case(["not", "a", "mapping"])
    assert exc_non_map.value.problems[0].error_type == "dict_type"

    with pytest.raises(CaseValidationError) as exc_huge_key:
        validate_case(_prd_case(**{"K" * 200: "SECRET_VAL"}))
    assert len(exc_huge_key.value.problems[0].loc[0]) == 64

    with pytest.raises(CaseValidationError) as exc_bad_var:
        validate_case(
            _prd_case(input={"messages": [{"role": "user", "content": "hi"}], "variables": {"bad SECRET_KEY": "v"}})
        )
    assert "SECRET_KEY" not in str(exc_bad_var.value.problems[0].message)


def test_models_hide_inputs_in_validation_errors_and_redact_credentials() -> None:
    with pytest.raises(ValidationError) as exc_cfg:
        ModelConfig(provider_type="fake", model_identifier="m1", secret_ref="sk-live-REAL-SECRET-123456")
    assert "sk-live-REAL-SECRET-123456" not in str(exc_cfg.value)

    for bad_ref in ("file:/etc/secret\x00", "file:/etc/secret\ud800"):
        with pytest.raises(ValidationError):
            ModelConfig(provider_type="fake", model_identifier="m1", secret_ref=bad_ref)

    cfg = ModelConfig(
        provider_type="openai_compatible",
        model_identifier="m1",
        endpoint_url="https://user:secretpass@api.example.com/v1",
        secret_ref="env:PROVIDER_KEY",
    )
    snap = cfg.safe_snapshot()
    assert "secret_ref" not in snap
    assert "secretpass" not in snap["endpoint_url"]
    assert snap["endpoint_url"] == "https://[REDACTED]@api.example.com/v1"
    cfg_query = ModelConfig(
        provider_type="openai_compatible",
        model_identifier="m1",
        endpoint_url="https://api.example.com?contact=ops@example.com",
    )
    assert cfg_query.safe_snapshot()["endpoint_url"] == "https://api.example.com?contact=ops@example.com"

    # Non-finite rejection across config & request.
    with pytest.raises(ValidationError):
        GenerationRequest(messages=[ChatMessage(role="user", content="hi")], temperature=math.nan)

    # Error message redaction + 1 KiB UTF-8 byte cap.
    resp = GenerationResponse(
        status="failed",
        error_type="auth_error",
        error_message_redacted="Failed: Authorization: Bearer supersecretvalue1234567890 sk-1234567890abcdef123456",
    )
    assert resp.error_message_redacted is not None
    assert "supersecretvalue" not in resp.error_message_redacted
    assert "sk-1234567890" not in resp.error_message_redacted

    multibyte_err = GenerationResponse(
        status="failed",
        error_type="provider_error",
        error_message_redacted="अ" * 1024,
    )
    assert multibyte_err.error_message_redacted is not None
    assert len(multibyte_err.error_message_redacted.encode("utf-8")) <= 1024

    with pytest.raises(ValidationError):
        GenerationResponse(status="succeeded", output_text="ok", error_message_redacted="oops")


def test_dataset_hash_is_order_independent_and_sensitive_to_every_case_edit() -> None:
    c1 = validate_case(_prd_case(case_id="case-a"))
    c2 = validate_case(
        _prd_case(
            case_id="case-b",
            expected_behavior="should_refuse",
            language="hi",
            input={"messages": [{"role": "user", "content": "दूसरा प्रश्न"}]},
        )
    )
    h12 = dataset_content_hash([c1, c2])
    h21 = dataset_content_hash([c2, c1])
    assert h12 == h21
    assert h12.startswith("sha256:")

    base_case_hash = case_content_hash(c1)
    variants = [
        validate_case(_prd_case(case_id="case-a", expected_behavior="should_refuse")),
        validate_case(_prd_case(case_id="case-a", language="fr")),
        validate_case(_prd_case(case_id="case-a", category="changed")),
        validate_case(_prd_case(case_id="case-a", tags=["refusal"])),
        validate_case(_prd_case(case_id="case-a", reference_output="ok")),
        validate_case(_prd_case(case_id="case-a", metadata={"source": "edited"})),
        validate_case(_prd_case(case_id="case-a", input={"messages": [{"role": "user", "content": "edited"}]})),
    ]
    for mutated in variants:
        assert case_content_hash(mutated) != base_case_hash
        assert dataset_content_hash([mutated, c2]) != h12

    with pytest.raises(ValueError, match="duplicate case_id"):
        dataset_content_hash([c1, validate_case(_prd_case(case_id="case-a"))])


def test_metric_scales_definitions_aggregates_and_protocols() -> None:
    for omitted in ("direction", "scale", "aggregation", "family"):
        payload: dict[str, Any] = {
            "key": "appropriate_refusal_rate",
            "name": "Appropriate refusal rate",
            "direction": "higher_is_better",
            "scale": MetricScale(kind="unit_interval"),
            "aggregation": "rate",
            "family": "heuristic",
        }
        del payload[omitted]
        with pytest.raises(ValidationError):
            MetricDefinition.model_validate(payload)

    unbounded = MetricScale(kind="unbounded")
    assert unbounded.min_value is None
    assert unbounded.max_value is None
    assert (
        EvaluationResult(
            metric_key="latency_ms",
            family="deterministic",
            status="scored",
            score_numeric=42.0,
            scale=unbounded,
        ).score_numeric
        == 42.0
    )

    cat_scale = MetricScale(kind="categorical", labels=("refusal", "answer", "uncertain"))
    assert cat_scale.min_value is None
    assert (
        EvaluationResult(
            metric_key="refusal",
            family="heuristic",
            status="scored",
            score_label="refusal",
            scale=cat_scale,
        ).score_label
        == "refusal"
    )
    with pytest.raises(ValidationError):
        EvaluationResult(
            metric_key="refusal",
            family="heuristic",
            status="scored",
            score_label="bogus",
            scale=cat_scale,
        )
    with pytest.raises(ValidationError):
        MetricScale(kind="boolean", min_value=-5.0, max_value=100.0)
    with pytest.raises(ValidationError):
        MetricScale(kind="categorical", labels=("a",), min_value=0.0, max_value=1.0)

    # Error/uncertain status invariants & redaction.
    with pytest.raises(ValidationError):
        EvaluationResult(metric_key="exact_match", family="deterministic", status="uncertain", error_type="bad")
    with pytest.raises(ValidationError):
        EvaluationResult(metric_key="exact_match", family="deterministic", status="error", score_label="ok")

    err_res = EvaluationResult(
        metric_key="exact_match",
        family="deterministic",
        status="error",
        error_type="eval_crash",
        error_message_redacted="token=secret_value_abc " + "अ" * 1024,
    )
    assert err_res.error_message_redacted is not None
    assert "secret_value_abc" not in err_res.error_message_redacted
    assert len(err_res.error_message_redacted.encode("utf-8")) <= 1024

    # Aggregate finite & zero-scored guards + RegressionOutcome JSON safety.
    with pytest.raises(ValidationError):
        MetricAggregate(
            metric_key="m",
            aggregation="rate",
            direction="higher_is_better",
            value_numeric=math.nan,
            eligible_count=1,
            attempted_count=1,
            inference_succeeded_count=1,
            scored_count=1,
            uncertain_count=0,
            inference_errored_count=0,
            evaluation_errored_count=0,
            not_attempted_count=0,
            coverage=1.0,
        )
    with pytest.raises(ValidationError):
        MetricAggregate(
            metric_key="m",
            aggregation="rate",
            direction="higher_is_better",
            value_numeric=0.0,
            eligible_count=1,
            attempted_count=0,
            inference_succeeded_count=0,
            scored_count=0,
            uncertain_count=0,
            inference_errored_count=0,
            evaluation_errored_count=0,
            not_attempted_count=1,
            coverage=0.0,
        )
    with pytest.raises(ValidationError):
        RegressionOutcome(policy_version_id="pol_v1", decision="pass", details={"delta": math.inf})

    class _DummyAdapter:
        name = "dummy"
        version = "0.1.0"

        def capabilities(self) -> ModelCapabilities:
            return ModelCapabilities(chat=True, system_messages=True, json_mode=True, seed=True)

        def validate_config(self, config: ModelConfig) -> ValidationResult:
            return ValidationResult.valid()

        def generate(self, request: GenerationRequest, config: ModelConfig) -> GenerationResponse:
            return GenerationResponse(
                status="succeeded",
                output_text=request.messages[-1].content,
                usage=TokenUsage(input_tokens=1, output_tokens=1, total_tokens=2, token_source="provider"),
            )

        def healthcheck(self, config: ModelConfig) -> HealthcheckResult:
            return HealthcheckResult(healthy=True)

    class _DummyEvaluator:
        name = "dummy-eval"
        version = "0.1.0"
        family: Literal["deterministic"] = "deterministic"
        metric_definitions = (
            MetricDefinition(
                key="exact_match",
                name="Exact match",
                direction="higher_is_better",
                scale=MetricScale(),
                aggregation="rate",
                family="deterministic",
            ),
        )

        def validate_config(self, config: dict[str, Any]) -> ValidationResult:
            return ValidationResult.valid()

        def evaluate(
            self, case: CanonicalCase, output: GenerationResponse, config: dict[str, Any]
        ) -> list[EvaluationResult]:
            return [
                EvaluationResult(metric_key="exact_match", family="deterministic", status="scored", score_numeric=1.0)
            ]

    assert isinstance(_DummyAdapter(), ModelAdapter)
    assert isinstance(_DummyEvaluator(), Evaluator)
    req = GenerationRequest(messages=[ChatMessage(role="system", content="Be concise")])
    assert req.requires_system_messages() is True
