"""OpenTrace model adapters (fake, Ollama, OpenAI-compatible, Transformers)."""

from importlib.metadata import version

from opentrace_adapters.contract import (
    ContractViolation,
    assert_adapter_metadata,
    assert_capability_consistency,
    assert_error_normalized,
    assert_generation_normalized,
    assert_healthcheck_normalized,
    assert_invalid_configs_rejected,
    assert_valid_config,
    run_adapter_contract,
)
from opentrace_adapters.fake import FakeAdapter
from opentrace_adapters.ollama import DEFAULT_OLLAMA_BASE_URL, OllamaAdapter
from opentrace_adapters.openai_compatible import DEFAULT_OPENAI_COMPAT_BASE_URL, OpenAICompatibleAdapter
from opentrace_adapters.registry import (
    ENTRY_POINT_GROUP,
    AdapterError,
    AdapterInfo,
    AdapterNotFoundError,
    AdapterRegistry,
    get_adapter,
    list_adapters,
)

__version__ = version("opentrace-adapters")

__all__ = [
    "DEFAULT_OLLAMA_BASE_URL",
    "DEFAULT_OPENAI_COMPAT_BASE_URL",
    "ENTRY_POINT_GROUP",
    "AdapterError",
    "AdapterInfo",
    "AdapterNotFoundError",
    "AdapterRegistry",
    "ContractViolation",
    "FakeAdapter",
    "OllamaAdapter",
    "OpenAICompatibleAdapter",
    "__version__",
    "assert_adapter_metadata",
    "assert_capability_consistency",
    "assert_error_normalized",
    "assert_generation_normalized",
    "assert_healthcheck_normalized",
    "assert_invalid_configs_rejected",
    "assert_valid_config",
    "get_adapter",
    "list_adapters",
    "run_adapter_contract",
]
