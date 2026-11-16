"""Canonical JSON and content hashes shared by every versioned object (D-004)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel

HASH_PREFIX = "sha256:"


def canonical_json(value: Any) -> str:
    """UTF-8 JSON with sorted keys and no whitespace. NaN and infinities are rejected (ValueError)."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def content_hash(value: Any) -> str:
    """`sha256:<hex>` over the canonical JSON of ``value``."""
    return HASH_PREFIX + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def bytes_hash(data: bytes) -> str:
    """`sha256:<hex>` over raw bytes (artifacts, uploads, outputs)."""
    return HASH_PREFIX + hashlib.sha256(data).hexdigest()
