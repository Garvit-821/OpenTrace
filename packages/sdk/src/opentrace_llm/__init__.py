"""OpenTrace Python SDK and `opentrace` CLI for self-hosted LLM evaluation and observability."""

from importlib.metadata import version

from opentrace_llm.client import OpenTrace
from opentrace_llm.errors import (
    OpenTraceApiError,
    OpenTraceConfigError,
    OpenTraceError,
    OpenTraceTransportError,
)
from opentrace_llm.models import Project

__version__ = version("opentrace-llm")

__all__ = [
    "OpenTrace",
    "OpenTraceApiError",
    "OpenTraceConfigError",
    "OpenTraceError",
    "OpenTraceTransportError",
    "Project",
    "__version__",
]
