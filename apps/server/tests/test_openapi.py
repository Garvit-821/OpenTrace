"""The committed OpenAPI document is the executable API contract (PRD §8.2)."""

import json
from pathlib import Path

from fastapi import FastAPI

SNAPSHOT = Path(__file__).resolve().parents[1] / "openapi.json"


def test_openapi_snapshot_matches_the_application(app: FastAPI) -> None:
    generated = json.loads(json.dumps(app.openapi(), sort_keys=True))
    assert SNAPSHOT.exists(), "run `make openapi` to create apps/server/openapi.json"
    assert json.loads(SNAPSHOT.read_text()) == generated, "API contract changed: run `make openapi` and review the diff"


def test_documented_validation_errors_use_the_error_envelope(app: FastAPI) -> None:
    schema = app.openapi()
    assert "HTTPValidationError" not in json.dumps(schema)
    login = schema["paths"]["/api/v1/auth/login"]["post"]["responses"]["422"]
    assert login["content"]["application/json"]["schema"]["$ref"].endswith("/ErrorEnvelope")
