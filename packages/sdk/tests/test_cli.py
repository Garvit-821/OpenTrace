from __future__ import annotations

import json
import stat
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from opentrace_llm.cli.app import EXIT_ERROR, main
from opentrace_llm.client import OpenTrace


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


def _parse_env(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k] = v
    return out


def test_init_writes_env_handles_errors_and_prevents_injection(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env_file = tmp_path / ".env"
    code = main(["init", "--path", str(env_file), "--base-url", "http://127.0.0.1:8080", "--json"])
    assert code == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["path"] == str(env_file)
    assert payload["overwritten"] is False
    assert payload["generated"] == ["OPENTRACE_SECRET_KEY", "OPENTRACE_BOOTSTRAP_TOKEN"]

    raw_text = env_file.read_text(encoding="utf-8")
    env_map = _parse_env(raw_text)
    assert env_map["OPENTRACE_BASE_URL"] == "http://127.0.0.1:8080"
    assert len(env_map["OPENTRACE_SECRET_KEY"]) >= 40
    assert len(env_map["OPENTRACE_BOOTSTRAP_TOKEN"]) >= 30
    assert env_map["OPENTRACE_SECRET_KEY"] != env_map["OPENTRACE_BOOTSTRAP_TOKEN"]
    assert env_map["OPENTRACE_SECRET_KEY"] not in captured.out
    assert env_map["OPENTRACE_BOOTSTRAP_TOKEN"] not in captured.out
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600

    # Refuses overwrite without --force and exits 3.
    code_dup = main(["init", "--path", str(env_file), "--json"])
    assert code_dup == EXIT_ERROR
    err_dup = json.loads(capsys.readouterr().err)
    assert err_dup["error"]["code"] == "env_exists"
    assert env_file.read_text(encoding="utf-8") == raw_text

    # --force overwrites with fresh secrets.
    code_force = main(["init", "--path", str(env_file), "--force", "--json"])
    assert code_force == 0
    forced_payload = json.loads(capsys.readouterr().out)
    assert forced_payload["overwritten"] is True
    new_map = _parse_env(env_file.read_text(encoding="utf-8"))
    assert new_map["OPENTRACE_SECRET_KEY"] != env_map["OPENTRACE_SECRET_KEY"]

    # Refuses symlink even WITHOUT --force (giving unsafe_path, never suggesting --force).
    sym = tmp_path / "sym.env"
    sym.symlink_to(tmp_path / "missing.env")
    assert main(["init", "--path", str(sym), "--json"]) == EXIT_ERROR
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "unsafe_path"
    assert main(["init", "--path", str(sym), "--force", "--json"]) == EXIT_ERROR
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "unsafe_path"

    # Empty path, directory path, and unwriteable parent all exit 3 cleanly without tracebacks.
    assert main(["init", "--path", "", "--json"]) == EXIT_ERROR
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "usage_error"
    assert main(["init", "--path", str(tmp_path), "--json"]) == EXIT_ERROR
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "usage_error"
    assert main(["init", "--path", str(env_file / "nested.env"), "--json"]) == EXIT_ERROR
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "io_error"

    # Invalid/injected base URLs exit 3.
    for bad_url in ("not-a-url", "http://localhost:8000\nOPENTRACE_ENV=prod", "http://:8000"):
        assert main(["init", "--path", str(tmp_path / "bad.env"), "--base-url", bad_url, "--json"]) == EXIT_ERROR
        capsys.readouterr()


def test_usage_and_operational_errors_exit_3(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--help"]) == 0
    assert main([]) == 0
    assert main(["project"]) == 0
    capsys.readouterr()

    for bad_args in (
        ["project", "create"],  # missing --name
        ["project", "create", "--name", "   ", "--json"],
        ["project", "create", "--name", "Ok", "--slug", "   ", "--json"],
        ["project", "list", "--cursor", "   ", "--json"],
        ["project", "get", "not-a-uuid", "--json"],
        ["project", "update", str(uuid.uuid4()), "--json"],  # no fields
        ["project", "update", str(uuid.uuid4()), "--description", "a", "--clear-description", "--json"],
        ["--unknown-flag"],
    ):
        assert main(bad_args) == EXIT_ERROR
        out = capsys.readouterr()
        if "--json" in bad_args:
            assert json.loads(out.err)["error"]["code"] == "usage_error"

    # Bad URL / transport error exits 3 with JSON error.
    assert main(["--base-url", "http://localhost:99999", "project", "list", "--json"]) == EXIT_ERROR
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "sdk_error"


def test_project_commands_json_clear_description_and_error_details(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pid = uuid.uuid4()
    seen_patches: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/v1/projects":
            return httpx.Response(
                200,
                json={"items": [_project_json(id=str(pid), name="P1", slug="p1")], "next_cursor": "cur123"},
            )
        if request.method == "POST" and request.url.path == "/api/v1/projects":
            body = json.loads(request.content)
            if body.get("slug") == "Bad_Slug":
                return httpx.Response(
                    422,
                    json={
                        "error": {
                            "code": "validation_error",
                            "message": "The request is invalid.",
                            "details": {"problems": [{"loc": ["body", "slug"], "msg": "bad"}]},
                            "request_id": "req_422",
                        }
                    },
                )
            return httpx.Response(201, json=_project_json(id=str(pid), name="Created", slug="created"))
        if request.method == "GET" and request.url.path == f"/api/v1/projects/{pid}":
            return httpx.Response(200, json=_project_json(id=str(pid), name="P1", slug="p1"))
        if request.method == "PATCH" and request.url.path == f"/api/v1/projects/{pid}":
            body = json.loads(request.content)
            seen_patches.append(body)
            return httpx.Response(
                200,
                json=_project_json(id=str(pid), name=body.get("name", "P1"), description=body.get("description")),
            )
        return httpx.Response(
            404,
            json={
                "error": {"code": "not_found", "message": "project not found", "details": {}, "request_id": "req_404"}
            },
        )

    monkeypatch.setattr(
        "opentrace_llm.cli.app._client_from_state",
        lambda _state, **_kw: OpenTrace(base_url="http://localhost:8000", transport=httpx.MockTransport(handler)),
    )

    assert main(["--json", "project", "list"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [p["id"] for p in listed["items"]] == [str(pid)]
    assert listed["next_cursor"] == "cur123"

    # Text mode shows next_cursor when present.
    assert main(["project", "list"]) == 0
    assert "next_cursor: cur123" in capsys.readouterr().out

    assert main(["project", "create", "--name", "Created", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["slug"] == "created"

    assert main(["project", "get", str(pid), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["id"] == str(pid)

    assert main(["project", "update", str(pid), "--name", "Renamed", "--clear-description", "--json"]) == 0
    upd = json.loads(capsys.readouterr().out)
    assert upd["name"] == "Renamed"
    assert upd["description"] is None
    assert seen_patches[-1] == {"name": "Renamed", "description": None}

    assert main(["project", "create", "--name", "Bad", "--slug", "Bad_Slug", "--json"]) == EXIT_ERROR
    err_422 = json.loads(capsys.readouterr().err)["error"]
    assert err_422["code"] == "validation_error"
    assert err_422["details"]["problems"][0]["loc"] == ["body", "slug"]
    assert err_422["request_id"] == "req_422"

    assert main(["project", "get", str(uuid.uuid4()), "--json"]) == EXIT_ERROR
    err = json.loads(capsys.readouterr().err)["error"]
    assert err == {"code": "not_found", "message": "project not found", "request_id": "req_404"}
