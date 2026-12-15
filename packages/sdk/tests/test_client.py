from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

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


def test_client_reads_env_and_never_logs_or_leaks_api_key(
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

    # Transport error must NOT retain __cause__ with Authorization headers.
    def fail_transport(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with (
        OpenTrace(api_key=secret, max_retries=0, transport=httpx.MockTransport(fail_transport)) as err_client,
        pytest.raises(OpenTraceTransportError) as t_exc,
    ):
        err_client.projects.list()
    assert t_exc.value.__cause__ is None
    assert secret not in str(t_exc.value)


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "ftp://example.com",
        "http://localhost:99999",
        "http://:8000",
        "http://[bad",
        "http://host with space:8000",
        "http://localhost:8000\nOPENTRACE_ENV=prod",
        "http://user:pass@localhost:8000",
        "http://localhost:8000/subpath",
        "http://localhost:8000?a=1",
    ],
)
def test_config_validation_rejects_bad_urls_keys_and_numeric_bounds(
    bad_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(OpenTraceConfigError):
        OpenTrace(base_url=bad_url)

    for bad_key in ("", "   ", "otk_12345678_abc\nxyz", "otk_12345678_abc def"):
        with pytest.raises(OpenTraceConfigError):
            OpenTrace(base_url="http://localhost:8000", api_key=bad_key)

    monkeypatch.setenv("OPENTRACE_API_KEY", "   ")
    with pytest.raises(OpenTraceConfigError):
        OpenTrace(base_url="http://localhost:8000")
    monkeypatch.delenv("OPENTRACE_API_KEY", raising=False)

    for kwargs in (
        {"timeout": 0},
        {"timeout": float("nan")},
        {"timeout": float("inf")},
        {"backoff_base": -1.0},
        {"backoff_base": float("nan")},
        {"backoff_cap": 0.0},
        {"backoff_cap": float("nan")},
        {"max_retries": -1},
    ):
        with pytest.raises(OpenTraceConfigError):
            OpenTrace(base_url="http://localhost:8000", **kwargs)  # type: ignore[arg-type]


def test_retries_only_idempotent_methods_and_honours_retry_after_without_overflow() -> None:
    calls = 0
    sleeps: list[float] = []
    http_date = format_datetime(datetime.now(UTC) + timedelta(seconds=2), usegmt=True)

    def flaky_get(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ReadTimeout("timed out", request=request)
        if calls == 2:
            return httpx.Response(429, headers={"Retry-After": http_date})
        if calls == 3:
            return httpx.Response(504, headers={"Retry-After": "0.8"})
        return httpx.Response(200, json={"items": [_project_json()], "next_cursor": None})

    client = OpenTrace(
        base_url="http://localhost:8000",
        max_retries=5,
        backoff_base=0.5,
        backoff_cap=1.2,
        transport=httpx.MockTransport(flaky_get),
        sleep=sleeps.append,
        jitter=lambda ceiling: ceiling * 0.5,
    )
    page = client.projects.list()
    assert len(page.items) == 1
    assert calls == 4
    assert sleeps[0] == pytest.approx(0.25)
    assert 0.5 <= sleeps[1] <= 1.2
    assert sleeps[2] == pytest.approx(0.8)

    # Very high max_retries does not hit OverflowError in 2**attempt.
    over_calls = 0

    def fail_503(_request: httpx.Request) -> httpx.Response:
        nonlocal over_calls
        over_calls += 1
        return httpx.Response(503, json={"error": {"code": "unavailable", "message": "busy"}})

    big_retry = OpenTrace(
        base_url="http://localhost:8000",
        max_retries=1500,
        backoff_base=0.1,
        backoff_cap=0.5,
        transport=httpx.MockTransport(fail_503),
        sleep=lambda _s: None,
    )
    # Limit actual iterations by calling _retry_delay at large attempt directly + checking 503 non-retry on PATCH/POST.
    assert big_retry._retry_delay(1400) <= 0.5

    # PUT/DELETE/HEAD/OPTIONS ARE idempotent; POST (without Idempotency-Key or blank key) and PATCH are NOT retried.
    for method in ("PUT", "DELETE", "HEAD", "OPTIONS"):
        m_calls = 0

        def ok_on_second(req: httpx.Request) -> httpx.Response:
            nonlocal m_calls
            m_calls += 1
            if m_calls == 1:
                return httpx.Response(502)
            return httpx.Response(204)

        c = OpenTrace(
            base_url="http://localhost:8000",
            max_retries=1,
            transport=httpx.MockTransport(ok_on_second),
            sleep=lambda _s: None,
        )
        assert c._request(method, "/api/v1/projects/x") is None
        assert m_calls == 2

    for non_idem_call in (
        lambda c: c.projects.create(name="Demo"),
        lambda c: c.projects.update(uuid.uuid4(), description="x"),
        lambda c: c._request("POST", "/api/v1/projects", json={"name": "X"}, headers={"Idempotency-Key": "   "}),
    ):
        attempts = 0

        def count_503(_req: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            return httpx.Response(503, json={"error": {"code": "unavailable", "message": "busy"}})

        nc = OpenTrace(
            base_url="http://localhost:8000",
            max_retries=3,
            transport=httpx.MockTransport(count_503),
            sleep=lambda _s: None,
        )
        with pytest.raises(OpenTraceApiError):
            non_idem_call(nc)
        assert attempts == 1

    # Non-retryable 400/500 on GET stops immediately on attempt 1.
    for status in (400, 500):
        g_calls = 0

        def non_retry_get(_req: httpx.Request, s: int = status) -> httpx.Response:
            nonlocal g_calls
            g_calls += 1
            return httpx.Response(s, text="err")

        gc = OpenTrace(
            base_url="http://localhost:8000",
            max_retries=3,
            transport=httpx.MockTransport(non_retry_get),
            sleep=lambda _s: None,
        )
        with pytest.raises(OpenTraceApiError):
            gc.projects.list()
        assert g_calls == 1

    # POST *with* Idempotency-Key IS retried safely.
    idem_calls = 0

    def idem_post(_request: httpx.Request) -> httpx.Response:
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


def test_request_errors_invalid_json_empty_request_id_and_invalid_uuid() -> None:
    def decoding_err(request: httpx.Request) -> httpx.Response:
        raise httpx.DecodingError("bad gzip", request=request)

    c1 = OpenTrace(base_url="http://localhost:8000", max_retries=0, transport=httpx.MockTransport(decoding_err))
    with pytest.raises(OpenTraceTransportError):
        c1.projects.list()

    def bad_200_json(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>proxy</html>")

    c2 = OpenTrace(base_url="http://localhost:8000", max_retries=0, transport=httpx.MockTransport(bad_200_json))
    with pytest.raises(OpenTraceTransportError):
        c2.projects.list()

    def html_500_empty_rid(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="<html>500</html>", headers={"X-Request-ID": ""})

    c3 = OpenTrace(base_url="http://localhost:8000", max_retries=0, transport=httpx.MockTransport(html_500_empty_rid))
    with pytest.raises(OpenTraceApiError) as exc:
        c3.projects.get(uuid.uuid4())
    assert exc.value.status_code == 500
    assert exc.value.code == "http_error"
    assert exc.value.request_id is None

    with pytest.raises(OpenTraceConfigError):
        c3.projects.get("not-a-uuid")


def test_projects_crud_and_clear_description_over_mock_transport() -> None:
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
    cleared = client.projects.update(pid, description=None)
    assert created.id == pid
    assert fetched.id == pid
    assert updated.description == "New desc"
    assert cleared.description is None
    assert seen[0][2] == {
        "name": "Demo",
        "content_capture_violation": "drop",
        "min_slice_sample_count": 30,
        "slug": "demo",
    }
    assert seen[2][2] == {"description": "New desc"}
    assert seen[3][2] == {"description": None}
    with pytest.raises(OpenTraceConfigError):
        client.projects.update(pid)
