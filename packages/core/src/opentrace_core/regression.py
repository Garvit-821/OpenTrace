"""Regression decision engine following the exact D-007 nine-rule precedence (M3-04)."""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from opentrace_core.comparison import ComparisonReport, MetricIdentity, metric_id_key
from opentrace_core.domain import RegressionDecision

RegressionUnits = Literal["absolute", "relative"]
CheckReasonCode = Literal[
    "not_comparable",
    "no_paired_results",
    "incomplete_coverage",
    "uncertain_present",
    "threshold_crossed",
    "insufficient_sample",
    "warn_threshold_crossed",
    "relaxed_exclusions",
    "within_threshold",
]


class RegressionRule(BaseModel):
    """Single rule inside a versioned regression policy (D-007)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_id: str | None = None
    metric_identity: MetricIdentity
    slice_key: str = "overall"
    slice_value: str = ""
    fail_magnitude: float = Field(ge=0.0)
    warn_magnitude: float | None = Field(default=None, ge=0.0)
    units: RegressionUnits = "absolute"
    min_sample_count: int = Field(default=30, ge=1, le=1_000_000)
    required: bool = True
    allow_uncertain: bool = False
    allow_incomplete_coverage: bool = False

    @field_validator("fail_magnitude", "warn_magnitude")
    @classmethod
    def _finite(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("threshold magnitude must be finite")
        return value

    @model_validator(mode="after")
    def _validate_rule(self) -> RegressionRule:
        if self.metric_identity.direction == "informational":
            raise ValueError("informational metrics cannot be gated")
        if self.warn_magnitude is not None and self.warn_magnitude > self.fail_magnitude:
            raise ValueError("warn_magnitude must be <= fail_magnitude")
        return self


class RegressionPolicy(BaseModel):
    """Collection of validated rules; requires at least one required rule (D-007)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    policy_version_id: str = Field(min_length=1)
    rules: list[RegressionRule] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_required_rule(self) -> RegressionPolicy:
        if not any(rule.required for rule in self.rules):
            raise ValueError("regression policy must contain at least one required rule")
        return self


class CheckEvaluationResult(BaseModel):
    """Outcome for one rule evaluated against a `ComparisonReport`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_id: str
    metric_id: str
    slice_key: str
    slice_value: str
    required: bool
    decision: RegressionDecision
    reason_code: CheckReasonCode
    reason_details: list[str] = Field(default_factory=list)
    paired_count: int = 0
    baseline_value: float | None = None
    candidate_value: float | None = None
    raw_magnitude: float | None = None
    effective_magnitude: float | None = None
    fail_threshold: float
    warn_threshold: float | None


class GateEvaluation(BaseModel):
    """Aggregated regression decision across all policy rules."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    policy_version_id: str
    decision: RegressionDecision
    checks: list[CheckEvaluationResult]
    exit_code: Literal[0, 1, 2]


def _compute_magnitude(
    *,
    direction: Literal["higher_is_better", "lower_is_better", "informational"],
    baseline: float,
    candidate: float,
    units: RegressionUnits,
) -> tuple[float, float, list[str]]:
    raw = (baseline - candidate) if direction == "higher_is_better" else (candidate - baseline)
    extra: list[str] = []
    if units == "absolute":
        return raw, raw, extra
    if baseline == 0.0:
        if raw > 0.0:
            extra.append("relative_zero_baseline")
            return raw, math.inf, extra
        return raw, 0.0, extra
    return raw, raw / abs(baseline), extra


def evaluate_rule(rule: RegressionRule, report: ComparisonReport, *, index: int) -> CheckEvaluationResult:
    """Evaluate a single rule strictly via the D-007 9-step ordered decision table."""
    mkey = metric_id_key(rule.metric_identity)
    rid = rule.rule_id or f"rule-{index + 1}"
    delta_row = next(
        (
            d
            for d in report.metric_deltas
            if metric_id_key(d.metric_identity) == mkey
            and d.slice_key == rule.slice_key
            and d.slice_value == rule.slice_value
        ),
        None,
    )

    # Rule 1: Different dataset version or missing metric identity on either side.
    if not report.same_dataset_version or delta_row is None:
        return CheckEvaluationResult(
            rule_id=rid,
            metric_id=mkey,
            slice_key=rule.slice_key,
            slice_value=rule.slice_value,
            required=rule.required,
            decision="inconclusive",
            reason_code="not_comparable",
            reason_details=[
                "different_dataset_version" if not report.same_dataset_version else "missing_metric_identity"
            ],
            fail_threshold=rule.fail_magnitude,
            warn_threshold=rule.warn_magnitude,
        )

    # Rule 2: No paired scored cases.
    if delta_row.paired_count == 0 or delta_row.baseline_value is None or delta_row.candidate_value is None:
        return CheckEvaluationResult(
            rule_id=rid,
            metric_id=mkey,
            slice_key=rule.slice_key,
            slice_value=rule.slice_value,
            required=rule.required,
            decision="inconclusive",
            reason_code="no_paired_results",
            fail_threshold=rule.fail_magnitude,
            warn_threshold=rule.warn_magnitude,
        )

    # Rule 3: Incomplete coverage without explicit relaxation.
    if delta_row.incomplete_coverage_count > 0 and not rule.allow_incomplete_coverage:
        return CheckEvaluationResult(
            rule_id=rid,
            metric_id=mkey,
            slice_key=rule.slice_key,
            slice_value=rule.slice_value,
            required=rule.required,
            decision="inconclusive",
            reason_code="incomplete_coverage",
            paired_count=delta_row.paired_count,
            baseline_value=delta_row.baseline_value,
            candidate_value=delta_row.candidate_value,
            fail_threshold=rule.fail_magnitude,
            warn_threshold=rule.warn_magnitude,
        )

    # Rule 4: Uncertain results without explicit relaxation.
    if delta_row.uncertain_count > 0 and not rule.allow_uncertain:
        return CheckEvaluationResult(
            rule_id=rid,
            metric_id=mkey,
            slice_key=rule.slice_key,
            slice_value=rule.slice_value,
            required=rule.required,
            decision="inconclusive",
            reason_code="uncertain_present",
            paired_count=delta_row.paired_count,
            baseline_value=delta_row.baseline_value,
            candidate_value=delta_row.candidate_value,
            fail_threshold=rule.fail_magnitude,
            warn_threshold=rule.warn_magnitude,
        )

    raw_mag, eff_mag, mag_notes = _compute_magnitude(
        direction=rule.metric_identity.direction,
        baseline=delta_row.baseline_value,
        candidate=delta_row.candidate_value,
        units=rule.units,
    )
    fail_crossed = eff_mag > rule.fail_magnitude
    warn_crossed = rule.warn_magnitude is not None and eff_mag > rule.warn_magnitude

    # Rule 5: Fail threshold strictly crossed with sufficient paired sample.
    if fail_crossed and delta_row.paired_count >= rule.min_sample_count:
        return CheckEvaluationResult(
            rule_id=rid,
            metric_id=mkey,
            slice_key=rule.slice_key,
            slice_value=rule.slice_value,
            required=rule.required,
            decision="fail",
            reason_code="threshold_crossed",
            reason_details=mag_notes,
            paired_count=delta_row.paired_count,
            baseline_value=delta_row.baseline_value,
            candidate_value=delta_row.candidate_value,
            raw_magnitude=round(raw_mag, 6),
            effective_magnitude=eff_mag if math.isfinite(eff_mag) else None,
            fail_threshold=rule.fail_magnitude,
            warn_threshold=rule.warn_magnitude,
        )

    # Rule 6: Insufficient sample count.
    if delta_row.paired_count < rule.min_sample_count:
        notes = list(mag_notes)
        if fail_crossed:
            notes.append("fail_threshold_crossed")
        return CheckEvaluationResult(
            rule_id=rid,
            metric_id=mkey,
            slice_key=rule.slice_key,
            slice_value=rule.slice_value,
            required=rule.required,
            decision="warn",
            reason_code="insufficient_sample",
            reason_details=notes,
            paired_count=delta_row.paired_count,
            baseline_value=delta_row.baseline_value,
            candidate_value=delta_row.candidate_value,
            raw_magnitude=round(raw_mag, 6),
            effective_magnitude=eff_mag if math.isfinite(eff_mag) else None,
            fail_threshold=rule.fail_magnitude,
            warn_threshold=rule.warn_magnitude,
        )

    # Rule 7: Warn threshold strictly crossed.
    if warn_crossed:
        return CheckEvaluationResult(
            rule_id=rid,
            metric_id=mkey,
            slice_key=rule.slice_key,
            slice_value=rule.slice_value,
            required=rule.required,
            decision="warn",
            reason_code="warn_threshold_crossed",
            reason_details=mag_notes,
            paired_count=delta_row.paired_count,
            baseline_value=delta_row.baseline_value,
            candidate_value=delta_row.candidate_value,
            raw_magnitude=round(raw_mag, 6),
            effective_magnitude=eff_mag if math.isfinite(eff_mag) else None,
            fail_threshold=rule.fail_magnitude,
            warn_threshold=rule.warn_magnitude,
        )

    # Rule 8: Any excluded hard cases under relaxed coverage/uncertain settings can never yield pass.
    if delta_row.relaxed_exclusion_count > 0:
        return CheckEvaluationResult(
            rule_id=rid,
            metric_id=mkey,
            slice_key=rule.slice_key,
            slice_value=rule.slice_value,
            required=rule.required,
            decision="warn",
            reason_code="relaxed_exclusions",
            reason_details=mag_notes,
            paired_count=delta_row.paired_count,
            baseline_value=delta_row.baseline_value,
            candidate_value=delta_row.candidate_value,
            raw_magnitude=round(raw_mag, 6),
            effective_magnitude=eff_mag if math.isfinite(eff_mag) else None,
            fail_threshold=rule.fail_magnitude,
            warn_threshold=rule.warn_magnitude,
        )

    # Rule 9: Passed.
    return CheckEvaluationResult(
        rule_id=rid,
        metric_id=mkey,
        slice_key=rule.slice_key,
        slice_value=rule.slice_value,
        required=rule.required,
        decision="pass",
        reason_code="within_threshold",
        reason_details=mag_notes,
        paired_count=delta_row.paired_count,
        baseline_value=delta_row.baseline_value,
        candidate_value=delta_row.candidate_value,
        raw_magnitude=round(raw_mag, 6),
        effective_magnitude=eff_mag if math.isfinite(eff_mag) else None,
        fail_threshold=rule.fail_magnitude,
        warn_threshold=rule.warn_magnitude,
    )


def evaluate_policy(policy: RegressionPolicy, report: ComparisonReport) -> GateEvaluation:
    """Aggregate required checks via D-007 precedence: fail > inconclusive > warn > pass."""
    checks = [evaluate_rule(rule, report, index=idx) for idx, rule in enumerate(policy.rules)]
    req = [c.decision for c in checks if c.required]
    decision: RegressionDecision
    exit_code: Literal[0, 1, 2]
    if "fail" in req:
        decision = "fail"
        exit_code = 1
    elif "inconclusive" in req:
        decision = "inconclusive"
        exit_code = 2
    elif "warn" in req:
        decision = "warn"
        exit_code = 2
    else:
        decision = "pass"
        exit_code = 0
    return GateEvaluation(
        policy_version_id=policy.policy_version_id,
        decision=decision,
        checks=checks,
        exit_code=exit_code,
    )
