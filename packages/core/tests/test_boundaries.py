"""opentrace_core must stay a pure domain package (docs/decisions.md D-002)."""

import json
import subprocess
import sys

FORBIDDEN = {"fastapi", "starlette", "sqlalchemy", "alembic", "celery", "kombu", "redis", "psycopg", "httpx", "uvicorn"}

PROBE = """
import importlib, json, pkgutil, sys
import opentrace_core
for info in pkgutil.walk_packages(opentrace_core.__path__, "opentrace_core."):
    importlib.import_module(info.name)
print(json.dumps(sorted({name.split(".")[0] for name in sys.modules})))
"""


def test_core_imports_only_stdlib_and_pydantic() -> None:
    # A fresh interpreter: other packages in this test session may already have imported httpx etc.
    out = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True, check=True).stdout
    loaded = set(json.loads(out))
    assert loaded & FORBIDDEN == set()
