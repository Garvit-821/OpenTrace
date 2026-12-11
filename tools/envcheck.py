#!/usr/bin/env python3
"""Report which OpenTrace prerequisites this host has, with an exact remedy for each gap.

Status: ``ok`` (present and new enough), ``missing`` (required for development), or
``unverified`` (optional; the checks that need it stay unverified, never passed).
Exits 0 only when every required prerequisite is ok. Standard library only, Python 3.9+.
"""

from __future__ import annotations

import argparse
import json
import platform
import re
import shutil
import subprocess
import sys
from typing import Callable, List, NamedTuple, Optional, Tuple

import devservices


class Check(NamedTuple):
    name: str
    required: bool
    status: str  # ok | missing | unverified
    detail: str
    remedy: str


def run(cmd: List[str], timeout: float = 15) -> Optional[str]:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return (out.stdout + out.stderr).strip() if out.returncode == 0 else None


def version_of(text: Optional[str]) -> Optional[Tuple[int, ...]]:
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    return tuple(int(x) for x in m.groups() if x is not None) if m else None


def tool(name: str, cmd: List[str], minimum: Tuple[int, ...], required: bool, remedy: str) -> Check:
    if not shutil.which(cmd[0]):
        return Check(name, required, "missing" if required else "unverified", "not found on PATH", remedy)
    out = run(cmd)
    found = version_of(out)
    if found is None:
        return Check(name, required, "missing" if required else "unverified", "could not read version", remedy)
    shown = ".".join(str(x) for x in found)
    if found < minimum:
        need = ".".join(str(x) for x in minimum)
        return Check(name, required, "missing" if required else "unverified", "{} < {}".format(shown, need), remedy)
    return Check(name, required, "ok", shown, "")


def uv_python(minor: str) -> Check:
    found = run(["uv", "python", "find", minor]) if shutil.which("uv") else None
    if found:
        return Check("Python " + minor, True, "ok", found.splitlines()[-1], "")
    return Check("Python " + minor, True, "missing", "not found by uv", "uv python install " + minor)


def postgres() -> Check:
    binary = devservices.find_pg_bin("postgres")
    if binary:
        return Check("PostgreSQL >= 16", True, "ok", "{} ({})".format(devservices.pg_major(binary), binary), "")
    return Check(
        "PostgreSQL >= 16",
        True,
        "missing",
        "no postgres >= 16 binary found",
        "macOS: brew install postgresql@16 · Debian/Ubuntu/WSL2: enable the PGDG apt repo "
        "(apt.postgresql.org) for Debian 12 / Ubuntu 22.04, then sudo apt install postgresql-16",
    )


def docker_compose() -> Check:
    remedy = "Install Docker Desktop, OrbStack or Docker Engine with compose (only needed for Compose checks)"
    if not shutil.which("docker"):
        return Check("Docker Compose", False, "unverified", "docker not found", remedy)
    out = run(["docker", "compose", "version"])
    if not out:
        return Check("Docker Compose", False, "unverified", "docker present but `docker compose` unavailable", remedy)
    if run(["docker", "info", "--format", "{{.ServerVersion}}"]) is None:
        return Check("Docker Compose", False, "unverified", "docker daemon not reachable", "start the Docker daemon")
    return Check("Docker Compose", False, "ok", out.splitlines()[0], "")


def local_ollama_models(listing: str) -> List[str]:
    """Model names from `ollama list` that run locally. Cloud models (tag `cloud`/`*-cloud`, no size) are remote."""
    names = []
    for line in listing.splitlines()[1:]:
        cols = line.split()
        if len(cols) < 3:
            continue
        name, size = cols[0], cols[2]
        tag = name.rsplit(":", 1)[-1]
        if tag == "cloud" or tag.endswith("-cloud") or size == "-":
            continue
        names.append(name)
    return names


def ollama() -> Check:
    if not shutil.which("ollama"):
        return Check(
            "Ollama",
            False,
            "unverified",
            "not installed (real-provider smoke tests stay unverified)",
            "https://ollama.com/download, then `ollama pull <model>`",
        )
    listed = run(["ollama", "list"])
    if listed is None:
        return Check("Ollama", False, "unverified", "installed but server not running", "ollama serve")
    local = local_ollama_models(listed)
    if not local:
        return Check("Ollama", False, "unverified", "no local models", "ollama pull qwen3.5:2b")
    return Check("Ollama", False, "ok", "local models: " + ", ".join(local), "")


def accelerator() -> Check:
    if run(["nvidia-smi", "-L"]):
        return Check("GPU", False, "ok", "NVIDIA CUDA device present", "")
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        return Check("GPU", False, "ok", "Apple Silicon (MPS for host-native inference only, not in containers)", "")
    return Check("GPU", False, "unverified", "no CUDA or MPS device; CPU inference only", "")


def checks() -> List[Check]:
    items: List[Callable[[], Check]] = [
        lambda: Check(
            "python3 (hooks/tools)",
            True,
            "ok" if sys.version_info >= (3, 9) else "missing",
            platform.python_version(),
            "" if sys.version_info >= (3, 9) else "install Python >= 3.9 as python3",
        ),
        lambda: tool("git", ["git", "--version"], (2, 30), True, "install git"),
        lambda: tool("uv", ["uv", "--version"], (0, 8), True, "brew install uv, or see docs.astral.sh/uv"),
        lambda: uv_python("3.12"),
        lambda: uv_python("3.11"),
        lambda: tool("Node.js", ["node", "--version"], (22, 12), True, "install Node.js 24 LTS (nvm install 24)"),
        lambda: tool("pnpm (corepack)", ["corepack", "pnpm", "--version"], (10, 0), True, "corepack enable pnpm"),
        postgres,
        lambda: tool(
            "Redis",
            ["redis-server", "--version"],
            (7, 0),
            True,
            "macOS: brew install redis · Debian/Ubuntu/WSL2: add the packages.redis.io apt repo "
            "for Debian 12 / Ubuntu 22.04, then sudo apt install redis-server",
        ),
        docker_compose,
        ollama,
        accelerator,
        lambda: tool(
            "Claude Code CLI (supervisor)",
            ["claude", "--version"],
            (2, 0),
            False,
            "needed only for tools/supervisor.py",
        ),
    ]
    return [item() for item in items]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)
    results = checks()
    if args.json:
        print(json.dumps([r._asdict() for r in results], indent=2))
    else:
        width = max(len(r.name) for r in results)
        for r in results:
            line = "{:<10} {:<{w}}  {}".format(r.status.upper(), r.name, r.detail, w=width)
            print(line + ("\n{:>10} {}".format("->", r.remedy) if r.remedy and r.status != "ok" else ""))
    return 0 if all(r.status == "ok" for r in results if r.required) else 1


if __name__ == "__main__":
    sys.exit(main())
