import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from opentrace_server.errors import ApiError
from opentrace_server.logs import RedactingFilter, redact


class Payload(BaseModel):
    count: int


def add_probe_routes(app: FastAPI) -> None:
    @app.get("/api/v1/_probe/api-error")
    def api_error() -> None:
        raise ApiError(409, "conflict_probe", "Conflicting thing.", {"field": "name"})

    @app.post("/api/v1/_probe/validate")
    def validate(body: Payload) -> dict[str, int]:
        return {"count": body.count}

    @app.get("/api/v1/_probe/crash")
    def crash() -> None:
        raise RuntimeError("database password=hunter2 leaked?")


def test_error_envelopes_carry_code_and_request_id(app: FastAPI) -> None:
    add_probe_routes(app)
    with TestClient(app, raise_server_exceptions=False) as client:
        missing = client.get("/api/v1/does-not-exist")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "not_found"
        assert missing.json()["error"]["request_id"] == missing.headers["X-Request-ID"]

        conflict = client.get("/api/v1/_probe/api-error", headers={"X-Request-ID": "trace-123"})
        assert conflict.status_code == 409
        assert conflict.json() == {
            "error": {
                "code": "conflict_probe",
                "message": "Conflicting thing.",
                "details": {"field": "name"},
                "request_id": "trace-123",
            }
        }

        invalid = client.post("/api/v1/_probe/validate", json={"count": "secret-value-xyz"})
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "validation_error"
        assert "secret-value-xyz" not in invalid.text  # submitted values are never echoed

        crash = client.get("/api/v1/_probe/crash")
        assert crash.status_code == 500
        assert crash.json()["error"]["code"] == "internal_error"
        assert "hunter2" not in crash.text


def test_untrusted_request_ids_are_replaced(client: TestClient) -> None:
    resp = client.get("/api/v1/health/live", headers={"X-Request-ID": "bad id\n<script>"})
    assert resp.headers["X-Request-ID"].startswith("req_")


def test_redaction_covers_tokens_keys_passwords_and_url_credentials() -> None:
    line = (
        "Authorization: Bearer abcdefghijklmnop key=otk_ab12cd34_"
        + "x" * 30
        + " sk-"
        + "y" * 24
        + " password=hunter2 postgresql://user:pa55@db:5432/x token: abc123"
    )
    out = redact(line)
    for secret in ("abcdefghijklmnop", "x" * 30, "y" * 24, "hunter2", "pa55", "abc123"):
        assert secret not in out


def test_log_filter_redacts_formatted_arguments() -> None:
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "calling with %s", ("Bearer abcdefghijklmnopq",), None)
    RedactingFilter().filter(record)
    assert "abcdefghijklmnopq" not in record.getMessage()
