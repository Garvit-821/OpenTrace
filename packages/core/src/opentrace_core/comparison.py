"""Paired comparison engine with case_hash matching and D-008 comparability rules (M3-03)."""

from __future__ import annotations

import statistics
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from opentrace_core.domain import EvaluationStatus, MetricDirection, ResultFamily

ComparabilityClass = Literal["comparable", "partially_comparable", "not_comparable"]
ExclusionReason = Literal[
    "baseline_only",
    "candidate_only",
    "case_changed",
    "missing_outcome",
    "uncertain",
    "error",
]
CaseChangeCategory = Literal["newly_failed", "newly_passed", "changed", "unchanged"]


class MetricIdentity(BaseModel):
    """Canonical metric identity tuple `(evaluator_version_id, metric_key)` (D-008)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    evaluator_version_id: str | None = None
    metric_key: str = Field(min_length=1, max_length=64)
    label: str | None = None
    direction: MetricDirection = "higher_is_better"
    family: ResultFamily | None = None


class SideItemOutcome(BaseModel):
    """Per-case inference and metric outcome supplied by one side of a comparison."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    case_key: str = Field(min_length=1)
    case_hash: str = Field(min_length=1)
    language: str = "en"
    category: str = "general"
    tags: tuple[str, ...] = ()
    inference_status: Literal["succeeded", "failed", "pending", "cancelled", "skipped"] = "succeeded"
    latency_ms: float | None = Field(default=None, ge=0.0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    metric_outcomes: dict[str, EvaluationStatus] = Field(default_factory=dict)
    metric_scores: dict[str, float | None] = Field(default_factory=dict)
    passed: bool | None = None


class ComparisonSide(BaseModel):
    """Dataset version, items, and metric identities for baseline or candidate."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str = Field(min_length=1)
    run_target_id: str = Field(min_length=1)
    dataset_version_id: str = Field(min_length=1)
    metric_identities: list[MetricIdentity] = Field(default_factory=list)
    items: list[SideItemOutcome] = Field(default_factory=list)


class ExcludedCase(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    case_key: str
    reason: ExclusionReason
    metric_id: str | None = None


class PairedMetricDelta(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    metric_identity: MetricIdentity
    slice_key: str = "overall"
    slice_value: str = ""
    paired_count: int = Field(ge=0)
    eligible_baseline_count: int = Field(ge=0)
    eligible_candidate_count: int = Field(ge=0)
    uncertain_count: int = Field(ge=0)
    incomplete_coverage_count: int = Field(ge=0)
    relaxed_exclusion_count: int = Field(ge=0)
    baseline_value: float | None
    candidate_value: float | None
    delta: float | None


class CaseComparisonRow(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    case_key: str
    case_hash: str
    baseline_passed: bool | None
    candidate_passed: bool | None
    baseline_latency_ms: float | None
    candidate_latency_ms: float | None
    category: CaseChangeCategory


class InferenceDeltaSummary(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    paired_count: int = Field(ge=0)
    baseline_median_latency_ms: float | None
    candidate_median_latency_ms: float | None
    delta_median_latency_ms: float | None
    baseline_total_input_tokens: int
    candidate_total_input_tokens: int
    delta_input_tokens: int
    baseline_total_output_tokens: int
    candidate_total_output_tokens: int
    delta_output_tokens: int


class ComparisonReport(BaseModel):
    """Structured paired comparison report conforming to D-005 and D-008."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    compatibility: ComparabilityClass
    compatibility_reasons: list[str]
    same_dataset_version: bool
    matched_count: int = Field(ge=0)
    baseline_only_count: int = Field(ge=0)
    candidate_only_count: int = Field(ge=0)
    case_changed_count: int = Field(ge=0)
    exclusions: list[ExcludedCase]
    metric_deltas: list[PairedMetricDelta]
    case_rows: list[CaseComparisonRow]
    inference_deltas: InferenceDeltaSummary

    @model_validator(mode="after")
    def _check_not_comparable_reasons(self) -> ComparisonReport:
        if not self.compatibility_reasons:
            raise ValueError("compatibility_reasons must never be empty")
        return self


def metric_id_key(identity: MetricIdentity) -> str:
    """Stable lookup key combining `(evaluator_version_id, metric_key)` per D-008."""
    return f"{identity.evaluator_version_id or 'inference'}::{identity.metric_key}"


def _classify_case(base: SideItemOutcome, cand: SideItemOutcome) -> CaseChangeCategory:
    if base.passed is True and cand.passed is False:
        return "newly_failed"
    if base.passed is False and cand.passed is True:
        return "newly_passed"
    if base.passed != cand.passed:
        return "changed"
    # Same pass/fail boolean, check if per-metric numeric scores shifted.
    all_keys = set(base.metric_scores) | set(cand.metric_scores)
    for k in all_keys:
        if base.metric_scores.get(k) != cand.metric_scores.get(k):
            return "changed"
    return "unchanged"


def _slices_for(item: SideItemOutcome) -> list[tuple[str, str]]:
    slices: list[tuple[str, str]] = [
        ("overall", ""),
        ("language", item.language),
        ("category", item.category),
    ]
    for tag in sorted(set(item.tags)):
        slices.append(("tag", tag))
    return slices


def compare_sides(baseline: ComparisonSide, candidate: ComparisonSide) -> ComparisonReport:
    """Compare two targets by `(case_key, case_hash)` and compute D-005 / D-008 deltas."""
    same_dataset = baseline.dataset_version_id == candidate.dataset_version_id
    base_by_key = {item.case_key: item for item in baseline.items}
    cand_by_key = {item.case_key: item for item in candidate.items}
    all_keys = sorted(set(base_by_key) | set(cand_by_key))

    paired: list[tuple[SideItemOutcome, SideItemOutcome]] = []
    exclusions: list[ExcludedCase] = []
    baseline_only = 0
    candidate_only = 0
    case_changed = 0

    for key in all_keys:
        b_item = base_by_key.get(key)
        c_item = cand_by_key.get(key)
        if b_item is not None and c_item is None:
            baseline_only += 1
            exclusions.append(ExcludedCase(case_key=key, reason="baseline_only"))
            continue
        if c_item is not None and b_item is None:
            candidate_only += 1
            exclusions.append(ExcludedCase(case_key=key, reason="candidate_only"))
            continue
        if c_item is None or b_item is None:
            continue
        if b_item.case_hash != c_item.case_hash:
            case_changed += 1
            exclusions.append(ExcludedCase(case_key=key, reason="case_changed"))
            continue
        paired.append((b_item, c_item))

    base_metrics = {metric_id_key(m): m for m in baseline.metric_identities}
    cand_metrics = {metric_id_key(m): m for m in candidate.metric_identities}
    shared_keys = sorted(set(base_metrics) & set(cand_metrics))
    missing_metric = set(base_metrics) != set(cand_metrics)

    metric_deltas: list[PairedMetricDelta] = []
    any_incomplete = False

    for mkey in shared_keys:
        ident = base_metrics[mkey]
        slice_pairs: dict[tuple[str, str], list[tuple[SideItemOutcome, SideItemOutcome]]] = {}
        for b_item, c_item in paired:
            for sl in _slices_for(b_item):
                slice_pairs.setdefault(sl, []).append((b_item, c_item))

        for (s_key, s_val), rows in sorted(slice_pairs.items()):
            b_scores: list[float] = []
            c_scores: list[float] = []
            uncertain_cnt = 0
            incomplete_cnt = 0
            relaxed_excl_cnt = 0

            for b_item, c_item in rows:
                b_stat = b_item.metric_outcomes.get(mkey)
                c_stat = c_item.metric_outcomes.get(mkey)
                if b_stat == "uncertain" or c_stat == "uncertain":
                    uncertain_cnt += 1
                    relaxed_excl_cnt += 1
                    if s_key == "overall":
                        exclusions.append(ExcludedCase(case_key=b_item.case_key, reason="uncertain", metric_id=mkey))
                    continue
                if b_stat != "scored" or c_stat != "scored":
                    if b_stat in ("error", None) or c_stat in ("error", None):
                        incomplete_cnt += 1
                        relaxed_excl_cnt += 1
                        reason: ExclusionReason = (
                            "error" if (b_stat == "error" or c_stat == "error") else "missing_outcome"
                        )
                        if s_key == "overall":
                            exclusions.append(ExcludedCase(case_key=b_item.case_key, reason=reason, metric_id=mkey))
                    continue
                b_val = b_item.metric_scores.get(mkey)
                c_val = c_item.metric_scores.get(mkey)
                if b_val is None or c_val is None:
                    incomplete_cnt += 1
                    relaxed_excl_cnt += 1
                    continue
                b_scores.append(float(b_val))
                c_scores.append(float(c_val))

            if incomplete_cnt > 0 and s_key == "overall":
                any_incomplete = True

            paired_n = len(b_scores)
            b_mean = round(sum(b_scores) / paired_n, 6) if paired_n > 0 else None
            c_mean = round(sum(c_scores) / paired_n, 6) if paired_n > 0 else None
            delta = round(c_mean - b_mean, 6) if (b_mean is not None and c_mean is not None) else None

            metric_deltas.append(
                PairedMetricDelta(
                    metric_identity=ident,
                    slice_key=s_key,
                    slice_value=s_val,
                    paired_count=paired_n,
                    eligible_baseline_count=len(rows) + (baseline_only if s_key == "overall" else 0),
                    eligible_candidate_count=len(rows) + (candidate_only if s_key == "overall" else 0),
                    uncertain_count=uncertain_cnt,
                    incomplete_coverage_count=incomplete_cnt,
                    relaxed_exclusion_count=relaxed_excl_cnt
                    + (baseline_only + candidate_only + case_changed if s_key == "overall" else 0),
                    baseline_value=b_mean,
                    candidate_value=c_mean,
                    delta=delta,
                )
            )

    case_rows = [
        CaseComparisonRow(
            case_key=b_item.case_key,
            case_hash=b_item.case_hash,
            baseline_passed=b_item.passed,
            candidate_passed=c_item.passed,
            baseline_latency_ms=b_item.latency_ms,
            candidate_latency_ms=c_item.latency_ms,
            category=_classify_case(b_item, c_item),
        )
        for b_item, c_item in paired
    ]

    b_lat = [b.latency_ms for b, c in paired if b.latency_ms is not None and c.latency_ms is not None]
    c_lat = [c.latency_ms for b, c in paired if b.latency_ms is not None and c.latency_ms is not None]
    b_med = round(float(statistics.median(b_lat)), 3) if b_lat else None
    c_med = round(float(statistics.median(c_lat)), 3) if c_lat else None
    d_med = round(c_med - b_med, 3) if (b_med is not None and c_med is not None) else None

    b_in = sum(b.input_tokens or 0 for b, _ in paired)
    c_in = sum(c.input_tokens or 0 for _, c in paired)
    b_out = sum(b.output_tokens or 0 for b, _ in paired)
    c_out = sum(c.output_tokens or 0 for _, c in paired)

    reasons: list[str] = []
    if len(paired) == 0:
        compat: ComparabilityClass = "not_comparable"
        reasons.append("no_matched_cases")
    else:
        if not same_dataset:
            reasons.append("different_dataset_version")
        if missing_metric:
            reasons.append("metric_identity_mismatch")
        if any_incomplete:
            reasons.append("incomplete_coverage")
        if case_changed > 0:
            reasons.append("case_hash_changed_exclusions")
        if (
            same_dataset
            and not missing_metric
            and not any_incomplete
            and baseline_only == 0
            and candidate_only == 0
            and case_changed == 0
        ):
            compat = "comparable"
            reasons = ["full_paired_coverage"]
        else:
            compat = "partially_comparable"

    return ComparisonReport(
        compatibility=compat,
        compatibility_reasons=reasons,
        same_dataset_version=same_dataset,
        matched_count=len(paired),
        baseline_only_count=baseline_only,
        candidate_only_count=candidate_only,
        case_changed_count=case_changed,
        exclusions=exclusions,
        metric_deltas=metric_deltas,
        case_rows=case_rows,
        inference_deltas=InferenceDeltaSummary(
            paired_count=len(b_lat),
            baseline_median_latency_ms=b_med,
            candidate_median_latency_ms=c_med,
            delta_median_latency_ms=d_med,
            baseline_total_input_tokens=b_in,
            candidate_total_input_tokens=c_in,
            delta_input_tokens=c_in - b_in,
            baseline_total_output_tokens=b_out,
            candidate_total_output_tokens=c_out,
            delta_output_tokens=c_out - b_out,
        ),
    )
