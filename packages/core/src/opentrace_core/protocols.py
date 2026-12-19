"""Typed plugin protocols for model adapters and evaluators (PRD §6.2, ARCH-03, ARCH-04)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable

from opentrace_core.domain.cases import CanonicalCase
from opentrace_core.domain.evaluations import EvaluationResult, MetricDefinition, ResultFamily
from opentrace_core.domain.models import (
    GenerationRequest,
    GenerationResponse,
    HealthcheckResult,
    ModelCapabilities,
    ModelConfig,
    ValidationResult,
)


@runtime_checkable
class ModelAdapter(Protocol):
    """Normalized interface implemented by every model provider adapter."""

    name: str
    version: str

    def capabilities(self) -> ModelCapabilities:
        """Declare supported model/runtime features (unknowns as None)."""
        ...

    def validate_config(self, config: ModelConfig) -> ValidationResult:
        """Validate target and adapter-specific configuration before execution."""
        ...

    def generate(self, request: GenerationRequest, config: ModelConfig) -> GenerationResponse:
        """Execute synchronous single-item generation and normalize output, usage, and errors."""
        ...

    def healthcheck(self, config: ModelConfig) -> HealthcheckResult:
        """Probe whether the configured target is reachable and usable."""
        ...


@runtime_checkable
class Evaluator(Protocol):
    """Normalized interface implemented by deterministic, heuristic, and judge evaluators."""

    name: str
    version: str
    family: ResultFamily
    metric_definitions: Sequence[MetricDefinition]

    def validate_config(self, config: dict[str, Any]) -> ValidationResult:
        """Validate evaluator-specific configuration before execution."""
        ...

    def evaluate(
        self,
        case: CanonicalCase,
        output: GenerationResponse,
        config: dict[str, Any],
    ) -> list[EvaluationResult]:
        """Score a model response for one canonical case and return structured metrics."""
        ...
