"""The committed OpenAPI document is the executable API contract (PRD §8.2)."""

import json
from pathlib import Path

from fastapi import FastAPI

SNAPSHOT = Path(__file__).resolve().parents[1] / "openapi.json"


def test_openapi_snapshot_matches_the_application(app: FastAPI) -> None:
    generated = json.loads(json.dumps(app.openapi(), sort_keys=True))
    assert SNAPSHOT.exists(), "run `make openapi` to create apps/server/openapi.json"
    assert json.loads(SNAPSHOT.read_text()) == generated, "API contract changed: run `make openapi` and review the diff"
