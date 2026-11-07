"""Server test fixtures. Integration tests use tools/devservices.py services (or CI service containers)."""

from __future__ import annotations

import os
import socket
from collections.abc import Callable, Iterator
from urllib.parse import urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text

from opentrace_server.app import create_app
from opentrace_server.settings import Settings

TEST_DB = os.environ.get("OPENTRACE_TEST_DATABASE_URL", "postgresql+psycopg://opentrace@127.0.0.1:54329/opentrace_test")
TEST_REDIS = os.environ.get("OPENTRACE_TEST_REDIS_URL", "redis://127.0.0.1:63799/15")


def _reachable(url: str) -> bool:
    parsed = urlparse(url)
    try:
        with socket.create_connection((parsed.hostname or "127.0.0.1", parsed.port or 0), timeout=1):
            return True
    except OSError:
        return False


@pytest.fixture(scope="session")
def services() -> None:
    """Skip locally when services are down (shown as skipped, never passed); fail in CI."""
    missing = [name for name, url in (("PostgreSQL", TEST_DB), ("Redis", TEST_REDIS)) if not _reachable(url)]
    if missing:
        message = f"{', '.join(missing)} not reachable; run `python3 tools/devservices.py start`"
        if os.environ.get("OPENTRACE_REQUIRE_SERVICES"):
            pytest.fail(message)
        pytest.skip(message)


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "OPENTRACE_ENV": "test",
        "OPENTRACE_SECRET_KEY": "test-secret-key-not-for-production",
        "DATABASE_URL": TEST_DB,
        "REDIS_URL": TEST_REDIS,
        "OPENTRACE_DEPENDENCY_TIMEOUT_SECONDS": 1,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


@pytest.fixture(name="make_settings")
def make_settings_fixture() -> Callable[..., Settings]:
    return make_settings


@pytest.fixture
def app() -> FastAPI:
    return create_app(make_settings())


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture(scope="session")
def migrated(services: None) -> str:
    """Migrate the test database to head once per session; returns its URL."""
    from opentrace_server.db import migrate

    migrate.upgrade(TEST_DB)
    return TEST_DB


@pytest.fixture
def db(migrated: str) -> Iterator[Engine]:
    """A migrated database that is emptied after each test (real commits, so concurrency tests work)."""
    from opentrace_server.db.base import Base

    engine = create_engine(migrated)
    try:
        yield engine
    finally:
        tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
        with engine.begin() as conn:
            conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        engine.dispose()


BOOTSTRAP_TOKEN = "test-bootstrap-token"
OWNER = {"email": "owner@example.com", "password": "correct horse battery"}


@pytest.fixture
def api(db: Engine) -> Iterator[TestClient]:
    """The real application on an empty migrated database, with clean rate-limit counters."""
    import redis

    redis.Redis.from_url(TEST_REDIS).flushdb()
    application = create_app(make_settings(OPENTRACE_BOOTSTRAP_TOKEN=BOOTSTRAP_TOKEN))
    with TestClient(application, raise_server_exceptions=False) as c:
        yield c
    application.state.engine.dispose()


@pytest.fixture
def owner(api: TestClient) -> TestClient:
    """A client logged in as the freshly bootstrapped owner; sends the CSRF header automatically."""
    resp = api.post("/api/v1/setup", json={"bootstrap_token": BOOTSTRAP_TOKEN, **OWNER})
    assert resp.status_code == 201, resp.text
    api.headers["X-CSRF-Token"] = api.cookies["ot_csrf"]
    return api


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


@pytest.fixture(name="bearer")
def bearer_fixture() -> Callable[[str], dict[str, str]]:
    return bearer


@pytest.fixture
def new_client(api: TestClient) -> Callable[[], TestClient]:
    """Factory for extra browsers (no cookies) against the same application."""
    return lambda: TestClient(api.app, raise_server_exceptions=False)


@pytest.fixture
def login_as(new_client: Callable[[], TestClient]) -> Callable[[str, str], TestClient]:
    def _login(email: str, password: str) -> TestClient:
        client = new_client()
        resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert resp.status_code == 200, resp.text
        client.headers["X-CSRF-Token"] = client.cookies["ot_csrf"]
        return client

    return _login
