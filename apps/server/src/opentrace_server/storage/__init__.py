"""Artifact storage factory and exports."""

from __future__ import annotations

from opentrace_server.settings import Settings
from opentrace_server.storage.local import LocalArtifactStore
from opentrace_server.storage.protocol import (
    ArtifactNotFoundError,
    ArtifactStore,
    PayloadTooLargeError,
    StoredObject,
    UnsafeStorageKeyError,
    safe_storage_key,
    validate_storage_key,
)


def make_store(settings: Settings) -> ArtifactStore:
    if settings.storage_backend != "local":
        raise ValueError(f"Unsupported storage backend: {settings.storage_backend}")
    return LocalArtifactStore(settings.storage_path)


__all__ = [
    "ArtifactNotFoundError",
    "ArtifactStore",
    "LocalArtifactStore",
    "PayloadTooLargeError",
    "StoredObject",
    "UnsafeStorageKeyError",
    "make_store",
    "safe_storage_key",
    "validate_storage_key",
]
