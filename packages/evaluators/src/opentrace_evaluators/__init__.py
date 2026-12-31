"""OpenTrace built-in evaluators (deterministic, refusal heuristic, structured output, LLM judge)."""

from importlib.metadata import version

from opentrace_evaluators.contract import EvaluatorContractViolation, run_evaluator_contract
from opentrace_evaluators.deterministic import (
    ContainsEvaluator,
    ExactMatchEvaluator,
    InstructionCheckEvaluator,
    JsonSchemaEvaluator,
    JsonValidEvaluator,
    RegexEvaluator,
)
from opentrace_evaluators.refusal import RefusalHeuristicEvaluator
from opentrace_evaluators.registry import (
    ENTRY_POINT_GROUP,
    EvaluatorError,
    EvaluatorInfo,
    EvaluatorNotFoundError,
    EvaluatorRegistry,
    get_evaluator,
    list_evaluators,
)

__version__ = version("opentrace-evaluators")

__all__ = [
    "ENTRY_POINT_GROUP",
    "ContainsEvaluator",
    "EvaluatorContractViolation",
    "EvaluatorError",
    "EvaluatorInfo",
    "EvaluatorNotFoundError",
    "EvaluatorRegistry",
    "ExactMatchEvaluator",
    "InstructionCheckEvaluator",
    "JsonSchemaEvaluator",
    "JsonValidEvaluator",
    "RefusalHeuristicEvaluator",
    "RegexEvaluator",
    "__version__",
    "get_evaluator",
    "list_evaluators",
    "run_evaluator_contract",
]
