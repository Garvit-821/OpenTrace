"""opentrace_llm must remain HTTP-client-only and never import opentrace_server (docs/architecture.md §2)."""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "opentrace_llm"


def test_sdk_never_imports_server() -> None:
    offenders: list[str] = []
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] == "opentrace_server":
                        offenders.append(f"{path.relative_to(SRC)}: {alias.name}")
            elif (
                isinstance(node, ast.ImportFrom)
                and node.level == 0
                and node.module
                and node.module.split(".")[0] == "opentrace_server"
            ):
                offenders.append(f"{path.relative_to(SRC)}: {node.module}")
    assert offenders == []
