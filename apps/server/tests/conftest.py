"""Server test fixtures. Integration tests use tools/devservices.py services (or CI service containers)."""

from __future__ import annotations

import os
import socket
from collections.abc import Callable, Iterator
from urllib.parse import urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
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
