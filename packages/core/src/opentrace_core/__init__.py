"""OpenTrace evaluation core: domain types, canonical hashing, metric accounting, comparison and regression engines."""

from importlib.metadata import version

from opentrace_core.comparison import ComparisonReport, ComparisonSide, MetricIdentity, SideItemOutcome, compare_sides
from opentrace_core.regression import GateEvaluation, RegressionPolicy, RegressionRule, evaluate_policy, evaluate_rule

__version__ = version("opentrace-core")

__all__ = [
    "ComparisonReport",
    "ComparisonSide",
    "GateEvaluation",
    "MetricIdentity",
    "RegressionPolicy",
    "RegressionRule",
    "SideItemOutcome",
    "__version__",
    "compare_sides",
    "evaluate_policy",
    "evaluate_rule",
]
