from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from opentrace_server.app import create_app
from opentrace_server.settings import Settings


def test_liveness_needs_no_dependencies(make_settings: Callable[..., Settings]) -> None:
    app = create_app(
        make_settings(DATABASE_URL="postgresql+psycopg://x@127.0.0.1:1/x", REDIS_URL="redis://127.0.0.1:1/0")
    )
    with TestClient(app) as client:
        assert client.get("/api/v1/health/live").json() == {"status": "ok"}
        resp = client.get("/api/v1/health/ready")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "unavailable"
    assert body["checks"]["database"].startswith("unavailable")
    assert body["checks"]["redis"].startswith("unavailable")
    assert "127.0.0.1:1" not in resp.text  # never leak connection strings


@pytest.mark.integration
@pytest.mark.usefixtures("services")
def test_readiness_ok_when_database_and_redis_are_up(client: TestClient) -> None:
    resp = client.get("/api/v1/health/ready")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "checks": {"database": "ok", "redis": "ok"}}
