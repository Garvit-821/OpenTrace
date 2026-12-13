"""Server test fixtures. Integration tests use tools/devservices.py services (or CI service containers)."""

from __future__ import annotations

import os
import socket
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from urllib.parse import urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, make_url, text

from opentrace_server.app import create_app
from opentrace_server.security.ratelimit import Limiter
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


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@pytest.fixture(scope="session")
def migrated(services: None) -> Iterator[str]:
    """A private database for this pytest session, migrated to head. Yields its URL.

    Each session gets its own database (`<base>_<pid>_<random>`), so concurrent sessions, for example
    a developer and a reviewer, never see each other's rows or migrations. It is dropped at the end.
    """
    from opentrace_server.db import migrate

    base = make_url(TEST_DB)
    name = f"{base.database}_{os.getpid()}_{uuid.uuid4().hex[:6]}"
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            leftovers = conn.execute(
                text("SELECT datname FROM pg_database WHERE datname LIKE :pattern"),
                {"pattern": f"{base.database}\\_%"},
            ).scalars()
            for stale in leftovers:  # from sessions on this host that were killed before cleanup
                pid = stale[len(base.database or "") + 1 :].split("_")[0]
                if pid.isdigit() and not _pid_alive(int(pid)):
                    conn.execute(text(f'DROP DATABASE IF EXISTS "{stale}" WITH (FORCE)'))
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        url = base.set(database=name).render_as_string(hide_password=False)
        migrate.upgrade(url)
        yield url
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


def _truncate_all(engine: Engine) -> None:
    from opentrace_server.db.base import Base

    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture
def db(migrated: str) -> Iterator[Engine]:
    """The session's database, emptied before and after each test (real commits, so concurrency tests work)."""
    engine = create_engine(migrated)
    try:
        _truncate_all(engine)  # also clears rows left by a test that was killed mid-way
        yield engine
    finally:
        _truncate_all(engine)
        engine.dispose()


BOOTSTRAP_TOKEN = "test-bootstrap-token"
OWNER = {"email": "owner@example.com", "password": "correct horse battery"}


@pytest.fixture
def make_app(db: Engine, migrated: str, tmp_path: Path) -> Iterator[Callable[..., FastAPI]]:
    """Build the real application on this session's empty database, with its own rate-limit counters."""
    created: list[FastAPI] = []

    def _make(**overrides: object) -> FastAPI:
        overrides.setdefault("OPENTRACE_STORAGE_PATH", str(tmp_path / "artifacts"))
        application = create_app(make_settings(DATABASE_URL=migrated, **overrides))
        # Real Redis, but a unique key prefix per app: no flushing, so parallel sessions cannot interfere.
        application.state.limiter = Limiter(TEST_REDIS, prefix=f"ot:test:{uuid.uuid4().hex}:")
        created.append(application)
        return application

    yield _make
    for application in created:
        application.state.engine.dispose()


@pytest.fixture
def api(make_app: Callable[..., FastAPI]) -> Iterator[TestClient]:
    with TestClient(make_app(OPENTRACE_BOOTSTRAP_TOKEN=BOOTSTRAP_TOKEN), raise_server_exceptions=False) as c:
        yield c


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
