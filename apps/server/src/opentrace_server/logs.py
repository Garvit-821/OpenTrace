"""Logging with secret redaction. Request bodies and content are never logged (D-011)."""

from __future__ import annotations

import logging
import re
import traceback
from contextvars import ContextVar

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

_SENSITIVE_NAME = r"(?:password|passwd|secret|token|api[_-]?key|credential)"
_PATTERNS = [
    (re.compile(r"(?i)(authorization\s*[:=]\s*)(bearer\s+)?[^\s,;'\"]+"), r"\1\2[REDACTED]"),
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1[REDACTED]"),
    (re.compile(r"\botk_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{16,}"), "otk_[REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), "sk-[REDACTED]"),
    # NAME=value where NAME contains a secret word (OPENAI_API_KEY, client_secret, access_token ...).
    # The lookbehind pins the match to the start of a name, which keeps the scan linear on long tokens.
    (
        re.compile(rf"(?i)(?<![\w-])([\w-]*{_SENSITIVE_NAME}[\w-]*)(\"?\s*[:=]\s*\"?)[^\s,;'\"&]+"),
        r"\1\2[REDACTED]",
    ),
    (re.compile(r"(://[^:/@\s]*:)[^@/\s]+@"), r"\1[REDACTED]@"),  # credentials inside URLs, user part optional
]


def redact(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _safe_detail(exc: BaseException) -> str:
    """Identifiers that help debugging and cannot hold content: API error code, SQLSTATE, constraint."""
    parts = []
    code = getattr(exc, "code", None)
    if isinstance(code, str) and re.fullmatch(r"[a-z0-9_]{1,64}", code):
        parts.append(f"code={code}")
    orig = getattr(exc, "orig", exc)  # SQLAlchemy wraps the driver error in .orig
    sqlstate = getattr(orig, "sqlstate", None)
    if isinstance(sqlstate, str):
        parts.append(f"sqlstate={sqlstate}")
    constraint = getattr(getattr(orig, "diag", None), "constraint_name", None)
    if isinstance(constraint, str):
        parts.append(f"constraint={constraint}")
    return f" [{' '.join(parts)}]" if parts else ""


def safe_traceback(exc: BaseException) -> str:
    """Stack frames and exception types for the whole chain, without exception messages.

    Messages are left out because database, validation and provider errors routinely quote
    the values they choked on, which can be prompts, outputs or dataset rows.
    """
    blocks: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        frames = "".join(traceback.format_tb(current.__traceback__))
        name = f"{type(current).__module__}.{type(current).__qualname__}"
        blocks.append(f"Traceback (most recent call last):\n{frames}{name}{_safe_detail(current)}")
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    return "\n\nRaised while handling:\n".join(blocks)


class RedactingFilter(logging.Filter):
    def __init__(self, include_exception_messages: bool = False) -> None:
        super().__init__()
        self.include_exception_messages = include_exception_messages

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        if record.exc_info and record.exc_info[1] is not None:
            # Formatter.format() uses exc_text when it is already set, so the raw traceback is never rendered.
            if self.include_exception_messages:
                record.exc_text = redact("".join(traceback.format_exception(*record.exc_info)).rstrip())
            else:
                record.exc_text = safe_traceback(record.exc_info[1])
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        record.request_id = request_id_var.get() or "-"
        return True


def configure(level: str, include_exception_messages: bool = False) -> None:
    handler = logging.StreamHandler()
    handler.addFilter(RedactingFilter(include_exception_messages))
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
