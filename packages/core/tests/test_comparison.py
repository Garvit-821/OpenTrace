"""Tests for paired comparison engine: case_hash matching, exclusions, slices, and D-008 comparability."""

from __future__ import annotations

from opentrace_core.comparison import (
    ComparisonSide,
    MetricIdentity,
    SideItemOutcome,
    compare_sides,
    metric_id_key,
)


def _ident(ev_id: str | None = "ev_v1", key: str = "exact_match") -> MetricIdentity:
    return MetricIdentity(evaluator_version_id=ev_id, metric_key=key, direction="higher_is_better")


def test_paired_comparison_excludes_changed_and_unmatched_cases() -> None:
    ident = _ident()
    mkey = metric_id_key(ident)
    base = ComparisonSide(
        run_id="r1",
        run_target_id="t1",
        dataset_version_id="dv1",
        metric_identities=[ident],
        items=[
            SideItemOutcome(
                case_key="c1",
                case_hash="sha256:111",
                language="en",
                latency_ms=10.0,
                input_tokens=10,
                output_tokens=5,
                metric_outcomes={mkey: "scored"},
                metric_scores={mkey: 1.0},
                passed=True,
            ),
            SideItemOutcome(
                case_key="c2",
                case_hash="sha256:222",
                language="es",
                latency_ms=20.0,
                input_tokens=20,
                output_tokens=10,
                metric_outcomes={mkey: "scored"},
                metric_scores={mkey: 1.0},
                passed=True,
            ),
            SideItemOutcome(
                case_key="c_base_only",
                case_hash="sha256:333",
                metric_outcomes={mkey: "scored"},
                metric_scores={mkey: 1.0},
                passed=True,
            ),
        ],
    )
    cand = ComparisonSide(
        run_id="r2",
        run_target_id="t2",
        dataset_version_id="dv1",
        metric_identities=[ident],
        items=[
            SideItemOutcome(
                case_key="c1",
                case_hash="sha256:111",
                language="en",
                latency_ms=15.0,
                input_tokens=12,
                output_tokens=8,
                metric_outcomes={mkey: "scored"},
                metric_scores={mkey: 0.0},
                passed=False,
            ),
            # Same case_key, edited case_hash -> must be excluded as case_changed.
            SideItemOutcome(
                case_key="c2",
                case_hash="sha256:222_EDITED",
                language="es",
                latency_ms=5.0,
                metric_outcomes={mkey: "scored"},
                metric_scores={mkey: 1.0},
                passed=True,
            ),
            SideItemOutcome(
                case_key="c_cand_only",
                case_hash="sha256:444",
                metric_outcomes={mkey: "scored"},
                metric_scores={mkey: 1.0},
                passed=True,
            ),
        ],
    )

    report = compare_sides(base, cand)
    assert report.matched_count == 1
    assert report.baseline_only_count == 1
    assert report.candidate_only_count == 1
    assert report.case_changed_count == 1
    assert report.compatibility == "partially_comparable"
    assert "case_hash_changed_exclusions" in report.compatibility_reasons

    overall = next(d for d in report.metric_deltas if d.slice_key == "overall")
    assert overall.paired_count == 1
    assert overall.baseline_value == 1.0
    assert overall.candidate_value == 0.0
    assert overall.delta == -1.0

    assert report.case_rows[0].case_key == "c1"
    assert report.case_rows[0].category == "newly_failed"
    assert report.inference_deltas.delta_median_latency_ms == 5.0
    assert report.inference_deltas.delta_input_tokens == 2
    assert report.inference_deltas.delta_output_tokens == 3


def test_different_evaluator_versions_with_same_metric_key_stay_distinct() -> None:
    ev1 = MetricIdentity(evaluator_version_id="ev_1", metric_key="json_valid", direction="higher_is_better")
    ev2 = MetricIdentity(evaluator_version_id="ev_2", metric_key="json_valid", direction="higher_is_better")
    side_a = ComparisonSide(
        run_id="r1", run_target_id="t1", dataset_version_id="dv1", metric_identities=[ev1], items=[]
    )
    side_b = ComparisonSide(
        run_id="r2", run_target_id="t2", dataset_version_id="dv1", metric_identities=[ev2], items=[]
    )

    report = compare_sides(side_a, side_b)
    assert report.compatibility == "not_comparable"
    assert report.metric_deltas == []
