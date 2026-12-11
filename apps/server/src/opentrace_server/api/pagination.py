"""Opaque base64url cursor pagination helpers (docs/architecture.md §3)."""

from __future__ import annotations

import base64
import binascii
import json
import re
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import Query

from opentrace_server.errors import ApiError

DEFAULT_LIMIT = 50
MAX_LIMIT = 500
Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def encode_ts_cursor(created_at: datetime, item_id: uuid.UUID) -> str:
    payload = json.dumps({"ts": created_at.isoformat(), "id": str(item_id)}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")


def decode_ts_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        if not _B64URL_RE.fullmatch(cursor):
            raise ValueError("alphabet")
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or set(data) != {"ts", "id"}:
            raise ValueError("shape")
        if not isinstance(data["ts"], str) or not isinstance(data["id"], str):
            raise ValueError("types")
        ts = datetime.fromisoformat(data["ts"])
        if ts.tzinfo is None:
            raise ValueError("naive")
        return ts, uuid.UUID(data["id"])
    except (ValueError, TypeError, UnicodeDecodeError, binascii.Error):
        raise ApiError(422, "invalid_cursor", "Invalid pagination cursor.") from None
