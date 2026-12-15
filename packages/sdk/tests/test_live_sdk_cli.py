from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlparse

import httpx
import psycopg
import pytest

from opentrace_llm import OpenTrace, OpenTraceApiError

pytestmark = pytest.mark.integration

TEST_DB = os.environ.get("OPENTRACE_TEST_DATABASE_URL", "postgresql+psycopg://opentrace@127.0.0.1:54329/opentrace_test")
TEST_REDIS = os.environ.get("OPENTRACE_TEST_REDIS_URL", "redis://127.0.0.1:63799/15")


def _reachable(url: str) -> bool:
    parsed = urlparse(url)
    try:
        with socket.create_connection((parsed.hostname or "127.0.0.1", parsed.port or 0), timeout=1):
            return True
    except OSError:
        return False


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _pg_dsn(sqlalchemy_url: str, *, database: str | None = None) -> str:
    parsed = urlparse(sqlalchemy_url.replace("postgresql+psycopg://", "postgresql://", 1))
    db_name = database if database is not None else parsed.path.lstrip("/")
    auth = (
        f"{parsed.username}:{parsed.password}@" if parsed.password else f"{parsed.username}@" if parsed.username else ""
    )
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 5432
    return f"postgresql://{auth}{host}:{port}/{db_name}"


@pytest.fixture
def live_server(tmp_path: Path) -> Iterator[tuple[str, str]]:
    missing = [name for name, url in (("PostgreSQL", TEST_DB), ("Redis", TEST_REDIS)) if not _reachable(url)]
    if missing:
        msg = f"{', '.join(missing)} not reachable; run `python3 tools/devservices.py start`"
        if os.environ.get("OPENTRACE_REQUIRE_SERVICES"):
            pytest.fail(msg)
        pytest.skip(msg)

    db_name = f"opentrace_sdk_{os.getpid()}_{uuid.uuid4().hex[:6]}"
    base_parsed = urlparse(TEST_DB)
    admin_dsn = _pg_dsn(TEST_DB)
    target_url = base_parsed._replace(path=f"/{db_name}").geturl()

    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        for (stale,) in conn.execute("SELECT datname FROM pg_database WHERE datname LIKE 'opentrace_sdk_%'").fetchall():
            parts = stale.split("_")
            if len(parts) >= 3 and parts[2].isdigit() and not _pid_alive(int(parts[2])):
                conn.execute(f'DROP DATABASE IF EXISTS "{stale}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{db_name}"')

    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    bootstrap_token = "sdk-live-bootstrap-token"
    env = {
        **os.environ,
        "DATABASE_URL": target_url,
        "REDIS_URL": TEST_REDIS,
        "OPENTRACE_BASE_URL": base_url,
        "OPENTRACE_COOKIE_SECURE": "false",
        "OPENTRACE_SECRET_KEY": "sdk-live-test-secret-key",
        "OPENTRACE_BOOTSTRAP_TOKEN": bootstrap_token,
        "OPENTRACE_STORAGE_PATH": str(tmp_path / "artifacts"),
    }

    server_bin = str(Path(sys.executable).with_name("opentrace-server"))
    log_path = tmp_path / "server.log"
    proc: subprocess.Popen[str] | None = None
    try:
        subprocess.run(
            [server_bin, "migrate", "upgrade"],
            env=env,
            cwd=str(tmp_path),
            timeout=30,
            check=True,
        )
        with log_path.open("w", encoding="utf-8") as log_fh:
            proc = subprocess.Popen(
                [server_bin, "api", "--host", "127.0.0.1", "--port", str(port)],
                env=env,
                cwd=str(tmp_path),
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                text=True,
            )
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                out = log_path.read_text(encoding="utf-8", errors="replace")
                raise RuntimeError(f"API server exited early ({proc.returncode}): {out}")
            try:
                r = httpx.get(f"{base_url}/api/v1/health/live", timeout=1.0)
                if r.status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        else:
            raise RuntimeError("Timed out waiting for opentrace-server api")

        with httpx.Client(base_url=base_url, timeout=5.0) as setup_client:
            setup = setup_client.post(
                "/api/v1/setup",
                json={
                    "bootstrap_token": bootstrap_token,
                    "email": "sdk-owner@example.com",
                    "password": "long live test password",
                },
            )
            assert setup.status_code == 201, setup.text
            key_resp = setup_client.post(
                "/api/v1/api-keys",
                headers={"X-CSRF-Token": setup_client.cookies["ot_csrf"]},
                json={"name": "sdk-live", "scopes": ["read", "write"]},
            )
            assert key_resp.status_code == 201, key_resp.text
            api_key = key_resp.json()["key"]

        yield base_url, api_key
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=5)
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')


def test_sdk_and_cli_live_against_running_server(live_server: tuple[str, str], tmp_path: Path) -> None:
    base_url, api_key = live_server

    with OpenTrace(base_url=base_url, api_key=api_key) as client:
        created = client.projects.create(name="Live SDK Project", slug="live-sdk")
        assert created.slug == "live-sdk"
        fetched = client.projects.get(created.id)
        assert fetched.id == created.id
        updated = client.projects.update(created.id, description="Updated via SDK")
        assert updated.description == "Updated via SDK"
        cleared = client.projects.update(created.id, description=None)
        assert cleared.description is None
        listed = client.projects.list()
        assert [p.id for p in listed.items] == [created.id]

        with pytest.raises(OpenTraceApiError) as dup_exc:
            client.projects.create(name="Dup", slug="live-sdk")
        assert dup_exc.value.status_code == 409
        assert dup_exc.value.code == "slug_taken"
        assert dup_exc.value.request_id is not None

    # Exercise the installed `opentrace` CLI binary over real HTTP.
    cli_bin = str(Path(sys.executable).with_name("opentrace"))
    cli_env = {**os.environ, "OPENTRACE_BASE_URL": base_url, "OPENTRACE_API_KEY": api_key}

    init_proc = subprocess.run(
        [cli_bin, "init", "--path", str(tmp_path / ".env"), "--json"],
        env=cli_env,
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert json.loads(init_proc.stdout)["generated"] == ["OPENTRACE_SECRET_KEY", "OPENTRACE_BOOTSTRAP_TOKEN"]

    create_proc = subprocess.run(
        [cli_bin, "project", "create", "--name", "CLI Project", "--json"],
        env=cli_env,
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    cli_proj = json.loads(create_proc.stdout)
    assert cli_proj["slug"] == "cli-project"

    list_proc = subprocess.run(
        [cli_bin, "project", "list", "--json"],
        env=cli_env,
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert len(json.loads(list_proc.stdout)["items"]) == 2

    update_proc = subprocess.run(
        [cli_bin, "project", "update", cli_proj["id"], "--description", "From CLI", "--json"],
        env=cli_env,
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert json.loads(update_proc.stdout)["description"] == "From CLI"

    clear_proc = subprocess.run(
        [cli_bin, "project", "update", cli_proj["id"], "--clear-description", "--json"],
        env=cli_env,
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert json.loads(clear_proc.stdout)["description"] is None

    bad_proc = subprocess.run(
        [cli_bin, "project", "get", str(uuid.uuid4()), "--json"],
        env=cli_env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert bad_proc.returncode == 3
    assert json.loads(bad_proc.stderr)["error"]["code"] == "not_found"
