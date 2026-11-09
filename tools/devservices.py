#!/usr/bin/env python3
"""Run PostgreSQL 16+ and Redis for development and tests without Docker (docs/decisions.md D-018).

Data lives in ``.local/`` (override with OPENTRACE_DEVSERVICES_DIR). Both services listen on
127.0.0.1 only. PostgreSQL uses trust authentication on loopback: development only, never
for a deployment. Standard library only, Python 3.9 compatible.
"""

from __future__ import annotations

import argparse
import contextlib
import glob
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parent.parent
PG_MIN_MAJOR = 16
PG_DATABASES = ("opentrace", "opentrace_test")
PG_USER = "opentrace"


def base_dir() -> Path:
    return Path(os.environ.get("OPENTRACE_DEVSERVICES_DIR") or ROOT / ".local")


def pg_port() -> int:
    return int(os.environ.get("OPENTRACE_DEV_PG_PORT", "54329"))


def redis_port() -> int:
    return int(os.environ.get("OPENTRACE_DEV_REDIS_PORT", "63799"))


def find_pg_bin(name: str) -> Optional[str]:
    """Find a PostgreSQL binary, preferring PATH, then common versioned install locations."""
    candidates = [shutil.which(name)]
    patterns = ["/opt/homebrew/opt/postgresql@*/bin/", "/usr/local/opt/postgresql@*/bin/", "/usr/lib/postgresql/*/bin/"]
    for pattern in patterns:
        candidates += sorted(glob.glob(pattern + name), reverse=True)
    for c in candidates:
        if c and os.access(c, os.X_OK) and pg_major(c) >= PG_MIN_MAJOR:
            return c
    return None


def pg_major(binary: str) -> int:
    try:
        out = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return 0
    m = re.search(r"(\d+)(?:\.\d+)?", out)
    return int(m.group(1)) if m else 0


def port_open(port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def redis_command(port: int, command: str) -> str:
    with socket.create_connection(("127.0.0.1", port), timeout=2) as s:
        s.sendall(command.encode() + b"\r\n")
        return s.recv(256).decode("utf-8", "replace").strip()


def wait_for(check, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.2)
    return False


def pg_start() -> str:
    initdb, pg_ctl, psql = find_pg_bin("initdb"), find_pg_bin("pg_ctl"), find_pg_bin("psql")
    if not (initdb and pg_ctl and psql):
        raise SystemExit(
            "PostgreSQL >= {} not found (macOS: brew install postgresql@16; "
            "Debian/Ubuntu/WSL2: apt install postgresql-16)".format(PG_MIN_MAJOR)
        )
    data = base_dir() / "postgres"
    port = pg_port()
    if not (data / "PG_VERSION").exists():
        data.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [initdb, "-D", str(data), "-U", PG_USER, "--auth=trust", "-E", "UTF8", "--locale=C"],
            check=True,
            capture_output=True,
        )
        with open(data / "postgresql.conf", "a", encoding="utf-8") as conf:
            # TCP on loopback only; no Unix socket (long paths with spaces break socket names).
            conf.write(
                "\n# opentrace devservices\nlisten_addresses = '127.0.0.1'\nport = {}\n"
                "unix_socket_directories = ''\nfsync = off\n".format(port)
            )
    if port_open(port):
        return "postgres: already running on 127.0.0.1:{}".format(port)
    log = base_dir() / "postgres.log"
    subprocess.run(
        [pg_ctl, "-D", str(data), "-l", str(log), "-w", "-t", "30", "start"], check=True, capture_output=True
    )
    for db in PG_DATABASES:
        exists = subprocess.run(
            [
                psql,
                "-h",
                "127.0.0.1",
                "-p",
                str(port),
                "-U",
                PG_USER,
                "-d",
                "postgres",
                "-tAc",
                "SELECT 1 FROM pg_database WHERE datname = '{}'".format(db),  # noqa: S608 constant names
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        if exists != "1":
            subprocess.run(
                [
                    psql,
                    "-h",
                    "127.0.0.1",
                    "-p",
                    str(port),
                    "-U",
                    PG_USER,
                    "-d",
                    "postgres",
                    "-c",
                    'CREATE DATABASE "{}"'.format(db),
                ],
                check=True,
                capture_output=True,
            )
    return "postgres: started on 127.0.0.1:{} (databases: {})".format(port, ", ".join(PG_DATABASES))


def redis_start() -> str:
    server = shutil.which("redis-server")
    if not server:
        raise SystemExit(
            "redis-server not found (macOS: brew install redis; Debian/Ubuntu/WSL2: apt install redis-server)"
        )
    port = redis_port()
    if port_open(port):
        return "redis: already running on 127.0.0.1:{}".format(port)
    data = base_dir() / "redis"
    data.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            server,
            "--port",
            str(port),
            "--bind",
            "127.0.0.1",
            "--daemonize",
            "yes",
            "--dir",
            str(data),
            "--logfile",
            str(base_dir() / "redis.log"),
            "--pidfile",
            str(data / "redis.pid"),
            "--save",
            "",
            "--appendonly",
            "no",
        ],
        check=True,
        capture_output=True,
    )
    if not wait_for(lambda: port_open(port), 10):
        raise SystemExit("redis did not come up; see {}".format(base_dir() / "redis.log"))
    return "redis: started on 127.0.0.1:{}".format(port)


def pg_stop() -> str:
    data = base_dir() / "postgres"
    pg_ctl = find_pg_bin("pg_ctl")
    if not pg_ctl or not (data / "postmaster.pid").exists():
        return "postgres: not running"
    # After a crash or reboot the pid file is stale; `pg_ctl stop` would fail and skip the Redis stop.
    if subprocess.run([pg_ctl, "-D", str(data), "status"], capture_output=True).returncode != 0:
        return "postgres: not running (stale pid file)"
    subprocess.run([pg_ctl, "-D", str(data), "-m", "fast", "-w", "stop"], check=True, capture_output=True)
    return "postgres: stopped"


def redis_stop() -> str:
    port = redis_port()
    if not port_open(port):
        return "redis: not running"
    with contextlib.suppress(OSError):  # the server drops the connection while shutting down
        redis_command(port, "SHUTDOWN NOSAVE")
    wait_for(lambda: not port_open(port), 10)
    return "redis: stopped"


def status() -> List[str]:
    pg = "running" if port_open(pg_port()) else "stopped"
    rd = "stopped"
    if port_open(redis_port()):
        try:
            rd = "running" if redis_command(redis_port(), "PING") == "+PONG" else "unhealthy"
        except OSError:
            rd = "unhealthy"
    return ["postgres: {} (127.0.0.1:{})".format(pg, pg_port()), "redis: {} (127.0.0.1:{})".format(rd, redis_port())]


def env_lines() -> List[str]:
    return [
        "DATABASE_URL=postgresql+psycopg://{}@127.0.0.1:{}/opentrace".format(PG_USER, pg_port()),
        "OPENTRACE_TEST_DATABASE_URL=postgresql+psycopg://{}@127.0.0.1:{}/opentrace_test".format(PG_USER, pg_port()),
        "REDIS_URL=redis://127.0.0.1:{}/0".format(redis_port()),
        "OPENTRACE_TEST_REDIS_URL=redis://127.0.0.1:{}/15".format(redis_port()),
    ]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["start", "stop", "status", "env"])
    args = parser.parse_args(argv)
    if args.command == "start":
        print(pg_start())
        print(redis_start())
        print("\n".join(env_lines()))
    elif args.command == "stop":
        print(pg_stop())
        print(redis_stop())
    elif args.command == "status":
        lines = status()
        print("\n".join(lines))
        return 0 if all("running" in line and "unhealthy" not in line for line in lines) else 1
    else:
        print("\n".join(env_lines()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
