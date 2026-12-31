"""Tests for D-007 regression decision engine: thresholds, hard-case guard, and precedence."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from opentrace_core.comparison import (
    ComparisonSide,
    MetricIdentity,
    SideItemOutcome,
    compare_sides,
    metric_id_key,
)
from opentrace_core.regression import RegressionPolicy, RegressionRule, evaluate_policy


def _build_report(
    *,
    count: int = 30,
    base_score: float = 1.0,
    cand_score: float = 1.0,
    dataset_a: str = "dv1",
    dataset_b: str = "dv1",
    cand_error_last: bool = False,
    cand_uncertain_last: bool = False,
    metric_ev_id: str = "ev1",
):
    ident = MetricIdentity(evaluator_version_id=metric_ev_id, metric_key="compliance", direction="higher_is_better")
    mkey = metric_id_key(ident)
    base_items = []
    cand_items = []
    for idx in range(count):
        base_items.append(
            SideItemOutcome(
                case_key=f"c-{idx}",
                case_hash=f"sha256:{idx}",
                metric_outcomes={mkey: "scored"},
                metric_scores={mkey: base_score},
                passed=base_score == 1.0,
            )
        )
        stat = "scored"
        score: float | None = cand_score
        if cand_error_last and idx == count - 1:
            stat = "error"
            score = None
        elif cand_uncertain_last and idx == count - 1:
            stat = "uncertain"
            score = None
        cand_items.append(
            SideItemOutcome(
                case_key=f"c-{idx}",
                case_hash=f"sha256:{idx}",
                metric_outcomes={mkey: stat},  # type: ignore[arg-type]
                metric_scores={mkey: score},
                passed=score == 1.0 if score is not None else False,
            )
        )
    return ident, compare_sides(
        ComparisonSide(
            run_id="r1", run_target_id="t1", dataset_version_id=dataset_a, metric_identities=[ident], items=base_items
        ),
        ComparisonSide(
            run_id="r2", run_target_id="t2", dataset_version_id=dataset_b, metric_identities=[ident], items=cand_items
        ),
    )


def test_strict_threshold_and_decision_outcomes() -> None:
    # Equal magnitude does NOT cross strict threshold -> pass.
    ident, eq_report = _build_report(count=30, base_score=0.9, cand_score=0.8)
    policy = RegressionPolicy(
        policy_version_id="pv1",
        rules=[RegressionRule(metric_identity=ident, fail_magnitude=0.100001, min_sample_count=30)],
    )
    # Use exact float comparison at boundary 0.1 with 1.0 vs 0.9:
    ident2, exact_rep = _build_report(count=30, base_score=1.0, cand_score=0.5)
    boundary_pol = RegressionPolicy(
        policy_version_id="pv1",
        rules=[RegressionRule(metric_identity=ident2, fail_magnitude=0.5, min_sample_count=30)],
    )
    assert evaluate_policy(boundary_pol, exact_rep).decision == "pass"

    fail_pol = RegressionPolicy(
        policy_version_id="pv1",
        rules=[RegressionRule(metric_identity=ident2, fail_magnitude=0.49, min_sample_count=30)],
    )
    fail_res = evaluate_policy(fail_pol, exact_rep)
    assert fail_res.decision == "fail"
    assert fail_res.exit_code == 1
    assert fail_res.checks[0].reason_code == "threshold_crossed"

    # Insufficient sample warns.
    _, small_rep = _build_report(count=5, base_score=1.0, cand_score=0.5)
    small_res = evaluate_policy(fail_pol, small_rep)
    assert small_res.decision == "warn"
    assert small_res.exit_code == 2
    assert small_res.checks[0].reason_code == "insufficient_sample"
    assert evaluate_policy(policy, eq_report).decision == "pass"


def test_hard_cases_and_relaxations_never_produce_pass() -> None:
    ident, err_rep = _build_report(count=30, cand_error_last=True)
    strict_pol = RegressionPolicy(
        policy_version_id="pv1",
        rules=[RegressionRule(metric_identity=ident, fail_magnitude=0.05, min_sample_count=10)],
    )
    strict_out = evaluate_policy(strict_pol, err_rep)
    assert strict_out.decision == "inconclusive"
    assert strict_out.checks[0].reason_code == "incomplete_coverage"

    # Even with allow_incomplete_coverage=True, excluded errored item prevents `pass`.
    relaxed_pol = RegressionPolicy(
        policy_version_id="pv1",
        rules=[
            RegressionRule(
                metric_identity=ident,
                fail_magnitude=0.05,
                min_sample_count=10,
                allow_incomplete_coverage=True,
            )
        ],
    )
    relaxed_out = evaluate_policy(relaxed_pol, err_rep)
    assert relaxed_out.decision == "warn"
    assert relaxed_out.checks[0].reason_code == "relaxed_exclusions"

    # Uncertain without relaxation -> inconclusive; across datasets -> inconclusive.
    _, unc_rep = _build_report(count=30, cand_uncertain_last=True)
    assert evaluate_policy(strict_pol, unc_rep).decision == "inconclusive"

    _, diff_ds_rep = _build_report(count=30, dataset_a="dv1", dataset_b="dv2")
    assert evaluate_policy(strict_pol, diff_ds_rep).decision == "inconclusive"
    assert evaluate_policy(strict_pol, diff_ds_rep).checks[0].reason_code == "not_comparable"


def test_relative_zero_baseline_and_validation() -> None:
    low_ident = MetricIdentity(evaluator_version_id=None, metric_key="error_rate", direction="lower_is_better")
    mkey = metric_id_key(low_ident)
    report = compare_sides(
        ComparisonSide(
            run_id="r1",
            run_target_id="t1",
            dataset_version_id="dv1",
            metric_identities=[low_ident],
            items=[
                SideItemOutcome(
                    case_key=f"c{i}",
                    case_hash=f"h{i}",
                    metric_outcomes={mkey: "scored"},
                    metric_scores={mkey: 0.0},
                )
                for i in range(30)
            ],
        ),
        ComparisonSide(
            run_id="r2",
            run_target_id="t2",
            dataset_version_id="dv1",
            metric_identities=[low_ident],
            items=[
                SideItemOutcome(
                    case_key=f"c{i}",
                    case_hash=f"h{i}",
                    metric_outcomes={mkey: "scored"},
                    metric_scores={mkey: 0.1},
                )
                for i in range(30)
            ],
        ),
    )
    pol = RegressionPolicy(
        policy_version_id="pv1",
        rules=[RegressionRule(metric_identity=low_ident, fail_magnitude=0.2, units="relative", min_sample_count=30)],
    )
    res = evaluate_policy(pol, report)
    assert res.decision == "fail"
    assert "relative_zero_baseline" in res.checks[0].reason_details

    with pytest.raises(ValidationError):
        RegressionRule(
            metric_identity=MetricIdentity(evaluator_version_id="e1", metric_key="info", direction="informational"),
            fail_magnitude=0.1,
        )
    with pytest.raises(ValidationError):
        RegressionPolicy(
            policy_version_id="pv1",
            rules=[RegressionRule(metric_identity=low_ident, fail_magnitude=0.1, required=False)],
        )
