import importlib
from importlib.metadata import version

import pytest

PACKAGES = {
    "opentrace_core": "opentrace-core",
    "opentrace_adapters": "opentrace-adapters",
    "opentrace_evaluators": "opentrace-evaluators",
    "opentrace_llm": "opentrace-llm",
    "opentrace_server": "opentrace-server",
}


@pytest.mark.parametrize(("module", "dist"), PACKAGES.items())
def test_workspace_package_imports_and_reports_version(module: str, dist: str) -> None:
    mod = importlib.import_module(module)
    assert mod.__version__ == version(dist)
