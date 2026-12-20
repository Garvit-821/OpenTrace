"""Entry-point adapter discovery and explicit plugin registry (`opentrace.adapters`, ARCH-03)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from importlib.metadata import EntryPoint, entry_points
from typing import Any

from pydantic import BaseModel, ConfigDict

from opentrace_core.domain import ModelCapabilities
from opentrace_core.protocols import ModelAdapter

ENTRY_POINT_GROUP = "opentrace.adapters"


class AdapterError(RuntimeError):
    """Base error for adapter lookup or loading failures."""

    code = "adapter_error"


class AdapterNotFoundError(AdapterError):
    """Raised when a requested adapter name is not registered."""

    code = "adapter_not_found"


class AdapterInfo(BaseModel):
    """Metadata describing one registered adapter."""

    model_config = ConfigDict(frozen=True)

    name: str
    version: str
    capabilities: ModelCapabilities
    entry_point: str | None = None


def _build_info(adapter: ModelAdapter, entry_point: str | None = None) -> AdapterInfo:
    try:
        caps = adapter.capabilities()
    except Exception as exc:
        raise AdapterError(f"Adapter capabilities() failed: {type(exc).__name__}") from None
    if not isinstance(caps, ModelCapabilities):
        raise AdapterError("Adapter capabilities() must return ModelCapabilities")
    return AdapterInfo(
        name=adapter.name,
        version=adapter.version,
        capabilities=caps,
        entry_point=entry_point,
    )


def _coerce_adapter(target: Any, expected_name: str | None = None) -> tuple[ModelAdapter, ModelCapabilities]:
    try:
        instance = (
            target()
            if isinstance(target, type) or (callable(target) and not isinstance(target, ModelAdapter))
            else target
        )
    except Exception as exc:
        raise AdapterError(f"Failed to instantiate adapter plugin: {type(exc).__name__}") from None
    if not isinstance(instance, ModelAdapter):
        raise AdapterError("Plugin does not implement ModelAdapter protocol")
    if not isinstance(instance.name, str) or not instance.name.strip():
        raise AdapterError("Adapter must declare a non-blank string name")
    if not isinstance(instance.version, str) or not instance.version.strip():
        raise AdapterError("Adapter must declare a non-blank string version")
    if expected_name is not None and instance.name != expected_name:
        raise AdapterError(f"Adapter name mismatch for registered entry {expected_name!r}")
    info = _build_info(instance)
    return instance, info.capabilities


class AdapterRegistry:
    """Thread-safe registry supporting `opentrace.adapters` entry points and explicit registration."""

    def __init__(self, *, load_entry_points: bool = True) -> None:
        self._lock = threading.RLock()
        self._adapters: dict[str, tuple[ModelAdapter, str | None]] = {}
        self._entry_points_loaded = not load_entry_points

    def _ensure_entry_points_loaded(self) -> None:
        with self._lock:
            if self._entry_points_loaded:
                return
            staged: dict[str, tuple[ModelAdapter, str | None]] = {}
            for ep in self._iter_entry_points():
                if ep.name in staged or ep.name in self._adapters:
                    raise AdapterError(f"Duplicate adapter entry point {ep.name!r}")
                try:
                    loaded = ep.load()
                except Exception as exc:
                    raise AdapterError(
                        f"Failed to load adapter entry point {ep.name!r}: {type(exc).__name__}"
                    ) from None
                adapter, _ = _coerce_adapter(loaded, expected_name=ep.name)
                staged[ep.name] = (adapter, ep.value)
            # Only flip _entry_points_loaded once every entry point validates cleanly.
            self._adapters.update(staged)
            self._entry_points_loaded = True

    @staticmethod
    def _iter_entry_points() -> list[EntryPoint]:
        return list(entry_points(group=ENTRY_POINT_GROUP))

    def register(
        self,
        adapter_or_factory: ModelAdapter | Callable[[], ModelAdapter],
        *,
        name: str | None = None,
        overwrite: bool = False,
    ) -> AdapterInfo:
        with self._lock:
            self._ensure_entry_points_loaded()
            adapter, caps = _coerce_adapter(adapter_or_factory, expected_name=name)
            key = name or adapter.name
            if key in self._adapters and not overwrite:
                raise AdapterError(f"Adapter {key!r} is already registered")
            self._adapters[key] = (adapter, None)
            return AdapterInfo(
                name=adapter.name,
                version=adapter.version,
                capabilities=caps,
                entry_point=None,
            )

    def get(self, name: str) -> ModelAdapter:
        with self._lock:
            self._ensure_entry_points_loaded()
            entry = self._adapters.get(name)
            if entry is None:
                available = ", ".join(sorted(self._adapters)) or "(none)"
                raise AdapterNotFoundError(f"Unknown adapter {name!r}; available: {available}")
            return entry[0]

    def list_infos(self) -> list[AdapterInfo]:
        with self._lock:
            self._ensure_entry_points_loaded()
            return [_build_info(adapter, ep_val) for _, (adapter, ep_val) in sorted(self._adapters.items())]


_DEFAULT_REGISTRY = AdapterRegistry(load_entry_points=True)


def get_adapter(name: str) -> ModelAdapter:
    """Return the registered `ModelAdapter` for ``name`` or raise `AdapterNotFoundError`."""
    return _DEFAULT_REGISTRY.get(name)


def list_adapters() -> list[AdapterInfo]:
    """List registered adapters with their names, versions, and capabilities."""
    return _DEFAULT_REGISTRY.list_infos()
