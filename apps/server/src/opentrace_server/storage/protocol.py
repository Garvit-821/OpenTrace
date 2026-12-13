"""Artifact storage protocol, safe key generation, and exception types (SEC-07)."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import BinaryIO, Protocol

MAX_KEY_LENGTH = 256
MAX_KEY_SEGMENTS = 8
_SEGMENT_RE = re.compile(r"^[a-z0-9_-]+$")


class UnsafeStorageKeyError(ValueError):
    """Raised when a storage key contains traversal, invalid characters, or escapes root."""


class ArtifactNotFoundError(FileNotFoundError):
    """Raised when an artifact object does not exist in storage."""


class PayloadTooLargeError(ValueError):
    """Raised when a streamed upload exceeds the configured byte limit."""


@dataclass(frozen=True)
class StoredObject:
    storage_key: str
    byte_size: int
    sha256: str


def validate_storage_key(key: str) -> str:
    """Validate that `key` is a normalized relative path of lowercase alphanumeric/dash/underscore segments."""
    if not key or len(key) > MAX_KEY_LENGTH or "\\" in key or "\x00" in key:
        raise UnsafeStorageKeyError("Invalid storage key.")
    if key.startswith("/") or key.endswith("/"):
        raise UnsafeStorageKeyError("Storage key must be relative without trailing slash.")
    segments = key.split("/")
    if len(segments) > MAX_KEY_SEGMENTS:
        raise UnsafeStorageKeyError("Storage key has too many segments.")
    for seg in segments:
        if seg in (".", "..") or not _SEGMENT_RE.fullmatch(seg):
            raise UnsafeStorageKeyError("Storage key segment contains disallowed characters.")
    return key


def safe_storage_key(
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    artifact_id: uuid.UUID,
    kind: str,
) -> str:
    """Generate a server-owned storage key with no user-controlled path parts."""
    project_part = str(project_id) if project_id is not None else "workspace"
    key = f"{workspace_id}/{project_part}/{kind}/{artifact_id}"
    return validate_storage_key(key)


class ArtifactStore(Protocol):
    backend: str

    def put(self, key: str, data: bytes) -> StoredObject: ...

    def put_stream(self, key: str, chunks: Iterable[bytes], *, max_bytes: int | None = None) -> StoredObject: ...

    def open(self, key: str) -> BinaryIO: ...

    def get(self, key: str) -> bytes: ...

    def delete(self, key: str) -> bool: ...

    def exists(self, key: str) -> bool: ...
