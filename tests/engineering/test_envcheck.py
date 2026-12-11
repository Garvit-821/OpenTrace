import os
import shutil
import signal
import socket
from pathlib import Path

import devservices
import envcheck
import pytest

LISTING = """NAME                   ID              SIZE      MODIFIED
qwen3.5:2b             0689d44085e0    2.7 GB    9 days ago
kimi-k3.1-pro:cloud    f9d7b437bb5a    -         10 days ago
gemma4:31b-cloud       ef09f235533c    -         2 months ago
"""


def test_cloud_models_are_never_reported_as_local() -> None:
    assert envcheck.local_ollama_models(LISTING) == ["qwen3.5:2b"]


def test_version_parsing() -> None:
    assert envcheck.version_of("v24.20.0") == (24, 20, 0)
    assert envcheck.version_of("uv 0.13.7 (Homebrew)") == (0, 13, 7)
    assert envcheck.version_of("no digits") is None


def test_missing_required_tool_has_remedy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    check = envcheck.tool("uv", ["uv", "--version"], (0, 8), True, "brew install uv")
    assert check.status == "missing"
    assert check.remedy == "brew install uv"


def test_too_old_optional_tool_is_unverified(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: "/bin/" + name)
    monkeypatch.setattr(envcheck, "run", lambda _cmd, timeout=15: "tool 1.2.3")
    check = envcheck.tool("x", ["x", "--version"], (2, 0), False, "upgrade x")
    assert check.status == "unverified"
    assert "1.2.3 < 2.0" in check.detail


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.integration
@pytest.mark.skipif(
    not (devservices.find_pg_bin("initdb") and shutil.which("redis-server")),
    reason="PostgreSQL >= 16 or redis-server not installed",
)
def test_devservices_start_is_idempotent_and_stop_works(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENTRACE_DEVSERVICES_DIR", str(tmp_path / "dir with spaces"))
    monkeypatch.setenv("OPENTRACE_DEV_PG_PORT", str(free_port()))
    monkeypatch.setenv("OPENTRACE_DEV_REDIS_PORT", str(free_port()))
    try:
        assert "started" in devservices.pg_start()
        assert "already running" in devservices.pg_start()
        assert "started" in devservices.redis_start()
        assert "already running" in devservices.redis_start()
        assert all("running" in line for line in devservices.status())
        # A crash leaves a stale pid file: stop must report it, not raise, and must still stop Redis.
        pid = int((tmp_path / "dir with spaces" / "postgres" / "postmaster.pid").read_text().splitlines()[0])
        os.kill(pid, signal.SIGKILL)
        assert devservices.wait_for(lambda: not devservices.port_open(int(os.environ["OPENTRACE_DEV_PG_PORT"])), 10)
        assert "not running" in devservices.pg_stop()
    finally:
        devservices.pg_stop()
        devservices.redis_stop()
    assert not devservices.port_open(int(os.environ["OPENTRACE_DEV_PG_PORT"]))
    assert not devservices.port_open(int(os.environ["OPENTRACE_DEV_REDIS_PORT"]))


def test_debian_ubuntu_remedies_mention_upstream_repos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(envcheck.devservices, "find_pg_bin", lambda _name: None)
    pg_check = envcheck.postgres()
    assert pg_check.status == "missing"
    assert "apt.postgresql.org" in pg_check.remedy

    monkeypatch.setattr(shutil, "which", lambda _name: None)
    redis_check = next(c for c in envcheck.checks() if c.name == "Redis")
    assert redis_check.status == "missing"
    assert "packages.redis.io" in redis_check.remedy
