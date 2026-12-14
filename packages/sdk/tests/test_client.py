from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime

import httpx
import pytest

from opentrace_llm import (
    OpenTrace,
    OpenTraceApiError,
    OpenTraceConfigError,
    OpenTraceTransportError,
)


def _project_json(**overrides: object) -> dict[str, object]:
    now = datetime.now(UTC).isoformat()
    base: dict[str, object] = {
        "id": str(uuid.uuid4()),
        "workspace_id": str(uuid.uuid4()),
        "name": "Demo",
        "slug": "demo",
        "description": None,
        "content_capture_enabled": False,
        "content_capture_violation": "drop",
        "remote_judges_allowed": False,
        "min_slice_sample_count": 30,
        "observation_retention_days": None,
        "content_retention_days": None,
        "evaluation_output_retention_days": None,
        "created_at": now,
        "updated_at": now,
    }
    base.update(overrides)
    return base


def test_client_reads_env_and_never_logs_or_reprs_api_key(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "otk_abcd1234_" + "z" * 40
    monkeypatch.setenv("OPENTRACE_BASE_URL", "http://127.0.0.1:9123/")
    monkeypatch.setenv("OPENTRACE_API_KEY", secret)
    seen_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("Authorization"))
        return httpx.Response(
            401,
            headers={"X-Request-ID": "req_hdr"},
            json={
                "error": {
                    "code": "invalid_api_key",
                    "message": "The API key is invalid.",
                    "details": {},
                    "request_id": "req_env_123",
                }
            },
        )

    caplog.set_level(logging.DEBUG)
    with OpenTrace(transport=httpx.MockTransport(handler), max_retries=1) as client:
        assert client.base_url == "http://127.0.0.1:9123"
        assert secret not in repr(client)
        assert "api_key_set=True" in repr(client)
        with pytest.raises(OpenTraceApiError) as exc:
            client.projects.list()
    assert seen_auth == [f"Bearer {secret}"]
    assert exc.value.status_code == 401
    assert exc.value.code == "invalid_api_key"
    assert exc.value.request_id == "req_env_123"
    assert secret not in str(exc.value)
    assert secret not in caplog.text


def test_config_validation_rejects_bad_url_timeout_and_retries() -> None:
    with pytest.raises(OpenTraceConfigError):
        OpenTrace(base_url="ftp://example.com")
    with pytest.raises(OpenTraceConfigError):
        OpenTrace(timeout=0)
    with pytest.raises(OpenTraceConfigError):
        OpenTrace(max_retries=-1)


def test_retries_only_idempotent_requests_with_bounded_jitter() -> None:
    calls = 0
    sleeps: list[float] = []

    def flaky_get(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ReadTimeout("timed out", request=request)
        if calls == 2:
            return httpx.Response(503, json={"error": {"code": "unavailable", "message": "busy"}})
        return httpx.Response(200, json={"items": [_project_json()], "next_cursor": None})

    client = OpenTrace(
        base_url="http://localhost:8000",
        max_retries=3,
        backoff_base=0.5,
        backoff_cap=1.2,
        transport=httpx.MockTransport(flaky_get),
        sleep=sleeps.append,
        jitter=lambda ceiling: ceiling * 0.5,
    )
    page = client.projects.list()
    assert len(page.items) == 1
    assert calls == 3
    assert len(sleeps) == 2
    assert 0.0 <= sleeps[0] <= 0.5
    assert 0.0 <= sleeps[1] <= 1.0

    # Non-idempotent POST without Idempotency-Key must NOT be retried.
    post_calls = 0

    def failing_post(request: httpx.Request) -> httpx.Response:
        nonlocal post_calls
        post_calls += 1
        return httpx.Response(503, json={"error": {"code": "unavailable", "message": "busy"}})

    no_retry_client = OpenTrace(
        base_url="http://localhost:8000",
        max_retries=3,
        transport=httpx.MockTransport(failing_post),
        sleep=lambda _s: None,
    )
    with pytest.raises(OpenTraceApiError) as exc:
        no_retry_client.projects.create(name="Demo")
    assert exc.value.code == "unavailable"
    assert post_calls == 1

    # POST *with* Idempotency-Key IS retried safely.
    idem_calls = 0

    def idem_post(request: httpx.Request) -> httpx.Response:
        nonlocal idem_calls
        idem_calls += 1
        if idem_calls == 1:
            return httpx.Response(502, text="bad gateway", headers={"X-Request-ID": "req_gw"})
        return httpx.Response(201, json=_project_json(name="Created"))

    idem_client = OpenTrace(
        base_url="http://localhost:8000",
        max_retries=2,
        transport=httpx.MockTransport(idem_post),
        sleep=lambda _s: None,
    )
    created = idem_client._request(
        "POST", "/api/v1/projects", json={"name": "Created"}, headers={"Idempotency-Key": "k1"}
    )
    assert created["name"] == "Created"
    assert idem_calls == 2


def test_transport_exhaustion_and_non_json_error_raise_typed_exceptions() -> None:
    def always_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    client = OpenTrace(
        base_url="http://localhost:8000",
        max_retries=1,
        transport=httpx.MockTransport(always_timeout),
        sleep=lambda _s: None,
    )
    with pytest.raises(OpenTraceTransportError):
        client.projects.get(uuid.uuid4())

    def html_error(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="<html>500</html>", headers={"X-Request-ID": "req_proxy"})

    html_client = OpenTrace(
        base_url="http://localhost:8000",
        max_retries=0,
        transport=httpx.MockTransport(html_error),
    )
    with pytest.raises(OpenTraceApiError) as exc:
        html_client.projects.get(uuid.uuid4())
    assert exc.value.status_code == 500
    assert exc.value.code == "http_error"
    assert exc.value.request_id == "req_proxy"


def test_projects_crud_shapes_over_mock_transport() -> None:
    pid = uuid.uuid4()
    seen: list[tuple[str, str, dict[str, object] | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        seen.append((request.method, str(request.url.raw_path.decode()), body))
        if request.method == "POST":
            return httpx.Response(201, json=_project_json(id=str(pid), name=body["name"]))
        if request.method == "GET" and str(pid) in str(request.url):
            return httpx.Response(200, json=_project_json(id=str(pid), name="Demo"))
        if request.method == "PATCH":
            return httpx.Response(200, json=_project_json(id=str(pid), description=body["description"]))
        return httpx.Response(200, json={"items": [], "next_cursor": None})

    client = OpenTrace(base_url="http://localhost:8000", transport=httpx.MockTransport(handler))
    created = client.projects.create(name="Demo", slug="demo")
    fetched = client.projects.get(pid)
    updated = client.projects.update(pid, description="New desc")
    assert created.id == pid
    assert fetched.id == pid
    assert updated.description == "New desc"
    assert seen[0][2] == {
        "name": "Demo",
        "content_capture_violation": "drop",
        "min_slice_sample_count": 30,
        "slug": "demo",
    }
    assert seen[2][2] == {"description": "New desc"}
