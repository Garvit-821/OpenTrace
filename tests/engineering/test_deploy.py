from __future__ import annotations

import re
from pathlib import Path

import yaml  # type: ignore[import-untyped]

from opentrace_llm.cli.app import _render_env
from opentrace_server.settings import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_PATH = REPO_ROOT / "deploy" / "docker-compose.yml"
DOCKERFILE_PATH = REPO_ROOT / "deploy" / "containers" / "Dockerfile"
DOCKERIGNORE_PATH = REPO_ROOT / "deploy" / "containers" / "Dockerfile.dockerignore"
DOC_PATH = REPO_ROOT / "docs" / "self-hosting.md"


def _interpolate_compose_env(template: dict[str, object], env: dict[str, str]) -> dict[str, str]:
    pattern = re.compile(r"\$\{([A-Z0-9_]+)(:-|:\?)([^}]*)\}")

    def _replace(match: re.Match[str]) -> str:
        var, op, arg = match.group(1), match.group(2), match.group(3)
        val = env.get(var, "")
        if op == ":-":
            return val if val else arg
        if not val:
            raise AssertionError(f"missing required variable {var}: {arg}")
        return val

    return {k: pattern.sub(_replace, str(v)) for k, v in template.items()}


def test_compose_services_healthchecks_volumes_and_secrets() -> None:
    raw = COMPOSE_PATH.read_text(encoding="utf-8")
    compose = yaml.safe_load(raw)

    services = compose["services"]
    assert set(services) == {"postgres", "redis", "api", "worker", "scheduler"}

    # Every service defines a healthcheck.
    for name, cfg in services.items():
        assert "healthcheck" in cfg, f"{name} missing healthcheck"

    # Required secrets have no fallback defaults anywhere in compose.
    assert "change-me" not in raw
    assert ":?" in raw
    pg_env = services["postgres"]["environment"]
    assert str(pg_env["POSTGRES_PASSWORD"]).startswith("${POSTGRES_PASSWORD:?")
    api_env = services["api"]["environment"]
    assert str(api_env["OPENTRACE_SECRET_KEY"]).startswith("${OPENTRACE_SECRET_KEY:?")
    assert str(api_env["DATABASE_URL"]).startswith("postgresql+psycopg://")
    assert ":${POSTGRES_PASSWORD:?" in str(api_env["DATABASE_URL"])

    # Only named volumes exist (no host bind mounts like ./ or /var/...).
    named_volumes = set(compose["volumes"])
    assert named_volumes == {"opentrace_pgdata", "opentrace_redisdata", "opentrace_artifacts"}
    for name, cfg in services.items():
        for vol in cfg.get("volumes", []):
            src, _target = str(vol).split(":", 1)
            assert src in named_volumes, f"{name} uses non-named volume source {src!r}"

    # Storage path matches artifact volume target and API binds loopback only.
    assert api_env["OPENTRACE_STORAGE_PATH"] == "/var/lib/opentrace/artifacts"
    assert str(services["api"]["ports"][0]).startswith("127.0.0.1:")

    # Hardening on application services and redis.
    for name in ("api", "worker", "scheduler"):
        cfg = services[name]
        assert cfg.get("cap_drop") == ["ALL"]
        assert "no-new-privileges:true" in cfg.get("security_opt", [])
        assert cfg.get("read_only") is True
    assert "volumes" not in services["scheduler"]

    assert services["redis"].get("user") == "999:1000"
    assert "no-new-privileges:true" in services["postgres"].get("security_opt", [])
    assert "ports" not in services["postgres"]
    assert "ports" not in services["redis"]


def test_compose_env_from_opentrace_init_loads_settings_cleanly() -> None:
    compose = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    x_env = compose["x-app-env"]

    rendered = _render_env("https://opentrace.example.com")
    env_map: dict[str, str] = {}
    for line in rendered.splitlines():
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env_map[k] = v
    env_map["POSTGRES_PASSWORD"] = "pg-generated-secret-hex"

    resolved = _interpolate_compose_env(x_env, env_map)
    loaded = Settings(_env_file=None, **resolved)
    assert loaded.secure_cookies is True
    assert bool(loaded.bootstrap_token) is True
    assert str(loaded.storage_path) == "/var/lib/opentrace/artifacts"
    assert str(loaded.web_dist) == "/app/web/dist"

    # Removing OPENTRACE_BOOTSTRAP_TOKEN after initial setup disables setup without validation errors.
    del env_map["OPENTRACE_BOOTSTRAP_TOKEN"]
    resolved_after_setup = _interpolate_compose_env(x_env, env_map)
    loaded_after = Settings(_env_file=None, **resolved_after_setup)
    assert bool(loaded_after.bootstrap_token) is False


def test_dockerfile_is_multistage_and_non_root() -> None:
    text = DOCKERFILE_PATH.read_text(encoding="utf-8")
    stages = re.findall(r"^FROM\s+\S+\s+AS\s+(\S+)", text, flags=re.MULTILINE)
    assert stages == ["web-builder", "py-builder", "runtime"]
    assert "COREPACK_ENABLE_DOWNLOAD_PROMPT=0" in text
    assert "ghcr.io/astral-sh/uv:0.13" in text

    # Non-root USER must be numeric and come before CMD.
    user_match = re.search(r"^USER\s+10001:10001\s*$", text, flags=re.MULTILINE)
    cmd_match = re.search(r"^CMD\s+\[", text, flags=re.MULTILINE)
    assert user_match is not None
    assert cmd_match is not None
    assert user_match.start() < cmd_match.start()
    assert "OPENTRACE_WEB_DIST=/app/web/dist" in text
    assert "opentrace-server" in text
    assert DOCKERIGNORE_PATH.is_file()


def test_self_hosting_docs_cover_init_secrets_and_status() -> None:
    doc = DOC_PATH.read_text(encoding="utf-8")
    assert "opentrace init" in doc
    assert "POSTGRES_PASSWORD" in doc
    assert "OPENTRACE_BOOTSTRAP_TOKEN" in doc
    assert "unverified" in doc
