"""Canonical JSON and content hashes shared by every versioned object (D-004)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel

HASH_PREFIX = "sha256:"


def _require_string_keys(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                # json.dumps would coerce 2 -> "2" but sort it as a number: two hashes for one JSON document.
                raise ValueError(f"object keys must be strings, got {type(key).__name__}")
            _require_string_keys(item)
    elif isinstance(value, list | tuple):
        for item in value:
            _require_string_keys(item)


def canonical_json(value: Any) -> str:
    """UTF-8 JSON with sorted keys and no whitespace.

    Raises ValueError for NaN, infinities, non-string object keys and text that is not valid Unicode.
    """
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    _require_string_keys(value)
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        # Raised here, not later in content_hash or by PostgreSQL. `from None` keeps the text out of tracebacks.
        raise ValueError("value contains text that is not valid Unicode (lone surrogate)") from None
    return text


def content_hash(value: Any) -> str:
    """`sha256:<hex>` over the canonical JSON of ``value``."""
    return HASH_PREFIX + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def bytes_hash(data: bytes) -> str:
    """`sha256:<hex>` over raw bytes (artifacts, uploads, outputs)."""
    return HASH_PREFIX + hashlib.sha256(data).hexdigest()
