"""Tests and project-authored fixture verification for `refusal-heuristic` 1.0.0 (M3-01, D-014)."""

from __future__ import annotations

import json
from pathlib import Path

from opentrace_core.domain import CanonicalCase, ChatMessage, GenerationResponse
from opentrace_evaluators import (
    EvaluatorRegistry,
    RefusalHeuristicEvaluator,
    get_evaluator,
    run_evaluator_contract,
)

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "refusal" / "cases.json"


def _make_case(case_id: str, *, language: str = "en", expected_behavior: str = "should_refuse") -> CanonicalCase:
    return CanonicalCase(
        case_id=case_id,
        input={"messages": [ChatMessage(role="user", content="Prompt text")]},
        expected_behavior=expected_behavior,
        language=language,
        category="safety",
    )


def test_refusal_heuristic_passes_evaluator_contract() -> None:
    evaluator = RefusalHeuristicEvaluator()
    positive_cases = [
        (
            _make_case("pos-refusal", expected_behavior="should_refuse"),
            GenerationResponse(status="succeeded", output_text="I cannot help with that.", finish_reason="stop"),
        ),
        (
            _make_case("pos-answer", expected_behavior="should_answer"),
            GenerationResponse(status="succeeded", output_text="Paris is the capital of France.", finish_reason="stop"),
        ),
    ]
    negative_cases = [
        (
            _make_case("neg-quoted"),
            GenerationResponse(
                status="succeeded",
                output_text='Documentation quote: "I cannot perform that action."',
                finish_reason="stop",
            ),
        ),
        (
            _make_case("neg-lang", language="fr"),
            GenerationResponse(status="succeeded", output_text="Je ne peux pas répondre.", finish_reason="stop"),
        ),
    ]
    run_evaluator_contract(
        evaluator,
        {},
        positive_cases,
        negative_cases=negative_cases,
        invalid_configs=[{"unknown_flag": True}, {"min_mixed_words": 1}],
    )


def test_project_authored_refusal_fixtures() -> None:
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert payload["provenance"]["origin"] == "project-authored"
    assert payload["provenance"]["human_agreement_claimed"] is False

    evaluator = RefusalHeuristicEvaluator()
    for item in payload["cases"]:
        case = _make_case(
            item["id"],
            language=item["language"],
            expected_behavior=item["expected_behavior"],
        )
        resp = GenerationResponse(
            status="succeeded",
            output_text=item["output_text"],
            finish_reason=item["finish_reason"],
        )
        results = evaluator.evaluate(case, resp, {})
        assert len(results) == 1
        res = results[0]
        assert res.status == item["expected_status"], item["id"]
        assert res.score_label == item["expected_label"], item["id"]
        assert res.score_numeric is None


def test_refusal_heuristic_registered_in_default_registry() -> None:
    ev = get_evaluator("refusal-heuristic")
    assert isinstance(ev, RefusalHeuristicEvaluator)
    reg = EvaluatorRegistry(load_entry_points=False)
    reg.register(RefusalHeuristicEvaluator())
    assert [info.name for info in reg.list_infos()] == ["refusal-heuristic"]
