# Authoring Custom Evaluator Plugins

OpenTrace discovers evaluator plugins through Python entry points in the `opentrace.evaluators` group (`docs/architecture.md` §2). Both built-in evaluators and custom packages implement the `Evaluator` protocol from [`opentrace_core.protocols`](../packages/core/src/opentrace_core/protocols.py).

## 1. The `Evaluator` interface

```python
from collections.abc import Sequence
from typing import Any

from opentrace_core.domain import (
    CanonicalCase,
    EvaluationResult,
    GenerationResponse,
    MetricDefinition,
    MetricScale,
    ResultFamily,
    ValidationIssue,
    ValidationResult,
)


class CustomWordCountEvaluator:
    name = "word_count_range"
    version = "1.0.0"
    family: ResultFamily = "deterministic"
    metric_definitions: Sequence[MetricDefinition] = (
        MetricDefinition(
            key="word_count_in_range",
            name="Word count in range",
            direction="higher_is_better",
            scale=MetricScale(kind="unit_interval"),
            aggregation="rate",
            family="deterministic",
            evaluator_version="1.0.0",
            eligibility="all",
        ),
    )

    def validate_config(self, config: dict[str, Any]) -> ValidationResult:
        if not isinstance(config, dict):
            return ValidationResult.invalid(ValidationIssue(loc=(), message="Config must be a mapping"))
        extra = sorted(set(config) - {"min_words"})
        if extra:
            return ValidationResult.invalid(
                ValidationIssue(loc=(extra[0],), message="Extra inputs are not permitted", code="extra_forbidden")
            )
        min_words = config.get("min_words", 1)
        if isinstance(min_words, bool) or not isinstance(min_words, int) or min_words < 0:
            return ValidationResult.invalid(
                ValidationIssue(loc=("min_words",), message="min_words must be a non-negative integer")
            )
        return ValidationResult.valid()

    def evaluate(
        self,
        case: CanonicalCase,
        output: GenerationResponse,
        config: dict[str, Any],
    ) -> list[EvaluationResult]:
        validation = self.validate_config(config)
        if not validation.ok:
            return [
                EvaluationResult(
                    metric_key="word_count_in_range",
                    family=self.family,
                    status="error",
                    error_type="invalid_evaluator_config",
                    error_message_redacted=validation.issues[0].message,
                )
            ]
        if output.status != "succeeded" or output.output_text is None:
            return [
                EvaluationResult(
                    metric_key="word_count_in_range",
                    family=self.family,
                    status="not_applicable",
                    explanation="Inference did not produce output text.",
                )
            ]
        passed = len(output.output_text.split()) >= int(config.get("min_words", 1))
        return [
            EvaluationResult(
                metric_key="word_count_in_range",
                family=self.family,
                status="scored",
                score_numeric=1.0 if passed else 0.0,
                score_label="pass" if passed else "fail",
                scale=MetricScale(kind="unit_interval"),
                direction="higher_is_better",
            )
        ]
```

## 2. Protocol and correctness invariants

- **Required metric metadata (`EVAL-X1`):** Every `MetricDefinition` must explicitly declare `direction`, `scale`, `aggregation`, and `family` (`deterministic`, `heuristic`, `judge`, or `human`). All metric definitions declared by an evaluator must match `evaluator.family`.
- **Distinct result families (`D-014`):** Keep deterministic checks (`deterministic`), refusal heuristics (`heuristic`), LLM-judge scores (`judge`), and human labels (`human`) in their proper families so UI and exports never conflate them.
- **Inference vs. evaluator errors (`METH-01`, `D-005`):**
  - When `output.status != "succeeded"`, return `status="not_applicable"` — failed inference is counted as `inference_errored`, not `0.0` and not `evaluation_errored`.
  - When the model output is malformed (e.g., invalid JSON for a JSON evaluator), return `status="scored"` with `score_numeric=0.0` and `score_label="invalid"`, **not** `status="error"`.
  - Reserve `status="error"` (with `error_type` and `score_numeric=None`) for evaluator crashes, misconfiguration, or judge provider failures.
  - Uncertain outcomes (`status="uncertain"`) must set `score_numeric=None` so ambiguous outputs never skew numeric averages.
- **Config validation (`D-011`):** Validate configuration before queuing runs (`validate_config`). Use Pydantic models with `ConfigDict(extra="forbid", hide_input_in_errors=True)` so invalid config errors report field locations without echoing raw secrets or submitted text.

## 3. Packaging and registration

Register your plugin in your distribution's `pyproject.toml`:

```toml
[project.entry-points."opentrace.evaluators"]
word_count_range = "my_package.evaluators:CustomWordCountEvaluator"
```

Install the package into the worker environment and verify discovery with:

```python
from opentrace_evaluators import get_evaluator, list_evaluators, run_evaluator_contract

info = [item for item in list_evaluators() if item.name == "word_count_range"]
plugin = get_evaluator("word_count_range")
```

Run `run_evaluator_contract(...)` in your test suite to check protocol adherence, config rejection, failed-inference handling, family matching, and redacted error bounds.

## 4. Built-in deterministic evaluators

All built-in deterministic evaluators run with `family="deterministic"` and `version="1.0.0"`:

| Name | Metric key | Key configuration options & semantics |
|---|---|---|
| `exact` | `exact_match` | `expected`, `use_reference_output` (default `true`; compares non-string `reference_output` via `canonical_json`), `case_sensitive`, `strip_whitespace`, `normalize_whitespace` |
| `contains` | `contains_match` | `substrings` (non-empty list of non-blank strings; deduplicated after casefolding), `mode` (`"all"`/`"any"`), `case_sensitive`, `negate` |
| `regex` | `regex_match` | `pattern` (compiled at validation), `flags` (`IGNORECASE`, `MULTILINE`, `DOTALL`), `match_mode` (`"search"`/`"fullmatch"`), `negate`, `max_input_chars` |
| `json_valid` | `structured_output_validity` | `allow_code_fence`, `require_type` (`"any"`/`"object"`/`"array"`), `forbid_non_finite` (rejects `NaN`, `Infinity`, and overflow literals like `1e500`) |
| `json_schema` | `structured_output_validity` | `schema` (Draft 2020-12 dict; local `#` `$ref` pointers only, depth-capped), `use_case_schema` (when `true`, `case.input.output_schema` takes precedence and config `schema` is the fallback if `case.input.output_schema` is `None`), `allow_code_fence`, `forbid_non_finite`; validates formats built into `Draft202012Validator.FORMAT_CHECKER` |
| `instruction_check` | `instruction_following_score` | `min_words`, `max_words`, `min_chars`, `max_chars`, `min_lines`, `max_lines` (counts non-blank lines), `must_start_with`, `must_end_with` (strips outer whitespace unless the configured affix itself begins/ends with whitespace), `required_substrings`, `forbidden_substrings`, `required_regexes`, `forbidden_regexes`, `must_be_json`, `max_input_chars`, `scoring` (`"fraction"`/`"all_or_nothing"`) |
