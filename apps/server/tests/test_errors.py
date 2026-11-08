import logging
import sys
import time
from typing import Annotated, Literal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from opentrace_server.errors import ApiError
from opentrace_server.logs import RedactingFilter, redact, request_id_var


class Payload(BaseModel):
    count: int


class Cat(BaseModel):
    kind: Literal["cat"]


class Dog(BaseModel):
    kind: Literal["dog"]


class Tagged(BaseModel):
    pet: Annotated[Cat | Dog, Field(discriminator="kind")]
    labels: dict[str, int] = {}
    code: str = Field(default="x", max_length=5)


def add_probe_routes(app: FastAPI) -> None:
    @app.post("/api/v1/_probe/tagged")
    def tagged(body: Tagged) -> dict[str, str]:
        return {"kind": body.pet.kind}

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

        crash = client.get("/api/v1/_probe/crash", headers={"X-Request-ID": "trace-500"})
        assert crash.status_code == 500
        assert crash.json()["error"]["code"] == "internal_error"
        assert crash.json()["error"]["request_id"] == "trace-500"
        assert crash.headers["X-Request-ID"] == "trace-500"
        assert "hunter2" not in crash.text


def test_unhandled_errors_are_logged_once_with_the_request_id(app: FastAPI, caplog: pytest.LogCaptureFixture) -> None:
    add_probe_routes(app)
    seen: list[str | None] = []

    class Capture(logging.Filter):
        def filter(self, record: logging.LogRecord) -> bool:
            seen.append(request_id_var.get())
            return True

    capture = Capture()
    logging.getLogger("opentrace_server.errors").addFilter(capture)
    try:
        with caplog.at_level(logging.ERROR), TestClient(app, raise_server_exceptions=False) as client:
            client.get("/api/v1/_probe/crash", headers={"X-Request-ID": "trace-log"})
    finally:
        logging.getLogger("opentrace_server.errors").removeFilter(capture)
    unhandled = [r for r in caplog.records if "unhandled error" in r.getMessage()]
    assert len(unhandled) == 1  # not logged a second time by the ASGI server
    assert seen == ["trace-log"]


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


@pytest.mark.parametrize(
    ("line", "secret"),
    [
        ("OPENTRACE_SECRET_KEY=s3cr3t-value", "s3cr3t-value"),
        ("OPENAI_API_KEY=sk-live-abc", "sk-live-abc"),
        ("access_token=tok-123456", "tok-123456"),
        ("client_secret: cs-987654", "cs-987654"),
        ('{"db_password": "pw-json-1"}', "pw-json-1"),
        ("redis://:only-password@cache:6379/0", "only-password"),
        ("AWS_CREDENTIALS=akia-xyz", "akia-xyz"),
    ],
)
def test_redaction_covers_prefixed_names_and_password_only_urls(line: str, secret: str) -> None:
    assert secret not in redact(line)


def test_redaction_keeps_ordinary_text_and_scans_long_tokens_quickly() -> None:
    assert redact("run 42 finished with status completed") == "run 42 finished with status completed"
    started = time.monotonic()
    redact("x" * 200_000 + " " + "a-b_" * 50_000)
    assert time.monotonic() - started < 2


def test_log_filter_redacts_formatted_arguments() -> None:
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "calling with %s", ("Bearer abcdefghijklmnopq",), None)
    RedactingFilter().filter(record)
    assert "abcdefghijklmnopq" not in record.getMessage()


class FakeDiag:
    constraint_name = "uq_users_lower_email"


class FakeDriverError(Exception):
    sqlstate = "23505"
    diag = FakeDiag()


def formatted(exc_info, include_messages: bool = False) -> str:
    record = logging.LogRecord("t", logging.ERROR, __file__, 1, "unhandled %s", ("RuntimeError",), exc_info)
    RedactingFilter(include_messages).filter(record)
    return logging.Formatter("%(message)s").format(record)


CONTENT = "-".join(["private", "prompt", "text"])  # built at runtime, like real content
PASSWORD = "".join(["hunter", "2"])


def raise_chain(content: str, password: str) -> None:
    # Tracebacks print source lines, so the values must arrive as arguments, not literals.
    try:
        raise FakeDriverError(f"Key (email)=({content}) already exists. password={password}")
    except FakeDriverError as driver:
        raise RuntimeError(f"could not save: {content}") from driver


def test_tracebacks_omit_exception_messages_but_keep_types_frames_and_sql_state() -> None:
    try:
        raise_chain(CONTENT, PASSWORD)
    except RuntimeError:
        text = formatted(sys.exc_info())
    assert CONTENT not in text
    assert PASSWORD not in text
    assert "builtins.RuntimeError" in text
    assert "FakeDriverError [sqlstate=23505 constraint=uq_users_lower_email]" in text
    assert "raise_chain" in text  # stack frames are still there
    assert "Raised while handling" in text


def test_exception_messages_can_be_enabled_and_are_still_redacted() -> None:
    try:
        raise_chain(CONTENT, PASSWORD)
    except RuntimeError:
        text = formatted(sys.exc_info(), include_messages=True)
    assert CONTENT in text  # development aid: content may appear
    assert PASSWORD not in text  # but secrets are still redacted


def test_validation_errors_never_echo_values_even_when_pydantic_quotes_them(app: FastAPI) -> None:
    add_probe_routes(app)
    with TestClient(app, raise_server_exceptions=False) as client:
        tag = client.post("/api/v1/_probe/tagged", json={"pet": {"kind": "SECRET_TAG_VALUE"}})
        assert tag.status_code == 422
        assert "SECRET_TAG_VALUE" not in tag.text
        assert tag.json()["error"]["details"]["errors"][0]["type"] == "union_tag_invalid"

        long_key = "K" * 300
        keyed = client.post(
            "/api/v1/_probe/tagged", json={"pet": {"kind": "cat"}, "labels": {long_key: "PRIVATE-VALUE"}}
        )
        problem = keyed.json()["error"]["details"]["errors"][0]
        assert "PRIVATE-VALUE" not in keyed.text
        assert problem["loc"][:2] == ["body", "labels"]
        assert max(len(part) for part in problem["loc"]) <= 64  # submitted keys are truncated

        schema = client.post("/api/v1/_probe/tagged", json={"pet": {"kind": "cat"}, "code": "TOO-LONG-CODE"})
        message = schema.json()["error"]["details"]["errors"][0]["msg"]
        assert "at most 5 characters" in message  # schema-derived messages stay helpful
        assert "TOO-LONG-CODE" not in schema.text


def test_validation_problem_replaces_messages_that_quote_untrusted_context() -> None:
    from opentrace_server.errors import validation_problem

    quoted = validation_problem(
        {"loc": ("body", "x"), "type": "custom", "msg": "bad value: hello-world", "input": "hello-world"}
    )
    assert quoted == {"loc": ["body", "x"], "msg": "Invalid value (custom).", "type": "custom"}
    kept = validation_problem(
        {
            "loc": ("body", "n"),
            "type": "greater_than",
            "msg": "Input should be greater than 10",
            "input": 1,
            "ctx": {"gt": 10},
        }
    )
    assert kept["msg"] == "Input should be greater than 10"
