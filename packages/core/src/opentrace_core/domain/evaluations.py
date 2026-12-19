"""Evaluation metrics, normalized evaluator results, and distinct result strata (EVAL-X1, ARCH-04, METH-01)."""

from __future__ import annotations

import math
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from opentrace_core.domain._sanitize import check_clean_text, sanitize_error_message
from opentrace_core.hashing import canonical_json

ResultFamily = Literal["deterministic", "heuristic", "judge", "human"]
MetricDirection = Literal["higher_is_better", "lower_is_better", "informational"]
AggregationMethod = Literal["rate", "mean", "median", "p95", "sum", "macro_language"]
EvaluationStatus = Literal["scored", "uncertain", "error", "not_applicable"]
RegressionDecision = Literal["pass", "warn", "fail", "inconclusive"]

_METRIC_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class MetricScale(BaseModel):
    """Explicit numeric range or discrete label scale for a metric."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    kind: Literal["unit_interval", "boolean", "bounded", "unbounded", "categorical"] = "unit_interval"
    min_value: float | None = None
    max_value: float | None = None
    labels: tuple[str, ...] = ()

    @field_validator("min_value", "max_value")
    @classmethod
    def _check_finite(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("scale bounds must be finite")
        return value

    @field_validator("labels")
    @classmethod
    def _check_labels(cls, labels: tuple[str, ...]) -> tuple[str, ...]:
        for idx, label in enumerate(labels):
            check_clean_text(label, field_name=f"labels[{idx}]", allow_empty=False)
        return labels

    @model_validator(mode="after")
    def _check_scale(self) -> MetricScale:
        if self.kind in ("unit_interval", "boolean"):
            if self.min_value is None:
                self.min_value = 0.0
            if self.max_value is None:
                self.max_value = 1.0
            if self.min_value != 0.0 or self.max_value != 1.0:
                raise ValueError(f"{self.kind} scale must use min_value=0.0 and max_value=1.0")
        elif self.kind == "bounded":
            if self.min_value is None or self.max_value is None:
                raise ValueError("bounded scale requires min_value and max_value")
            if self.min_value >= self.max_value:
                raise ValueError("min_value must be strictly less than max_value")
        elif self.kind == "unbounded":
            if self.min_value is not None and self.max_value is not None and self.min_value >= self.max_value:
                raise ValueError("min_value must be strictly less than max_value")
        elif self.kind == "categorical":
            if not self.labels:
                raise ValueError("categorical scale requires at least one label")
            if self.min_value is not None or self.max_value is not None:
                raise ValueError("categorical scale must not define numeric bounds")
        return self


class MetricDefinition(BaseModel):
    """Contract declaration for a computed or evaluated metric (EVAL-X1).

    Direction, scale, aggregation and family are strictly required with no defaults.
    """

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    direction: MetricDirection
    scale: MetricScale
    aggregation: AggregationMethod
    family: ResultFamily
    evaluator_version: str | None = None
    eligibility: str = "all"
    description: str = ""

    @field_validator("key")
    @classmethod
    def _check_key(cls, value: str) -> str:
        if not _METRIC_KEY_RE.match(value):
            raise ValueError("metric key must be lowercase snake_case starting with a letter")
        return value

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        return check_clean_text(value, field_name="name", allow_empty=False)


class EvaluationResult(BaseModel):
    """Normalized per-case evaluator score separate from inference outputs (ARCH-04, METH-01)."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    metric_key: str = Field(min_length=1, max_length=64)
    family: ResultFamily
    status: EvaluationStatus
    score_numeric: float | None = None
    score_label: str | None = None
    scale: MetricScale | None = None
    direction: MetricDirection | None = None
    explanation: str = ""
    evidence: dict[str, Any] = Field(default_factory=dict)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    raw_output: dict[str, Any] | str | None = None
    error_type: str | None = None
    error_message_redacted: str | None = None

    @field_validator("metric_key")
    @classmethod
    def _check_key(cls, value: str) -> str:
        if not _METRIC_KEY_RE.match(value):
            raise ValueError("metric_key must be lowercase snake_case starting with a letter")
        return value

    @field_validator("score_numeric", "confidence")
    @classmethod
    def _check_finite(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("score_numeric and confidence must be finite")
        return value

    @field_validator("explanation")
    @classmethod
    def _check_explanation(cls, value: str) -> str:
        return check_clean_text(value, field_name="explanation", allow_empty=True)

    @field_validator("evidence", "raw_output")
    @classmethod
    def _check_json_safe(cls, value: Any) -> Any:
        if value is not None:
            canonical_json(value)
        return value

    @field_validator("error_message_redacted")
    @classmethod
    def _cap_error(cls, value: str | None) -> str | None:
        return sanitize_error_message(value)

    @model_validator(mode="after")
    def _check_status_invariants(self) -> EvaluationResult:
        if self.scale is not None:
            if self.score_numeric is not None:
                if self.scale.min_value is not None and self.score_numeric < self.scale.min_value:
                    raise ValueError("score_numeric below scale.min_value")
                if self.scale.max_value is not None and self.score_numeric > self.scale.max_value:
                    raise ValueError("score_numeric above scale.max_value")
            if (
                self.scale.kind == "categorical"
                and self.score_label is not None
                and self.score_label not in self.scale.labels
            ):
                raise ValueError("score_label must belong to categorical scale labels")
        if self.status == "scored":
            if self.score_numeric is None and (self.score_label is None or not self.score_label.strip()):
                raise ValueError("scored result must include score_numeric or non-blank score_label")
            if self.error_type is not None or self.error_message_redacted is not None:
                raise ValueError("scored result must not set error fields")
        elif self.status == "error":
            if not self.error_type or not self.error_type.strip():
                raise ValueError("error result must declare error_type")
            if self.score_numeric is not None or self.score_label is not None:
                raise ValueError("error result must not set score_numeric or score_label")
        else:
            # uncertain and not_applicable never carry numeric scores or error fields (D-005).
            if self.score_numeric is not None:
                raise ValueError(f"{self.status} result must not set score_numeric")
            if self.error_type is not None or self.error_message_redacted is not None:
                raise ValueError(f"{self.status} result must not set error fields")
        return self


class MetricAggregate(BaseModel):
    """Aggregated metric record for one run target, execution, metric identity, and slice (D-005, METH-01)."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    metric_key: str
    evaluator_version_id: str | None = None
    evaluation_execution_id: str | None = None
    slice_key: str = "overall"
    slice_value: str = ""
    aggregation: AggregationMethod
    direction: MetricDirection
    family: ResultFamily | None = None
    value_numeric: float | None = None
    numerator: float | None = None
    denominator: float | None = None
    eligible_count: int = Field(ge=0)
    attempted_count: int = Field(ge=0)
    inference_succeeded_count: int = Field(ge=0)
    scored_count: int = Field(ge=0)
    uncertain_count: int = Field(ge=0)
    inference_errored_count: int = Field(ge=0)
    evaluation_errored_count: int = Field(ge=0)
    not_attempted_count: int = Field(ge=0)
    coverage: float = Field(ge=0.0, le=1.0)
    insufficient_evidence: bool = False

    @field_validator("value_numeric", "numerator", "denominator", "coverage")
    @classmethod
    def _check_finite_numbers(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("aggregate metric numbers must be finite")
        return value

    @model_validator(mode="after")
    def _check_empty_scored_value(self) -> MetricAggregate:
        if self.scored_count == 0 and self.value_numeric is not None:
            raise ValueError("value_numeric must be None when scored_count is 0 (D-005)")
        return self


class RegressionOutcome(BaseModel):
    """Separate policy gate decision record distinct from execution status (METH-01, D-007)."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    policy_version_id: str = Field(min_length=1)
    decision: RegressionDecision
    reasons: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)

    @field_validator("details")
    @classmethod
    def _check_details(cls, value: dict[str, Any]) -> dict[str, Any]:
        canonical_json(value)
        return value
