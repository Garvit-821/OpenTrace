"""opentrace_core must stay a pure domain package: stdlib and pydantic only (docs/decisions.md D-002)."""

import ast
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "opentrace_core"
ALLOWED = set(sys.stdlib_module_names) | {"pydantic", "opentrace_core", "__future__"}


def imported_top_level_names(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_core_imports_only_stdlib_and_pydantic() -> None:
    # Every import anywhere in the file counts, including ones inside functions.
    offenders = {
        f"{path.relative_to(SRC)}: {name}"
        for path in SRC.rglob("*.py")
        for name in imported_top_level_names(path) - ALLOWED
    }
    assert offenders == set()


def test_the_scan_catches_function_level_imports(tmp_path: Path) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text("def f():\n    import httpx\n    from jsonschema import validate\n")
    assert imported_top_level_names(probe) - ALLOWED == {"httpx", "jsonschema"}
