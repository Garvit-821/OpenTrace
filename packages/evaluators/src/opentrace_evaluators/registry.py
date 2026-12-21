"""Thread-safe entry-point registry for built-in and custom evaluator plugins (`opentrace.evaluators`)."""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from importlib.metadata import EntryPoint, entry_points
from typing import Any

from pydantic import BaseModel, ConfigDict

from opentrace_core.domain import MetricDefinition, ResultFamily
from opentrace_core.domain._sanitize import check_clean_text
from opentrace_core.protocols import Evaluator

ENTRY_POINT_GROUP = "opentrace.evaluators"


class EvaluatorError(RuntimeError):
    """Base error raised for evaluator registration, loading, or protocol violations."""

    code = "evaluator_error"


class EvaluatorNotFoundError(EvaluatorError):
    """Raised when an evaluator implementation name is unknown."""

    code = "evaluator_not_found"


class EvaluatorInfo(BaseModel):
    """Metadata describing a registered evaluator implementation."""

    model_config = ConfigDict(frozen=True)

    name: str
    version: str
    family: ResultFamily
    metric_definitions: tuple[MetricDefinition, ...]
    entry_point: str | None = None


def _build_info(evaluator: Evaluator, entry_point: str | None = None) -> EvaluatorInfo:
    try:
        defs = tuple(evaluator.metric_definitions)
    except Exception as exc:
        raise EvaluatorError(f"Evaluator metric_definitions failed: {type(exc).__name__}") from None
    if not defs:
        raise EvaluatorError("Evaluator must declare at least one MetricDefinition")
    seen_keys: set[str] = set()
    for metric in defs:
        if not isinstance(metric, MetricDefinition):
            raise EvaluatorError("Evaluator metric_definitions entries must be MetricDefinition")
        if metric.family != evaluator.family:
            raise EvaluatorError("MetricDefinition.family must match Evaluator.family (D-014)")
        if metric.key in seen_keys:
            raise EvaluatorError(f"Evaluator declares duplicate metric key {metric.key!r}")
        seen_keys.add(metric.key)
    return EvaluatorInfo(
        name=evaluator.name,
        version=evaluator.version,
        family=evaluator.family,
        metric_definitions=defs,
        entry_point=entry_point,
    )


def _coerce_evaluator(target: Any, expected_name: str | None = None) -> tuple[Evaluator, EvaluatorInfo]:
    try:
        instance = (
            target() if isinstance(target, type) or (callable(target) and not isinstance(target, Evaluator)) else target
        )
    except Exception as exc:
        raise EvaluatorError(f"Failed to instantiate evaluator plugin: {type(exc).__name__}") from None
    if isinstance(instance, type) or not isinstance(instance, Evaluator):
        raise EvaluatorError("Plugin must evaluate to an Evaluator instance, not an uninstantiated class")
    if not isinstance(instance.name, str):
        raise EvaluatorError("Evaluator must declare a non-blank string name")
    if not isinstance(instance.version, str):
        raise EvaluatorError("Evaluator must declare a non-blank string version")
    try:
        check_clean_text(instance.name, field_name="evaluator.name", allow_empty=False)
        check_clean_text(instance.version, field_name="evaluator.version", allow_empty=False)
    except ValueError as exc:
        raise EvaluatorError(f"Invalid evaluator metadata: {exc}") from None
    if not isinstance(instance.metric_definitions, Sequence):
        raise EvaluatorError("Evaluator metric_definitions must be a sequence")
    if expected_name is not None and instance.name != expected_name:
        raise EvaluatorError(f"Evaluator name mismatch for registered entry {expected_name!r}")
    info = _build_info(instance)
    return instance, info


class EvaluatorRegistry:
    """Thread-safe registry supporting `opentrace.evaluators` entry points and programmatic registration."""

    def __init__(self, *, load_entry_points: bool = True) -> None:
        self._lock = threading.RLock()
        self._evaluators: dict[str, tuple[Evaluator, str | None]] = {}
        self._entry_points_loaded = not load_entry_points

    def _ensure_entry_points_loaded(self) -> None:
        with self._lock:
            if self._entry_points_loaded:
                return
            staged: dict[str, tuple[Evaluator, str | None]] = {}
            for ep in self._iter_entry_points():
                if ep.name in staged or ep.name in self._evaluators:
                    raise EvaluatorError(f"Duplicate evaluator entry point {ep.name!r}")
                try:
                    loaded = ep.load()
                except Exception as exc:
                    raise EvaluatorError(
                        f"Failed to load evaluator entry point {ep.name!r}: {type(exc).__name__}"
                    ) from None
                evaluator, _ = _coerce_evaluator(loaded, expected_name=ep.name)
                staged[ep.name] = (evaluator, ep.value)
            self._evaluators.update(staged)
            self._entry_points_loaded = True

    @staticmethod
    def _iter_entry_points() -> list[EntryPoint]:
        return list(entry_points(group=ENTRY_POINT_GROUP))

    def register(
        self,
        evaluator_or_factory: Evaluator | Callable[[], Evaluator],
        *,
        name: str | None = None,
        overwrite: bool = False,
    ) -> EvaluatorInfo:
        with self._lock:
            self._ensure_entry_points_loaded()
            evaluator, info = _coerce_evaluator(evaluator_or_factory, expected_name=name)
            key = name or evaluator.name
            if key in self._evaluators and not overwrite:
                raise EvaluatorError(f"Evaluator {key!r} is already registered")
            self._evaluators[key] = (evaluator, None)
            return info

    def get(self, name: str) -> Evaluator:
        with self._lock:
            self._ensure_entry_points_loaded()
            entry = self._evaluators.get(name)
            if entry is None:
                available = ", ".join(sorted(self._evaluators)) or "(none)"
                raise EvaluatorNotFoundError(f"Unknown evaluator {name!r}; available: {available}")
            return entry[0]

    def list_infos(self) -> list[EvaluatorInfo]:
        with self._lock:
            self._ensure_entry_points_loaded()
            return [_build_info(evaluator, ep_val) for _, (evaluator, ep_val) in sorted(self._evaluators.items())]


_DEFAULT_REGISTRY = EvaluatorRegistry(load_entry_points=True)


def get_evaluator(name: str) -> Evaluator:
    """Return the registered `Evaluator` for ``name`` or raise `EvaluatorNotFoundError`."""
    return _DEFAULT_REGISTRY.get(name)


def list_evaluators() -> list[EvaluatorInfo]:
    """List registered evaluators with their names, versions, families, and metric definitions."""
    return _DEFAULT_REGISTRY.list_infos()
