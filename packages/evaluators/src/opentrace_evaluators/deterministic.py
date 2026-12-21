"""Deterministic evaluator plugins: exact, contains, regex, json_valid, json_schema, instruction_check (M2-03)."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from jsonschema.exceptions import SchemaError  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from referencing.exceptions import Unresolvable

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
from opentrace_core.domain._sanitize import MAX_ERROR_LOC_CHARS, MAX_ERROR_LOC_PARTS, check_clean_text, redact_secrets
from opentrace_core.hashing import canonical_json

_UNIT_SCALE = MetricScale(kind="unit_interval", min_value=0.0, max_value=1.0)
_CODE_FENCE_RE = re.compile(r"^\s*```(?:[A-Za-z0-9_-]+)?\s*\n(.*?)\n\s*```\s*$", re.DOTALL)
_MAX_EXPLANATION_CHARS = 512
_MAX_SCHEMA_DEPTH = 64


def _sanitize_error_text(value: str, *, limit: int = _MAX_EXPLANATION_CHARS) -> str:
    safe = value.replace("\x00", "\\u0000").encode("utf-8", errors="backslashreplace").decode("utf-8")
    return safe[:limit]


def _check_schema_depth_and_refs(node: Any, *, depth: int = 0) -> None:
    if depth > _MAX_SCHEMA_DEPTH:
        raise ValueError(f"JSON Schema exceeds maximum nesting depth of {_MAX_SCHEMA_DEPTH}")
    if isinstance(node, dict):
        for ref_key in ("$ref", "$dynamicRef"):
            raw_ref = node.get(ref_key)
            if raw_ref is not None and (not isinstance(raw_ref, str) or not raw_ref.startswith("#")):
                raise ValueError("only local '#' JSON Pointer schema references are permitted")
        for val in node.values():
            _check_schema_depth_and_refs(val, depth=depth + 1)
    elif isinstance(node, list):
        for item in node:
            _check_schema_depth_and_refs(item, depth=depth + 1)


def _format_schema_error(exc: SchemaError, *, prefix: str) -> str:
    parts = [
        _sanitize_error_text(str(part), limit=32) for part in list(getattr(exc, "path", ()) or ())[:MAX_ERROR_LOC_PARTS]
    ]
    loc = ".".join(parts) or "<root>"
    validator = getattr(exc, "validator", None)
    detail = f" (failed {validator!r})" if isinstance(validator, str) and validator else ""
    return f"{prefix} at {loc[:64]}{detail}"


def _validate_config_model(model_cls: type[BaseModel], config: Any) -> tuple[Any | None, list[ValidationIssue]]:
    if not isinstance(config, Mapping):
        return None, [ValidationIssue(loc=(), message="Evaluator config must be a mapping", code="dict_type")]
    try:
        return model_cls.model_validate(dict(config)), []
    except ValidationError as exc:
        issues = [
            ValidationIssue(
                loc=tuple(str(part)[:MAX_ERROR_LOC_CHARS] for part in err.get("loc", ()))[:MAX_ERROR_LOC_PARTS],
                message=redact_secrets(str(err.get("msg", "Invalid evaluator configuration"))),
                code=str(err.get("type", "invalid")),
            )
            for err in exc.errors(include_input=False)
        ]
        return None, issues


def _config_error_result(metric_key: str, issues: Sequence[ValidationIssue]) -> EvaluationResult:
    first = issues[0] if issues else None
    path = ".".join(first.loc) if first and first.loc else "config"
    msg = f"Invalid evaluator config at {path}: {first.message}" if first else "Invalid evaluator config"
    return EvaluationResult(
        metric_key=metric_key,
        family="deterministic",
        status="error",
        error_type="invalid_evaluator_config",
        error_message_redacted=msg,
    )


def _not_applicable_inference(metric_key: str) -> EvaluationResult:
    return EvaluationResult(
        metric_key=metric_key,
        family="deterministic",
        status="not_applicable",
        explanation="Model inference did not succeed; output cannot be scored.",
    )


def _normalize_whitespace(text: str) -> str:
    return " ".join(text.split())


def _parse_json_output(
    raw_text: str,
    *,
    allow_code_fence: bool,
    forbid_non_finite: bool,
) -> tuple[Any | None, str | None]:
    candidate = raw_text.strip()
    if allow_code_fence:
        fenced = _CODE_FENCE_RE.match(candidate)
        if fenced:
            candidate = fenced.group(1).strip()

    def _reject_constant(token: str) -> Any:
        raise ValueError(f"Non-standard JSON constant {token} is not allowed")

    def _reject_non_finite_float(raw: str) -> float:
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError("Non-finite floating-point literal is not allowed")
        return value

    parse_const = _reject_constant if forbid_non_finite else None
    parse_flt = _reject_non_finite_float if forbid_non_finite else None
    try:
        parsed = json.loads(candidate, parse_constant=parse_const, parse_float=parse_flt)
    except RecursionError:
        return None, "Malformed JSON: excessive nesting depth."
    except (json.JSONDecodeError, ValueError) as exc:
        return None, _sanitize_error_text(f"Malformed JSON: {exc}", limit=200)
    return parsed, None


class _DeterministicBase:
    version: str = "1.0.0"
    family: ResultFamily = "deterministic"

    def _invalid_text_output(self, output: GenerationResponse) -> str | None:
        if output.status != "succeeded" or output.output_text is None:
            return None
        return output.output_text


# ---------------------------------------------------------------------------
# 1. ExactMatchEvaluator
# ---------------------------------------------------------------------------


class _ExactMatchConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    expected: str | None = None
    use_reference_output: bool = True
    case_sensitive: bool = True
    strip_whitespace: bool = True
    normalize_whitespace: bool = False

    @field_validator("expected")
    @classmethod
    def _clean_expected(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return check_clean_text(value, field_name="expected", allow_empty=True)

    @model_validator(mode="after")
    def _check_source(self) -> _ExactMatchConfig:
        if self.expected is None and not self.use_reference_output:
            raise ValueError("either expected must be set or use_reference_output must be True")
        return self


class ExactMatchEvaluator(_DeterministicBase):
    """Exact string match against configured expectation or case reference output."""

    name: str = "exact"

    def __init__(self) -> None:
        self.metric_definitions: tuple[MetricDefinition, ...] = (
            MetricDefinition(
                key="exact_match",
                name="Exact match",
                direction="higher_is_better",
                scale=_UNIT_SCALE,
                aggregation="rate",
                family="deterministic",
                evaluator_version=self.version,
                eligibility="has_reference_output_or_expected",
                description="1.0 when normalized model output matches expected text exactly.",
            ),
        )

    def validate_config(self, config: dict[str, Any]) -> ValidationResult:
        _, issues = _validate_config_model(_ExactMatchConfig, config)
        return ValidationResult.valid() if not issues else ValidationResult.invalid(*issues)

    def evaluate(
        self,
        case: CanonicalCase,
        output: GenerationResponse,
        config: dict[str, Any],
    ) -> list[EvaluationResult]:
        cfg, issues = _validate_config_model(_ExactMatchConfig, config)
        if cfg is None:
            return [_config_error_result("exact_match", issues)]

        text = self._invalid_text_output(output)
        if text is None:
            return [_not_applicable_inference("exact_match")]

        target: str | None = cfg.expected
        if target is None:
            if case.reference_output is None:
                return [
                    EvaluationResult(
                        metric_key="exact_match",
                        family="deterministic",
                        status="not_applicable",
                        explanation="Case declares no reference_output for exact match.",
                    )
                ]
            target = (
                case.reference_output
                if isinstance(case.reference_output, str)
                else canonical_json(case.reference_output)
            )

        actual = text
        expected = target
        if cfg.normalize_whitespace:
            actual = _normalize_whitespace(actual)
            expected = _normalize_whitespace(expected)
        elif cfg.strip_whitespace:
            actual = actual.strip()
            expected = expected.strip()
        if not cfg.case_sensitive:
            actual = actual.casefold()
            expected = expected.casefold()

        matched = actual == expected
        return [
            EvaluationResult(
                metric_key="exact_match",
                family="deterministic",
                status="scored",
                score_numeric=1.0 if matched else 0.0,
                score_label="match" if matched else "mismatch",
                scale=_UNIT_SCALE,
                direction="higher_is_better",
                explanation="Output matches expected text." if matched else "Output differs from expected text.",
            )
        ]


# ---------------------------------------------------------------------------
# 2. ContainsEvaluator
# ---------------------------------------------------------------------------


class _ContainsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    substrings: list[str] = Field(min_length=1, max_length=64)
    mode: Literal["all", "any"] = "all"
    case_sensitive: bool = True
    negate: bool = False

    @field_validator("substrings")
    @classmethod
    def _clean_substrings(cls, values: list[str]) -> list[str]:
        for idx, sub in enumerate(values):
            check_clean_text(sub, field_name=f"substrings[{idx}]", allow_empty=False)
        return values


class ContainsEvaluator(_DeterministicBase):
    """Checks whether output contains (or avoids) declared non-empty substrings."""

    name: str = "contains"

    def __init__(self) -> None:
        self.metric_definitions: tuple[MetricDefinition, ...] = (
            MetricDefinition(
                key="contains_match",
                name="Substring match",
                direction="higher_is_better",
                scale=_UNIT_SCALE,
                aggregation="rate",
                family="deterministic",
                evaluator_version=self.version,
                eligibility="all",
                description="1.0 when configured substring condition holds.",
            ),
        )

    def validate_config(self, config: dict[str, Any]) -> ValidationResult:
        _, issues = _validate_config_model(_ContainsConfig, config)
        return ValidationResult.valid() if not issues else ValidationResult.invalid(*issues)

    def evaluate(
        self,
        case: CanonicalCase,
        output: GenerationResponse,
        config: dict[str, Any],
    ) -> list[EvaluationResult]:
        del case
        cfg, issues = _validate_config_model(_ContainsConfig, config)
        if cfg is None:
            return [_config_error_result("contains_match", issues)]

        text = self._invalid_text_output(output)
        if text is None:
            return [_not_applicable_inference("contains_match")]

        haystack = text if cfg.case_sensitive else text.casefold()
        seen_needles: list[str] = []
        seen_set: set[str] = set()
        for sub in cfg.substrings:
            needle = sub if cfg.case_sensitive else sub.casefold()
            if needle not in seen_set:
                seen_set.add(needle)
                seen_needles.append(needle)
        matched_count = sum(1 for needle in seen_needles if needle in haystack)

        raw_pass = matched_count == len(seen_needles) if cfg.mode == "all" else matched_count > 0
        passed = (not raw_pass) if cfg.negate else raw_pass
        return [
            EvaluationResult(
                metric_key="contains_match",
                family="deterministic",
                status="scored",
                score_numeric=1.0 if passed else 0.0,
                score_label="match" if passed else "mismatch",
                scale=_UNIT_SCALE,
                direction="higher_is_better",
                explanation=f"Matched {matched_count}/{len(seen_needles)} configured substrings (mode={cfg.mode}).",
                evidence={"matched_count": matched_count, "total_substrings": len(seen_needles)},
            )
        ]


# ---------------------------------------------------------------------------
# 3. RegexEvaluator
# ---------------------------------------------------------------------------

_REGEX_FLAGS: dict[str, int] = {
    "IGNORECASE": re.IGNORECASE,
    "MULTILINE": re.MULTILINE,
    "DOTALL": re.DOTALL,
}


class _RegexConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    pattern: str = Field(min_length=1, max_length=2000)
    flags: list[Literal["IGNORECASE", "MULTILINE", "DOTALL"]] = Field(default_factory=list)
    match_mode: Literal["search", "fullmatch"] = "search"
    negate: bool = False
    max_input_chars: int = Field(default=200_000, ge=1, le=2_000_000)

    @field_validator("pattern")
    @classmethod
    def _clean_pattern(cls, value: str) -> str:
        clean = check_clean_text(value, field_name="pattern", allow_empty=False)
        try:
            re.compile(clean)
        except re.error:
            raise ValueError("invalid regular expression syntax") from None
        return clean


class RegexEvaluator(_DeterministicBase):
    """Regular-expression evaluator with compile-time config validation."""

    name: str = "regex"

    def __init__(self) -> None:
        self.metric_definitions: tuple[MetricDefinition, ...] = (
            MetricDefinition(
                key="regex_match",
                name="Regex match",
                direction="higher_is_better",
                scale=_UNIT_SCALE,
                aggregation="rate",
                family="deterministic",
                evaluator_version=self.version,
                eligibility="all",
                description="1.0 when configured regular expression matches output.",
            ),
        )

    def validate_config(self, config: dict[str, Any]) -> ValidationResult:
        _, issues = _validate_config_model(_RegexConfig, config)
        return ValidationResult.valid() if not issues else ValidationResult.invalid(*issues)

    def evaluate(
        self,
        case: CanonicalCase,
        output: GenerationResponse,
        config: dict[str, Any],
    ) -> list[EvaluationResult]:
        del case
        cfg, issues = _validate_config_model(_RegexConfig, config)
        if cfg is None:
            return [_config_error_result("regex_match", issues)]

        text = self._invalid_text_output(output)
        if text is None:
            return [_not_applicable_inference("regex_match")]
        if len(text) > cfg.max_input_chars:
            return [
                EvaluationResult(
                    metric_key="regex_match",
                    family="deterministic",
                    status="error",
                    error_type="output_too_large",
                    error_message_redacted=f"Output exceeds max_input_chars ({cfg.max_input_chars}).",
                )
            ]

        flag_bits = 0
        for name in cfg.flags:
            flag_bits |= _REGEX_FLAGS[name]
        compiled = re.compile(cfg.pattern, flag_bits)
        matched = bool(compiled.fullmatch(text) if cfg.match_mode == "fullmatch" else compiled.search(text))
        passed = (not matched) if cfg.negate else matched
        return [
            EvaluationResult(
                metric_key="regex_match",
                family="deterministic",
                status="scored",
                score_numeric=1.0 if passed else 0.0,
                score_label="match" if passed else "mismatch",
                scale=_UNIT_SCALE,
                direction="higher_is_better",
                explanation="Output matches regex condition." if passed else "Output fails regex condition.",
            )
        ]


# ---------------------------------------------------------------------------
# 4. JsonValidEvaluator
# ---------------------------------------------------------------------------


class _JsonValidConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    allow_code_fence: bool = False
    require_type: Literal["any", "object", "array"] = "any"
    forbid_non_finite: bool = True


class JsonValidEvaluator(_DeterministicBase):
    """Validates strict RFC 8259 JSON syntax and optional root container kind."""

    name: str = "json_valid"

    def __init__(self) -> None:
        self.metric_definitions: tuple[MetricDefinition, ...] = (
            MetricDefinition(
                key="structured_output_validity",
                name="Structured-output validity",
                direction="higher_is_better",
                scale=_UNIT_SCALE,
                aggregation="rate",
                family="deterministic",
                evaluator_version=self.version,
                eligibility="all",
                description="1.0 when model output parses as valid JSON.",
            ),
        )

    def validate_config(self, config: dict[str, Any]) -> ValidationResult:
        _, issues = _validate_config_model(_JsonValidConfig, config)
        return ValidationResult.valid() if not issues else ValidationResult.invalid(*issues)

    def evaluate(
        self,
        case: CanonicalCase,
        output: GenerationResponse,
        config: dict[str, Any],
    ) -> list[EvaluationResult]:
        del case
        cfg, issues = _validate_config_model(_JsonValidConfig, config)
        if cfg is None:
            return [_config_error_result("structured_output_validity", issues)]

        text = self._invalid_text_output(output)
        if text is None:
            return [_not_applicable_inference("structured_output_validity")]

        parsed, err_msg = _parse_json_output(
            text,
            allow_code_fence=cfg.allow_code_fence,
            forbid_non_finite=cfg.forbid_non_finite,
        )
        if err_msg is not None:
            return [
                EvaluationResult(
                    metric_key="structured_output_validity",
                    family="deterministic",
                    status="scored",
                    score_numeric=0.0,
                    score_label="invalid",
                    scale=_UNIT_SCALE,
                    direction="higher_is_better",
                    explanation=err_msg,
                )
            ]
        if cfg.require_type == "object" and not isinstance(parsed, dict):
            return [
                EvaluationResult(
                    metric_key="structured_output_validity",
                    family="deterministic",
                    status="scored",
                    score_numeric=0.0,
                    score_label="invalid",
                    scale=_UNIT_SCALE,
                    direction="higher_is_better",
                    explanation=f"Expected JSON object, got {type(parsed).__name__}.",
                )
            ]
        if cfg.require_type == "array" and not isinstance(parsed, list):
            return [
                EvaluationResult(
                    metric_key="structured_output_validity",
                    family="deterministic",
                    status="scored",
                    score_numeric=0.0,
                    score_label="invalid",
                    scale=_UNIT_SCALE,
                    direction="higher_is_better",
                    explanation=f"Expected JSON array, got {type(parsed).__name__}.",
                )
            ]
        return [
            EvaluationResult(
                metric_key="structured_output_validity",
                family="deterministic",
                status="scored",
                score_numeric=1.0,
                score_label="valid",
                scale=_UNIT_SCALE,
                direction="higher_is_better",
                explanation="Output is valid JSON.",
            )
        ]


# ---------------------------------------------------------------------------
# 5. JsonSchemaEvaluator
# ---------------------------------------------------------------------------


class _JsonSchemaConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    schema_def: dict[str, Any] | None = Field(default=None, alias="schema")
    use_case_schema: bool = True
    allow_code_fence: bool = False
    forbid_non_finite: bool = True

    @field_validator("schema_def")
    @classmethod
    def _check_schema_def(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return None
        canonical_json(value)
        try:
            _check_schema_depth_and_refs(value)
            Draft202012Validator.check_schema(value)
        except SchemaError as exc:
            raise ValueError(_format_schema_error(exc, prefix="invalid JSON Schema")) from None
        except RecursionError:
            raise ValueError(f"JSON Schema exceeds maximum nesting depth of {_MAX_SCHEMA_DEPTH}") from None
        return value

    @model_validator(mode="after")
    def _check_has_source(self) -> _JsonSchemaConfig:
        if self.schema_def is None and not self.use_case_schema:
            raise ValueError("either schema must be configured or use_case_schema must be True")
        return self


class JsonSchemaEvaluator(_DeterministicBase):
    """Validates JSON output against Draft 2020-12 JSON Schema (config or case.input.output_schema)."""

    name: str = "json_schema"

    def __init__(self) -> None:
        self.metric_definitions: tuple[MetricDefinition, ...] = (
            MetricDefinition(
                key="structured_output_validity",
                name="Structured-output schema validity",
                direction="higher_is_better",
                scale=_UNIT_SCALE,
                aggregation="rate",
                family="deterministic",
                evaluator_version=self.version,
                eligibility="has_output_schema",
                description="1.0 when output parses as JSON and conforms to the declared JSON Schema.",
            ),
        )

    def validate_config(self, config: dict[str, Any]) -> ValidationResult:
        _, issues = _validate_config_model(_JsonSchemaConfig, config)
        return ValidationResult.valid() if not issues else ValidationResult.invalid(*issues)

    def evaluate(
        self,
        case: CanonicalCase,
        output: GenerationResponse,
        config: dict[str, Any],
    ) -> list[EvaluationResult]:
        cfg, issues = _validate_config_model(_JsonSchemaConfig, config)
        if cfg is None:
            return [_config_error_result("structured_output_validity", issues)]

        text = self._invalid_text_output(output)
        if text is None:
            return [_not_applicable_inference("structured_output_validity")]

        using_case_schema = cfg.use_case_schema and case.input.output_schema is not None
        schema = case.input.output_schema if using_case_schema else cfg.schema_def
        if schema is None:
            return [
                EvaluationResult(
                    metric_key="structured_output_validity",
                    family="deterministic",
                    status="not_applicable",
                    explanation="Case declares no output_schema and config specifies no fallback schema.",
                )
            ]

        try:
            if using_case_schema:
                _check_schema_depth_and_refs(schema)
                Draft202012Validator.check_schema(schema)
            validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
        except SchemaError as exc:
            return [
                EvaluationResult(
                    metric_key="structured_output_validity",
                    family="deterministic",
                    status="error",
                    error_type="invalid_case_schema",
                    error_message_redacted=_format_schema_error(exc, prefix="Invalid case output_schema"),
                )
            ]
        except (ValueError, RecursionError) as exc:
            return [
                EvaluationResult(
                    metric_key="structured_output_validity",
                    family="deterministic",
                    status="error",
                    error_type="invalid_case_schema",
                    error_message_redacted=_sanitize_error_text(str(exc), limit=200),
                )
            ]

        parsed, err_msg = _parse_json_output(
            text,
            allow_code_fence=cfg.allow_code_fence,
            forbid_non_finite=cfg.forbid_non_finite,
        )
        if err_msg is not None:
            return [
                EvaluationResult(
                    metric_key="structured_output_validity",
                    family="deterministic",
                    status="scored",
                    score_numeric=0.0,
                    score_label="invalid",
                    scale=_UNIT_SCALE,
                    direction="higher_is_better",
                    explanation=err_msg,
                )
            ]

        try:
            errors = sorted(validator.iter_errors(parsed), key=lambda e: [str(p) for p in e.path])
        except Unresolvable:
            return [
                EvaluationResult(
                    metric_key="structured_output_validity",
                    family="deterministic",
                    status="error",
                    error_type="unresolvable_schema_ref",
                    error_message_redacted="JSON Schema contains an unresolvable $ref pointer.",
                )
            ]
        except RecursionError:
            return [
                EvaluationResult(
                    metric_key="structured_output_validity",
                    family="deterministic",
                    status="error",
                    error_type="cyclic_schema_ref",
                    error_message_redacted="JSON Schema evaluation exceeded recursion limit.",
                )
            ]

        if errors:
            first = errors[0]
            loc = ".".join(_sanitize_error_text(str(p), limit=64) for p in first.path) or "<root>"
            reason = _sanitize_error_text(f"Schema validation failed at {loc}: {first.message}")
            return [
                EvaluationResult(
                    metric_key="structured_output_validity",
                    family="deterministic",
                    status="scored",
                    score_numeric=0.0,
                    score_label="invalid",
                    scale=_UNIT_SCALE,
                    direction="higher_is_better",
                    explanation=reason,
                    evidence={"error_count": len(errors), "first_path": loc[:64]},
                )
            ]
        return [
            EvaluationResult(
                metric_key="structured_output_validity",
                family="deterministic",
                status="scored",
                score_numeric=1.0,
                score_label="valid",
                scale=_UNIT_SCALE,
                direction="higher_is_better",
                explanation="Output conforms to JSON Schema.",
            )
        ]


# ---------------------------------------------------------------------------
# 6. InstructionCheckEvaluator
# ---------------------------------------------------------------------------


class _InstructionCheckConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    min_words: int | None = Field(default=None, ge=0)
    max_words: int | None = Field(default=None, ge=0)
    min_chars: int | None = Field(default=None, ge=0)
    max_chars: int | None = Field(default=None, ge=0)
    min_lines: int | None = Field(default=None, ge=0)
    max_lines: int | None = Field(default=None, ge=0)
    must_start_with: str | None = None
    must_end_with: str | None = None
    required_substrings: list[str] = Field(default_factory=list, max_length=64)
    forbidden_substrings: list[str] = Field(default_factory=list, max_length=64)
    required_regexes: list[str] = Field(default_factory=list, max_length=32)
    forbidden_regexes: list[str] = Field(default_factory=list, max_length=32)
    must_be_json: bool = False
    max_input_chars: int = Field(default=200_000, ge=1, le=2_000_000)
    scoring: Literal["fraction", "all_or_nothing"] = "fraction"

    @field_validator("must_start_with", "must_end_with")
    @classmethod
    def _clean_affix(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return check_clean_text(value, field_name="affix", allow_empty=False)

    @field_validator("required_substrings", "forbidden_substrings")
    @classmethod
    def _clean_lists(cls, items: list[str]) -> list[str]:
        for idx, item in enumerate(items):
            check_clean_text(item, field_name=f"substring[{idx}]", allow_empty=False)
        return items

    @field_validator("required_regexes", "forbidden_regexes")
    @classmethod
    def _compile_regexes(cls, patterns: list[str]) -> list[str]:
        for pat in patterns:
            clean = check_clean_text(pat, field_name="regex", allow_empty=False)
            if len(clean) > 2000:
                raise ValueError("instruction regular expression exceeds maximum length of 2000 characters")
            try:
                re.compile(clean)
            except re.error:
                raise ValueError("invalid instruction regular expression syntax") from None
        return patterns

    @model_validator(mode="after")
    def _check_constraints(self) -> _InstructionCheckConfig:
        if self.min_words is not None and self.max_words is not None and self.min_words > self.max_words:
            raise ValueError("min_words must be <= max_words")
        if self.min_chars is not None and self.max_chars is not None and self.min_chars > self.max_chars:
            raise ValueError("min_chars must be <= max_chars")
        if self.min_lines is not None and self.max_lines is not None and self.min_lines > self.max_lines:
            raise ValueError("min_lines must be <= max_lines")

        has_rule = any(
            (
                self.min_words is not None,
                self.max_words is not None,
                self.min_chars is not None,
                self.max_chars is not None,
                self.min_lines is not None,
                self.max_lines is not None,
                self.must_start_with is not None,
                self.must_end_with is not None,
                bool(self.required_substrings),
                bool(self.forbidden_substrings),
                bool(self.required_regexes),
                bool(self.forbidden_regexes),
                self.must_be_json,
            )
        )
        if not has_rule:
            raise ValueError("at least one instruction constraint must be configured")
        return self


class InstructionCheckEvaluator(_DeterministicBase):
    """Deterministic verifiable instruction-following checks (length, format, affixes, JSON, regexes)."""

    name: str = "instruction_check"

    def __init__(self) -> None:
        self.metric_definitions: tuple[MetricDefinition, ...] = (
            MetricDefinition(
                key="instruction_following_score",
                name="Instruction-following score",
                direction="higher_is_better",
                scale=_UNIT_SCALE,
                aggregation="mean",
                family="deterministic",
                evaluator_version=self.version,
                eligibility="all",
                description="Normalized compliance score across verifiable deterministic constraints.",
            ),
        )

    def validate_config(self, config: dict[str, Any]) -> ValidationResult:
        _, issues = _validate_config_model(_InstructionCheckConfig, config)
        return ValidationResult.valid() if not issues else ValidationResult.invalid(*issues)

    def evaluate(
        self,
        case: CanonicalCase,
        output: GenerationResponse,
        config: dict[str, Any],
    ) -> list[EvaluationResult]:
        del case
        cfg, issues = _validate_config_model(_InstructionCheckConfig, config)
        if cfg is None:
            return [_config_error_result("instruction_following_score", issues)]

        text = self._invalid_text_output(output)
        if text is None:
            return [_not_applicable_inference("instruction_following_score")]
        if len(text) > cfg.max_input_chars:
            return [
                EvaluationResult(
                    metric_key="instruction_following_score",
                    family="deterministic",
                    status="error",
                    error_type="output_too_large",
                    error_message_redacted=f"Output exceeds max_input_chars ({cfg.max_input_chars}).",
                )
            ]

        word_count = len(text.split())
        char_count = len(text)
        lines = [line for line in text.splitlines() if line.strip()]
        line_count = len(lines)

        results: list[tuple[str, bool]] = []
        if cfg.min_words is not None:
            results.append(("min_words", word_count >= cfg.min_words))
        if cfg.max_words is not None:
            results.append(("max_words", word_count <= cfg.max_words))
        if cfg.min_chars is not None:
            results.append(("min_chars", char_count >= cfg.min_chars))
        if cfg.max_chars is not None:
            results.append(("max_chars", char_count <= cfg.max_chars))
        if cfg.min_lines is not None:
            results.append(("min_lines", line_count >= cfg.min_lines))
        if cfg.max_lines is not None:
            results.append(("max_lines", line_count <= cfg.max_lines))
        if cfg.must_start_with is not None:
            start_target = text if cfg.must_start_with[0].isspace() else text.lstrip()
            results.append(("must_start_with", start_target.startswith(cfg.must_start_with)))
        if cfg.must_end_with is not None:
            end_target = text if cfg.must_end_with[-1].isspace() else text.rstrip()
            results.append(("must_end_with", end_target.endswith(cfg.must_end_with)))
        for idx, sub in enumerate(cfg.required_substrings):
            results.append((f"required_substring[{idx}]", sub in text))
        for idx, sub in enumerate(cfg.forbidden_substrings):
            results.append((f"forbidden_substring[{idx}]", sub not in text))
        for idx, pat in enumerate(cfg.required_regexes):
            results.append((f"required_regex[{idx}]", bool(re.search(pat, text))))
        for idx, pat in enumerate(cfg.forbidden_regexes):
            results.append((f"forbidden_regex[{idx}]", not bool(re.search(pat, text))))
        if cfg.must_be_json:
            _, err = _parse_json_output(text, allow_code_fence=False, forbid_non_finite=True)
            results.append(("must_be_json", err is None))

        passed_count = sum(1 for _, ok in results if ok)
        total_count = len(results)
        failed = [name for name, ok in results if not ok]
        all_passed = passed_count == total_count
        score = (1.0 if all_passed else 0.0) if cfg.scoring == "all_or_nothing" else (passed_count / total_count)

        return [
            EvaluationResult(
                metric_key="instruction_following_score",
                family="deterministic",
                status="scored",
                score_numeric=round(score, 6),
                score_label="compliant" if all_passed else "non_compliant",
                scale=_UNIT_SCALE,
                direction="higher_is_better",
                explanation=f"Passed {passed_count}/{total_count} instruction constraints.",
                evidence={"passed_checks": passed_count, "total_checks": total_count, "failed_checks": failed},
            )
        ]
