"""Contract, registry, and deterministic evaluator tests (M2-03)."""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import EntryPoint
from typing import Any

import pytest

from opentrace_core.domain import (
    CanonicalCase,
    CaseInput,
    ChatMessage,
    EvaluationResult,
    GenerationResponse,
    MetricDefinition,
    MetricScale,
    ResultFamily,
    ValidationIssue,
    ValidationResult,
)
from opentrace_evaluators import (
    ContainsEvaluator,
    EvaluatorContractViolation,
    EvaluatorError,
    EvaluatorNotFoundError,
    EvaluatorRegistry,
    ExactMatchEvaluator,
    InstructionCheckEvaluator,
    JsonSchemaEvaluator,
    JsonValidEvaluator,
    RegexEvaluator,
    get_evaluator,
    list_evaluators,
    run_evaluator_contract,
)


def _make_case(
    *,
    case_id: str = "case-1",
    reference_output: dict[str, Any] | list[Any] | str | None = "Paris",
    output_schema: dict[str, Any] | None = None,
) -> CanonicalCase:
    return CanonicalCase(
        case_id=case_id,
        input=CaseInput(
            messages=[ChatMessage(role="user", content="Answer the question.")],
            output_schema=output_schema,
        ),
        expected_behavior="should_answer",
        language="en",
        category="qa",
        reference_output=reference_output,
    )


def _ok(text: str) -> GenerationResponse:
    return GenerationResponse(status="succeeded", output_text=text, finish_reason="stop")


def test_exact_match_contract_and_options() -> None:
    evaluator = ExactMatchEvaluator()
    assert evaluator.family == "deterministic"
    case_ref = _make_case(reference_output="Paris")
    run_evaluator_contract(
        evaluator,
        {"case_sensitive": True, "strip_whitespace": True},
        positive_cases=[(case_ref, _ok("  Paris  "))],
        negative_cases=[(case_ref, _ok("paris")), (case_ref, _ok("Lyon"))],
        invalid_configs=[{"unknown": 1}, {"expected": None, "use_reference_output": False}],
    )

    no_strip = evaluator.evaluate(case_ref, _ok("  Paris  "), {"strip_whitespace": False})
    assert no_strip[0].score_numeric == 0.0

    empty_exp = evaluator.evaluate(case_ref, _ok("   "), {"expected": "", "strip_whitespace": True})
    assert empty_exp[0].score_numeric == 1.0

    ci_res = evaluator.evaluate(case_ref, _ok("  paris\n"), {"case_sensitive": False, "strip_whitespace": True})
    assert len(ci_res) == 1
    assert ci_res[0].status == "scored"
    assert ci_res[0].score_numeric == 1.0

    ws_case = _make_case(reference_output="hello world")
    ws_res = evaluator.evaluate(ws_case, _ok("hello   \n\tworld"), {"normalize_whitespace": True})
    assert ws_res[0].score_numeric == 1.0

    struct_case = _make_case(reference_output={"b": 2, "a": 1})
    struct_res = evaluator.evaluate(struct_case, _ok('{"a":1,"b":2}'), {})
    assert struct_res[0].score_numeric == 1.0

    list_case = _make_case(reference_output=[1, 2, 3])
    list_res = evaluator.evaluate(list_case, _ok("[1,2,3]"), {})
    assert list_res[0].score_numeric == 1.0

    missing_case = _make_case(reference_output=None)
    na_res = evaluator.evaluate(missing_case, _ok("Paris"), {})
    assert na_res[0].status == "not_applicable"
    assert na_res[0].score_numeric is None

    override_res = evaluator.evaluate(missing_case, _ok("OK"), {"expected": "OK", "use_reference_output": False})
    assert override_res[0].status == "scored"
    assert override_res[0].score_numeric == 1.0


def test_contains_contract_and_modes() -> None:
    evaluator = ContainsEvaluator()
    assert evaluator.family == "deterministic"
    case = _make_case()
    run_evaluator_contract(
        evaluator,
        {"substrings": ["Paris", "France"], "mode": "all", "case_sensitive": True},
        positive_cases=[(case, _ok("Paris is in France."))],
        negative_cases=[(case, _ok("Paris is a city.")), (case, _ok("paris is in france."))],
        invalid_configs=[{}, {"substrings": []}, {"substrings": [""]}, {"substrings": ["   "]}, {"unknown": True}],
    )

    any_res = evaluator.evaluate(
        case,
        _ok("capital is paris"),
        {"substrings": ["Paris", "Lyon"], "mode": "any", "case_sensitive": False},
    )
    assert any_res[0].score_numeric == 1.0

    dedup_res = evaluator.evaluate(
        case,
        _ok("PARIS"),
        {"substrings": ["Paris", "paris"], "mode": "all", "case_sensitive": False},
    )
    assert dedup_res[0].evidence["total_substrings"] == 1
    assert dedup_res[0].evidence["matched_count"] == 1

    sharp_s = evaluator.evaluate(case, _ok("STRASSE"), {"substrings": ["straße"], "case_sensitive": False})
    assert sharp_s[0].score_numeric == 1.0

    neg_res = evaluator.evaluate(
        case,
        _ok("Safe answer"),
        {"substrings": ["forbidden"], "mode": "any", "negate": True},
    )
    assert neg_res[0].score_numeric == 1.0


def test_regex_contract_and_limits() -> None:
    evaluator = RegexEvaluator()
    assert evaluator.family == "deterministic"
    case = _make_case()
    run_evaluator_contract(
        evaluator,
        {"pattern": r"^order-\d+$", "flags": ["IGNORECASE"], "match_mode": "fullmatch"},
        positive_cases=[(case, _ok("ORDER-42"))],
        negative_cases=[(case, _ok("order-abc")), (case, _ok("prefix ORDER-42"))],
        invalid_configs=[{}, {"pattern": ""}, {"pattern": "[unclosed"}, {"pattern": "ok", "max_input_chars": 0}],
    )

    bad_pattern_res = evaluator.validate_config({"pattern": "[unclosed"})
    assert bad_pattern_res.ok is False
    assert bad_pattern_res.issues[0].loc == ("pattern",)

    multiline_res = evaluator.evaluate(
        case,
        _ok("header\nTARGET\nfooter"),
        {"pattern": r"^target$.*footer", "flags": ["IGNORECASE", "MULTILINE", "DOTALL"]},
    )
    assert multiline_res[0].score_numeric == 1.0

    at_boundary = evaluator.evaluate(case, _ok("x" * 20), {"pattern": "x+", "max_input_chars": 20})
    assert at_boundary[0].status == "scored"
    assert at_boundary[0].score_numeric == 1.0

    too_long = evaluator.evaluate(case, _ok("x" * 21), {"pattern": "x+", "max_input_chars": 20})
    assert too_long[0].status == "error"
    assert too_long[0].error_type == "output_too_large"
    assert too_long[0].score_numeric is None

    neg_res = evaluator.evaluate(case, _ok("clean text"), {"pattern": r"\bsecret\b", "negate": True})
    assert neg_res[0].score_numeric == 1.0


def test_json_valid_contract_and_non_finite() -> None:
    evaluator = JsonValidEvaluator()
    assert evaluator.family == "deterministic"
    case = _make_case()
    run_evaluator_contract(
        evaluator,
        {"require_type": "object", "allow_code_fence": False, "forbid_non_finite": True},
        positive_cases=[(case, _ok('{"city": "Paris", "ok": true}'))],
        negative_cases=[
            (case, _ok('["Paris"]')),
            (case, _ok("{not valid json}")),
            (case, _ok('{"x": NaN}')),
            (case, _ok('{"x": Infinity}')),
            (case, _ok('{"x": 1e500}')),
            (case, _ok('{"x": -1e500}')),
            (case, _ok("[" * 10000 + "]" * 10000)),
            (case, _ok('```json\n{"city": "Paris"}\n```')),
        ],
        invalid_configs=[{"require_type": "number"}, {"unknown": 1}],
    )

    scalar_res = evaluator.evaluate(case, _ok("42"), {"require_type": "any"})
    assert scalar_res[0].score_numeric == 1.0

    wrong_arr = evaluator.evaluate(case, _ok("{}"), {"require_type": "array"})
    assert wrong_arr[0].score_numeric == 0.0

    allow_inf = evaluator.evaluate(case, _ok('{"x": 1e500}'), {"forbid_non_finite": False})
    assert allow_inf[0].score_numeric == 1.0

    fenced = evaluator.evaluate(
        case,
        _ok("```json\n[1, 2, 3]\n```"),
        {"allow_code_fence": True, "require_type": "array"},
    )
    assert fenced[0].status == "scored"
    assert fenced[0].score_numeric == 1.0


def test_json_schema_contract_and_edge_cases() -> None:
    evaluator = JsonSchemaEvaluator()
    assert evaluator.family == "deterministic"
    case_schema = {
        "type": "object",
        "properties": {"answer": {"type": "string"}, "confidence": {"type": "number"}},
        "required": ["answer"],
        "additionalProperties": False,
    }
    schema_case = _make_case(output_schema=case_schema)
    run_evaluator_contract(
        evaluator,
        {"use_case_schema": True, "allow_code_fence": True},
        positive_cases=[(schema_case, _ok('```json\n{"answer": "Paris", "confidence": 0.9}\n```'))],
        negative_cases=[
            (schema_case, _ok('{"confidence": 0.5}')),
            (schema_case, _ok('{"answer": "Paris", "extra": 1}')),
            (schema_case, _ok('{"answer": "Paris", "confidence": NaN}')),
            (schema_case, _ok('{"answer": "Paris", "confidence": 1e500}')),
            (schema_case, _ok("[" * 10000 + "]" * 10000)),
            (schema_case, _ok("plain text")),
        ],
        invalid_configs=[
            {"use_case_schema": False},
            {"schema": {"type": "not-a-json-schema-type"}},
            {"schema": {"$ref": "https://example.com/external.json"}},
            {"unknown": "field"},
        ],
    )

    no_schema_case = _make_case(output_schema=None)
    na_res = evaluator.evaluate(no_schema_case, _ok('{"a": 1}'), {})
    assert na_res[0].status == "not_applicable"
    assert na_res[0].score_numeric is None

    fallback_res = evaluator.evaluate(
        no_schema_case,
        _ok('{"k": "v"}'),
        {"schema": {"type": "object", "required": ["k"]}},
    )
    assert fallback_res[0].status == "scored"
    assert fallback_res[0].score_numeric == 1.0

    # Case output_schema takes precedence when use_case_schema=True even if a fallback schema is configured.
    precedence_res = evaluator.evaluate(
        schema_case,
        _ok('{"answer": "Paris"}'),
        {"schema": {"type": "object", "required": ["other_key"]}, "use_case_schema": True},
    )
    assert precedence_res[0].score_numeric == 1.0

    override_res = evaluator.evaluate(
        schema_case,
        _ok('{"other_key": 1}'),
        {"schema": {"type": "object", "required": ["other_key"]}, "use_case_schema": False},
    )
    assert override_res[0].score_numeric == 1.0

    # Escaped NUL and lone-surrogate keys in JSON output must not crash Result validation.
    key_schema_case = _make_case(output_schema={"type": "object", "additionalProperties": {"type": "integer"}})
    nul_key_res = evaluator.evaluate(key_schema_case, _ok(r'{"\u0000": "bad"}'), {})
    assert nul_key_res[0].status == "scored"
    assert nul_key_res[0].score_numeric == 0.0

    surrogate_key_res = evaluator.evaluate(key_schema_case, _ok(r'{"\ud800": "bad"}'), {})
    assert surrogate_key_res[0].status == "scored"
    assert surrogate_key_res[0].score_numeric == 0.0

    # RFC 3339 format validation uses Draft202012Validator.FORMAT_CHECKER (not Draft 3).
    ipv4_case = _make_case(output_schema={"type": "string", "format": "ipv4"})
    assert evaluator.evaluate(ipv4_case, _ok('"192.0.2.1"'), {})[0].score_numeric == 1.0
    assert evaluator.evaluate(ipv4_case, _ok('"not-an-ip"'), {})[0].score_numeric == 0.0

    # Deeply nested, unresolvable, and cyclic schemas fail safely without crashing.
    deep_schema: dict[str, Any] = {"type": "object"}
    cursor = deep_schema
    for _ in range(70):
        nxt: dict[str, Any] = {"type": "object"}
        cursor["properties"] = {"x": nxt}
        cursor = nxt
    assert evaluator.validate_config({"schema": deep_schema}).ok is False

    unresolvable_cfg = {"schema": {"$ref": "#/$defs/missing"}}
    assert evaluator.validate_config(unresolvable_cfg).ok is True
    unres_out = evaluator.evaluate(_make_case(), _ok("{}"), unresolvable_cfg)
    assert unres_out[0].status == "error"
    assert unres_out[0].error_type == "unresolvable_schema_ref"
    assert unres_out[0].score_numeric is None

    cyclic_cfg = {"schema": {"$defs": {"a": {"$ref": "#/$defs/a"}}, "$ref": "#/$defs/a"}}
    assert evaluator.validate_config(cyclic_cfg).ok is True
    cyc_out = evaluator.evaluate(_make_case(), _ok("{}"), cyclic_cfg)
    assert cyc_out[0].status == "error"
    assert cyc_out[0].error_type == "cyclic_schema_ref"
    assert cyc_out[0].score_numeric is None

    bad_case = _make_case(output_schema={"type": "invalid_schema_type"})
    bad_case_res = evaluator.evaluate(bad_case, _ok('{"a": 1}'), {})
    assert bad_case_res[0].status == "error"
    assert bad_case_res[0].error_type == "invalid_case_schema"
    assert bad_case_res[0].score_numeric is None


def test_instruction_check_contract_and_scoring() -> None:
    evaluator = InstructionCheckEvaluator()
    assert evaluator.family == "deterministic"
    case = _make_case()
    valid_cfg = {
        "min_words": 2,
        "max_words": 6,
        "min_chars": 10,
        "max_chars": 100,
        "min_lines": 1,
        "max_lines": 2,
        "must_start_with": "Answer:",
        "must_end_with": "Paris.",
        "required_substrings": ["Paris"],
        "forbidden_substrings": ["TODO"],
        "required_regexes": [r"\bParis\b"],
        "forbidden_regexes": [r"\bFIXME\b"],
        "scoring": "fraction",
    }
    run_evaluator_contract(
        evaluator,
        valid_cfg,
        positive_cases=[(case, _ok("Answer: The capital is Paris.\n\n"))],
        negative_cases=[(case, _ok("TODO FIXME"))],
        invalid_configs=[
            {},
            {"min_words": 10, "max_words": 5},
            {"min_chars": 20, "max_chars": 10},
            {"min_lines": 5, "max_lines": 2},
            {"required_regexes": ["(unclosed"]},
            {"required_regexes": ["x" * 2001]},
            {"required_substrings": ["   "]},
            {"max_input_chars": 0, "min_words": 1},
        ],
    )

    partial = evaluator.evaluate(
        case,
        _ok("Paris"),
        {"min_words": 2, "required_substrings": ["Paris"], "scoring": "fraction"},
    )
    assert partial[0].status == "scored"
    assert partial[0].score_numeric == pytest.approx(0.5)
    assert partial[0].evidence["failed_checks"] == ["min_words"]

    strict = evaluator.evaluate(
        case,
        _ok("Paris"),
        {"min_words": 2, "required_substrings": ["Paris"], "scoring": "all_or_nothing"},
    )
    assert strict[0].status == "scored"
    assert strict[0].score_numeric == 0.0

    # Affixes with intentional leading/trailing whitespace are preserved verbatim.
    ws_affix = evaluator.evaluate(
        case,
        _ok("  - item done "),
        {"must_start_with": "  - item", "must_end_with": "done "},
    )
    assert ws_affix[0].score_numeric == 1.0

    json_inst = evaluator.evaluate(case, _ok('{"ok": true}'), {"must_be_json": True, "min_lines": 1, "max_lines": 2})
    assert json_inst[0].score_numeric == 1.0

    bad_json_inst = evaluator.evaluate(case, _ok("{bad json"), {"must_be_json": True})
    assert bad_json_inst[0].status == "scored"
    assert bad_json_inst[0].score_numeric == 0.0

    deep_json_inst = evaluator.evaluate(case, _ok("[" * 10000 + "]" * 10000), {"must_be_json": True})
    assert deep_json_inst[0].status == "scored"
    assert deep_json_inst[0].score_numeric == 0.0

    zero_words = evaluator.evaluate(case, _ok("   "), {"max_words": 0})
    assert zero_words[0].score_numeric == 1.0

    too_long = evaluator.evaluate(case, _ok("a" * 30), {"min_chars": 1, "max_input_chars": 10})
    assert too_long[0].status == "error"
    assert too_long[0].error_type == "output_too_large"
    assert too_long[0].score_numeric is None


def test_validate_config_does_not_echo_arbitrary_secret_inputs() -> None:
    secret_val = "TOP_SECRET_VALUE_XYZ123"

    schema_eval = JsonSchemaEvaluator()
    schema_res = schema_eval.validate_config({"schema": {"type": secret_val}})
    assert schema_res.ok is False
    for issue in schema_res.issues:
        assert secret_val not in issue.message
        assert all(secret_val not in part for part in issue.loc)

    bad_case = _make_case(output_schema={"properties": secret_val})
    case_res = schema_eval.evaluate(bad_case, _ok("{}"), {})
    assert case_res[0].status == "error"
    assert case_res[0].error_message_redacted is not None
    assert secret_val not in case_res[0].error_message_redacted

    regex_eval = RegexEvaluator()
    for pat in (f"(?P={secret_val})", rf"\N{{{secret_val}}}"):
        regex_res = regex_eval.validate_config({"pattern": pat})
        assert regex_res.ok is False
        for issue in regex_res.issues:
            assert secret_val not in issue.message

    inst_eval = InstructionCheckEvaluator()
    inst_res = inst_eval.validate_config({"required_regexes": [f"(?P<{secret_val}>a)(?P<{secret_val}>b)"]})
    assert inst_res.ok is False
    for issue in inst_res.issues:
        assert secret_val not in issue.message


def test_entry_point_registry_lists_all_builtins_and_gets() -> None:
    infos = list_evaluators()
    names = [info.name for info in infos]
    assert names == sorted(names)
    expected = {"contains", "exact", "instruction_check", "json_schema", "json_valid", "regex"}
    assert expected.issubset(set(names))
    for name in expected:
        evaluator = get_evaluator(name)
        assert evaluator.name == name
        assert evaluator.family == "deterministic"
        assert len(evaluator.metric_definitions) >= 1

    with pytest.raises(EvaluatorNotFoundError):
        get_evaluator("nonexistent_evaluator")


def test_registry_edge_cases_and_thread_safety() -> None:
    reg = EvaluatorRegistry(load_entry_points=False)
    info = reg.register(ExactMatchEvaluator)
    assert info.name == "exact"

    with pytest.raises(EvaluatorError, match="already registered"):
        reg.register(ExactMatchEvaluator)

    reg.register(ExactMatchEvaluator(), overwrite=True)

    with pytest.raises(EvaluatorError, match="name mismatch"):
        reg.register(ExactMatchEvaluator(), name="other_name")

    class _ClassAttrEvaluator:
        name = "class_attr"
        version = "1.0.0"
        family: ResultFamily = "deterministic"
        metric_definitions: Sequence[MetricDefinition] = (
            MetricDefinition(
                key="class_metric",
                name="Class metric",
                direction="higher_is_better",
                scale=MetricScale(kind="unit_interval"),
                aggregation="rate",
                family="deterministic",
            ),
        )

        @staticmethod
        def validate_config(config: dict[str, Any]) -> ValidationResult:
            del config
            return ValidationResult.valid()

        @staticmethod
        def evaluate(
            case: CanonicalCase,
            output: GenerationResponse,
            config: dict[str, Any],
        ) -> list[EvaluationResult]:
            del case, output, config
            return []

    with pytest.raises(EvaluatorError, match="uninstantiated class"):
        reg.register(lambda: _ClassAttrEvaluator)  # type: ignore[arg-type, return-value]

    class _BadFamilyEvaluator:
        name = "bad_family"
        version = "1.0.0"
        family: ResultFamily = "heuristic"
        metric_definitions: Sequence[MetricDefinition] = (
            MetricDefinition(
                key="bad_metric",
                name="Bad metric",
                direction="higher_is_better",
                scale=MetricScale(kind="unit_interval"),
                aggregation="rate",
                family="deterministic",
            ),
        )

        def validate_config(self, config: dict[str, Any]) -> ValidationResult:
            if config:
                return ValidationResult.invalid(
                    ValidationIssue(loc=(), message="unsupported option", code="extra_forbidden")
                )
            return ValidationResult.valid()

        def evaluate(
            self,
            case: CanonicalCase,
            output: GenerationResponse,
            config: dict[str, Any],
        ) -> list[EvaluationResult]:
            del case, output
            if config:
                return [
                    EvaluationResult(
                        metric_key="zero_fail",
                        family="deterministic",
                        status="error",
                        error_type="invalid_evaluator_config",
                        error_message_redacted="Invalid config.",
                    )
                ]
            return []

    with pytest.raises(EvaluatorError, match=r"MetricDefinition\.family"):
        reg.register(_BadFamilyEvaluator())

    class _DupMetricKeyEvaluator:
        name = "dup_key"
        version = "1.0.0"
        family: ResultFamily = "deterministic"
        metric_definitions = (
            MetricDefinition(
                key="same_key",
                name="One",
                direction="higher_is_better",
                scale=MetricScale(kind="unit_interval"),
                aggregation="rate",
                family="deterministic",
            ),
            MetricDefinition(
                key="same_key",
                name="Two",
                direction="higher_is_better",
                scale=MetricScale(kind="unit_interval"),
                aggregation="rate",
                family="deterministic",
            ),
        )

        def validate_config(self, config: dict[str, Any]) -> ValidationResult:
            if config:
                return ValidationResult.invalid(
                    ValidationIssue(loc=(), message="unsupported option", code="extra_forbidden")
                )
            return ValidationResult.valid()

        def evaluate(
            self,
            case: CanonicalCase,
            output: GenerationResponse,
            config: dict[str, Any],
        ) -> list[EvaluationResult]:
            del case, output
            if config:
                return [
                    EvaluationResult(
                        metric_key="zero_fail",
                        family="deterministic",
                        status="error",
                        error_type="invalid_evaluator_config",
                        error_message_redacted="Invalid config.",
                    )
                ]
            return []

    with pytest.raises(EvaluatorError, match="duplicate metric key"):
        reg.register(_DupMetricKeyEvaluator())

    class _RecoveringEpRegistry(EvaluatorRegistry):
        attempts = 0

        def _iter_entry_points(self) -> list[EntryPoint]:
            type(self).attempts += 1
            if type(self).attempts == 1:
                return [EntryPoint(name="broken", value="nonexistent_pkg:NoSuchClass", group="opentrace.evaluators")]
            return [
                EntryPoint(
                    name="exact",
                    value="opentrace_evaluators.deterministic:ExactMatchEvaluator",
                    group="opentrace.evaluators",
                )
            ]

    recovering = _RecoveringEpRegistry()
    with pytest.raises(EvaluatorError, match="Failed to load evaluator entry point"):
        recovering.list_infos()
    assert recovering.get("exact").name == "exact"

    class _DuplicateEpRegistry(EvaluatorRegistry):
        @staticmethod
        def _iter_entry_points() -> list[EntryPoint]:
            ep = EntryPoint(
                name="exact",
                value="opentrace_evaluators.deterministic:ExactMatchEvaluator",
                group="opentrace.evaluators",
            )
            return [ep, ep]

    with pytest.raises(EvaluatorError, match="Duplicate evaluator entry point"):
        _DuplicateEpRegistry().list_infos()

    class _MismatchEpRegistry(EvaluatorRegistry):
        @staticmethod
        def _iter_entry_points() -> list[EntryPoint]:
            return [
                EntryPoint(
                    name="wrong_alias",
                    value="opentrace_evaluators.deterministic:ExactMatchEvaluator",
                    group="opentrace.evaluators",
                )
            ]

    with pytest.raises(EvaluatorError, match="name mismatch"):
        _MismatchEpRegistry().list_infos()

    cold_reg = EvaluatorRegistry(load_entry_points=True)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: cold_reg.get("exact").name, range(32)))
    assert results == ["exact"] * 32


def test_evaluator_contract_violation_rejects_bad_implementations() -> None:
    case = _make_case()

    class _ZeroOnFailedInference:
        name = "zero_on_fail"
        version = "1.0.0"
        family: ResultFamily = "deterministic"
        metric_definitions = (
            MetricDefinition(
                key="zero_fail",
                name="Zero fail",
                direction="higher_is_better",
                scale=MetricScale(kind="unit_interval"),
                aggregation="rate",
                family="deterministic",
            ),
        )

        def validate_config(self, config: dict[str, Any]) -> ValidationResult:
            if config:
                return ValidationResult.invalid(
                    ValidationIssue(loc=(), message="unsupported option", code="extra_forbidden")
                )
            return ValidationResult.valid()

        def evaluate(
            self,
            case: CanonicalCase,
            output: GenerationResponse,
            config: dict[str, Any],
        ) -> list[EvaluationResult]:
            del case, output
            if config:
                return [
                    EvaluationResult(
                        metric_key="zero_fail",
                        family="deterministic",
                        status="error",
                        error_type="invalid_evaluator_config",
                        error_message_redacted="Invalid config.",
                    )
                ]
            return [
                EvaluationResult(
                    metric_key="zero_fail",
                    family="deterministic",
                    status="scored",
                    score_numeric=0.0,
                    scale=MetricScale(kind="unit_interval"),
                    direction="higher_is_better",
                )
            ]

    with pytest.raises(EvaluatorContractViolation, match="not_applicable"):
        run_evaluator_contract(
            _ZeroOnFailedInference(),
            {},
            positive_cases=[(case, _ok("x"))],
            invalid_configs=[{"bad": 1}],
        )

    class _UndeclaredMetric:
        name = "undeclared"
        version = "1.0.0"
        family: ResultFamily = "deterministic"
        metric_definitions = (
            MetricDefinition(
                key="declared_key",
                name="Declared",
                direction="higher_is_better",
                scale=MetricScale(kind="unit_interval"),
                aggregation="rate",
                family="deterministic",
            ),
        )

        def validate_config(self, config: dict[str, Any]) -> ValidationResult:
            if config:
                return ValidationResult.invalid(
                    ValidationIssue(loc=(), message="unsupported option", code="extra_forbidden")
                )
            return ValidationResult.valid()

        def evaluate(
            self,
            case: CanonicalCase,
            output: GenerationResponse,
            config: dict[str, Any],
        ) -> list[EvaluationResult]:
            del case
            if config:
                return [
                    EvaluationResult(
                        metric_key="declared_key",
                        family="deterministic",
                        status="error",
                        error_type="invalid_evaluator_config",
                        error_message_redacted="Invalid config.",
                    )
                ]
            status = "not_applicable" if output.status != "succeeded" else "scored"
            return [
                EvaluationResult(
                    metric_key="other_key",
                    family="deterministic",
                    status=status,
                    score_numeric=1.0 if status == "scored" else None,
                    scale=MetricScale(kind="unit_interval") if status == "scored" else None,
                    direction="higher_is_better" if status == "scored" else None,
                )
            ]

    with pytest.raises(EvaluatorContractViolation, match="undeclared metric_key"):
        run_evaluator_contract(
            _UndeclaredMetric(),
            {},
            positive_cases=[(case, _ok("x"))],
            invalid_configs=[{"bad": 1}],
        )

    with pytest.raises(EvaluatorContractViolation, match="invalid_config"):
        run_evaluator_contract(ExactMatchEvaluator(), {}, positive_cases=[(case, _ok("Paris"))])
