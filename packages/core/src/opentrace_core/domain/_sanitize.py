"""Shared text cleanliness, credential redaction, and 1 KiB byte-cap helpers (D-011, D-019)."""

from __future__ import annotations

import re

MAX_ERROR_MESSAGE_BYTES = 1024
MAX_ERROR_LOC_PARTS = 12
MAX_ERROR_LOC_CHARS = 64

_SENSITIVE_NAME = r"(?:password|passwd|secret|token|api[_-]?key|credential)"
_SECRET_PATTERNS = (
    (re.compile(r"(?i)(authorization\s*[:=]\s*)(bearer\s+)?[^\s,;'\"]+"), r"\1\2[REDACTED]"),
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1[REDACTED]"),
    (re.compile(r"\botk_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{16,}"), "otk_[REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), "sk-[REDACTED]"),
    (
        re.compile(rf"(?i)(?<![\w-])([\w-]*{_SENSITIVE_NAME}[\w-]*)(\"?\s*[:=]\s*\"?)[^\s,;'\"&]+"),
        r"\1\2[REDACTED]",
    ),
    (re.compile(r"(://[^:/@\s]*:)[^@/\s]+@"), r"\1[REDACTED]@"),
)


def check_clean_text(value: str, *, field_name: str, allow_empty: bool = False) -> str:
    """Reject NUL bytes, lone surrogates, and (optionally) whitespace-only strings without echoing `value`."""
    if "\x00" in value:
        raise ValueError(f"{field_name} must not contain NUL bytes")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"{field_name} must be valid Unicode") from None
    if not allow_empty and not value.strip():
        raise ValueError(f"{field_name} must not be empty or blank")
    return value


def redact_secrets(text: str) -> str:
    """Redact common bearer tokens, API keys, credential pairs, and URL passwords."""
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact_url_userinfo(url: str) -> str:
    """Redact `user:password@` credentials embedded in an endpoint URL authority without touching query/fragment."""
    return re.sub(r"(://)([^@/?#\s]+)@", r"\1[REDACTED]@", url)


def sanitize_error_message(value: str | None, *, max_bytes: int = MAX_ERROR_MESSAGE_BYTES) -> str | None:
    """Strip NULs/surrogates, redact secrets, and bound to `max_bytes` UTF-8 bytes (1 KiB default)."""
    if value is None:
        return None
    cleaned = value.replace("\x00", "")
    # Encode/decode replaces lone surrogates before redaction and byte bounding.
    cleaned = cleaned.encode("utf-8", "replace").decode("utf-8")
    redacted = redact_secrets(cleaned)
    raw = redacted.encode("utf-8")
    if len(raw) <= max_bytes:
        return redacted
    if max_bytes <= 3:
        return raw[:max_bytes].decode("utf-8", "ignore")
    budget = max_bytes - 3
    return raw[:budget].decode("utf-8", "ignore") + "..."
