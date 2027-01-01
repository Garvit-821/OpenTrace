"""Backward-compatible re-export shim for `opentrace_adapters.openai_compatible`."""

from opentrace_adapters.openai_compatible import (
    DEFAULT_OPENAI_COMPAT_BASE_URL,
    OpenAICompatibleAdapter,
)

__all__ = [
    "DEFAULT_OPENAI_COMPAT_BASE_URL",
    "OpenAICompatibleAdapter",
]
