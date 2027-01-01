"""Integration tests for the immutable model registry API, secret refs, pinning, and connection test (M2-04, D-009)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from opentrace_adapters import FakeAdapter, OllamaAdapter

pytestmark = pytest.mark.integration


def _create_project(client: TestClient, name: str = "Registry Lab") -> str:
    resp = client.post("/api/v1/projects", json={"name": name})
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


def _invite_member(
    owner: TestClient, login_as: Callable[[str, str], TestClient], *, email: str, role: str
) -> TestClient:
    password = "correct horse battery staple"
    resp = owner.post("/api/v1/members", json={"email": email, "password": password, "role": role})
    assert resp.status_code == 201, resp.text
    return login_as(email, password)


def test_model_versions_immutable_hashing_and_pinning(owner: TestClient) -> None:
    project_id = _create_project(owner)

    create_resp = owner.post(
        f"/api/v1/projects/{project_id}/models",
        json={
            "name": "Qwen Local",
            "provider_type": "fake",
            "model_identifier": "qwen3.5:latest",
            "endpoint_scope": "local",
            "default_parameters": {"default_output": "v1 response", "latency_ms": 2},
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    created = create_resp.json()
    model_id = created["id"]
    v1 = created["latest_version"]
    assert v1["version_number"] == 1
    assert v1["revision_pinned"] is False
    assert v1["resolved_revision"] is None
    assert v1["config_hash"].startswith("sha256:")
    assert v1["secret_ref_set"] is False
    assert "secret_ref" not in created
    assert "secret_ref" not in v1

    # Updating display name alone preserves existing version without creating a new snapshot.
    rename_resp = owner.patch(f"/api/v1/models/{model_id}", json={"name": "Qwen Renamed"})
    assert rename_resp.status_code == 200, rename_resp.text
    assert rename_resp.json()["name"] == "Qwen Renamed"
    assert rename_resp.json()["latest_version"]["id"] == v1["id"]

    # Updating execution parameters creates immutable v2 with a new config_hash; v1 stays untouched.
    patch_resp = owner.patch(
        f"/api/v1/models/{model_id}",
        json={
            "default_parameters": {"default_output": "v2 response", "latency_ms": 5},
            "resolved_revision": "sha256:9f86d081884c7d659a2feaa0c55ad015",
        },
    )
    assert patch_resp.status_code == 200, patch_resp.text
    v2 = patch_resp.json()["latest_version"]
    assert v2["version_number"] == 2
    assert v2["revision_pinned"] is True
    assert v2["config_hash"] != v1["config_hash"]

    # Explicit version snapshot creates v3; unpinned alias stays flagged revision_pinned=False.
    v3_resp = owner.post(
        f"/api/v1/models/{model_id}/versions",
        json={"resolved_revision": "latest", "parameters": {"default_output": "v3 response", "latency_ms": 1}},
    )
    assert v3_resp.status_code == 201, v3_resp.text
    v3 = v3_resp.json()
    assert v3["version_number"] == 3
    assert v3["revision_pinned"] is False
    assert v3["config_hash"] != v2["config_hash"]

    # Fetching v1 directly proves historical snapshot immutability.
    v1_fetched = owner.get(f"/api/v1/model-versions/{v1['id']}")
    assert v1_fetched.status_code == 200, v1_fetched.text
    assert v1_fetched.json()["parameters"] == {"default_output": "v1 response", "latency_ms": 2}
    assert v1_fetched.json()["config_hash"] == v1["config_hash"]

    # Cursor pagination across versions and models works cleanly.
    page1 = owner.get(f"/api/v1/models/{model_id}/versions", params={"limit": 2})
    assert page1.status_code == 200, page1.text
    assert [v["version_number"] for v in page1.json()["items"]] == [3, 2]
    assert page1.json()["next_cursor"] is not None
    page2 = owner.get(f"/api/v1/models/{model_id}/versions", params={"limit": 2, "cursor": page1.json()["next_cursor"]})
    assert [v["version_number"] for v in page2.json()["items"]] == [1]
    assert page2.json()["next_cursor"] is None

    # Archive blocks subsequent PATCH and version creation, and excludes from default listing.
    arch_resp = owner.post(f"/api/v1/models/{model_id}:archive")
    assert arch_resp.status_code == 200, arch_resp.text
    assert arch_resp.json()["archived_at"] is not None
    assert owner.patch(f"/api/v1/models/{model_id}", json={"name": "Nope"}).status_code == 409
    assert owner.post(f"/api/v1/models/{model_id}/versions", json={}).status_code == 409
    assert owner.get(f"/api/v1/projects/{project_id}/models").json()["items"] == []
    assert (
        len(owner.get(f"/api/v1/projects/{project_id}/models", params={"include_archived": True}).json()["items"]) == 1
    )


def test_secret_ref_validation_redaction_and_connection_test(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id = _create_project(owner, "Secrets Lab")

    for bad_ref in (
        "sk-raw-secret-token-value",
        "Bearer literal-value",
        "env:123_INVALID",
        "file:../secret.txt",
        "   ",
    ):
        resp = owner.post(
            f"/api/v1/projects/{project_id}/models",
            json={
                "name": "Bad Ref",
                "provider_type": "fake",
                "model_identifier": "fake-id",
                "secret_ref": bad_ref,
            },
        )
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "invalid_secret_ref"
        assert bad_ref not in resp.text

    secret_val = "test-only-credential-do-not-leak-999"
    monkeypatch.setenv("OPENTRACE_TEST_MODEL_KEY", secret_val)
    monkeypatch.setattr("opentrace_server.security.egress.default_dns_resolver", lambda _h, _p: ("93.184.216.34",))

    ok_resp = owner.post(
        f"/api/v1/projects/{project_id}/models",
        json={
            "name": "Remote Protected",
            "provider_type": "openai_compatible",
            "model_identifier": "gpt-4o-2024-11-20",
            "endpoint_url": "https://api.example.com/v1",
            "endpoint_scope": "remote",
            "secret_ref": "env:OPENTRACE_TEST_MODEL_KEY",
        },
    )
    assert ok_resp.status_code == 201, ok_resp.text
    raw_create = json.dumps(ok_resp.json())
    assert "OPENTRACE_TEST_MODEL_KEY" not in raw_create
    assert secret_val not in raw_create
    assert ok_resp.json()["secret_ref_set"] is True
    assert ok_resp.json()["latest_version"]["secret_ref_set"] is True
    model_id = ok_resp.json()["id"]

    # Force an adapter healthcheck error whose detail deliberately mentions the resolved secret and ref.
    def _leaky_healthcheck(self: Any, config: Any) -> Any:
        from opentrace_core.domain import HealthcheckResult

        return HealthcheckResult(
            healthy=False,
            detail=f"Upstream rejected {secret_val} from {config.secret_ref}",
        )

    from opentrace_adapters import OpenAICompatibleAdapter

    monkeypatch.setattr(OpenAICompatibleAdapter, "healthcheck", _leaky_healthcheck)
    test_resp = owner.post(f"/api/v1/models/{model_id}:test")
    assert test_resp.status_code == 200, test_resp.text
    body = test_resp.json()
    assert body["healthy"] is False
    assert secret_val not in body["detail"]
    assert "OPENTRACE_TEST_MODEL_KEY" not in body["detail"]
    assert "[REDACTED]" in body["detail"]


def test_fake_and_local_ollama_connection_test_and_egress_revalidation(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id = _create_project(owner, "Connect Lab")

    # Fake adapter connection test works out of the box.
    fake_resp = owner.post(
        f"/api/v1/projects/{project_id}/models",
        json={
            "name": "Fake Runner",
            "provider_type": "fake",
            "model_identifier": "fake-base",
            "default_parameters": {"healthcheck_healthy": True, "resolved_revision": "fake-rev-42"},
        },
    )
    assert fake_resp.status_code == 201, fake_resp.text
    fake_test = owner.post(f"/api/v1/models/{fake_resp.json()['id']}:test")
    assert fake_test.status_code == 200, fake_test.text
    assert fake_test.json()["healthy"] is True
    assert fake_test.json()["resolved_revision"] == "fake-rev-42"
    assert fake_test.json()["revision_pinned"] is True
    assert fake_test.json()["capabilities"]["chat"] is True

    # Remote model passes DNS check on creation, then DNS rebinds to metadata IP at :test time.
    monkeypatch.setattr("opentrace_server.security.egress.default_dns_resolver", lambda _h, _p: ("93.184.216.34",))
    remote_resp = owner.post(
        f"/api/v1/projects/{project_id}/models",
        json={
            "name": "Rebinding Target",
            "provider_type": "openai_compatible",
            "model_identifier": "custom-model",
            "endpoint_url": "https://rebind-check.example/v1",
            "endpoint_scope": "remote",
        },
    )
    assert remote_resp.status_code == 201, remote_resp.text
    monkeypatch.setattr("opentrace_server.security.egress.default_dns_resolver", lambda _h, _p: ("169.254.169.254",))
    rebind_test = owner.post(f"/api/v1/models/{remote_resp.json()['id']}:test")
    assert rebind_test.status_code == 422
    assert rebind_test.json()["error"]["code"] == "egress_denied"

    # Mocked Ollama healthcheck works via local loopback endpoint.
    monkeypatch.setattr(
        OllamaAdapter,
        "healthcheck",
        lambda _self, _cfg: FakeAdapter().healthcheck(_fake_cfg(resolved_revision="sha256:abc123")),
    )
    ollama_resp = owner.post(
        f"/api/v1/projects/{project_id}/models",
        json={
            "name": "Ollama Qwen",
            "provider_type": "ollama",
            "model_identifier": "qwen3.5:2b",
        },
    )
    assert ollama_resp.status_code == 201, ollama_resp.text
    assert ollama_resp.json()["endpoint_url"] == "http://127.0.0.1:11434"
    ol_test = owner.post(f"/api/v1/models/{ollama_resp.json()['id']}:test")
    assert ol_test.status_code == 200, ol_test.text
    assert ol_test.json()["healthy"] is True
    assert ol_test.json()["resolved_revision"] == "sha256:abc123"


def _fake_cfg(*, resolved_revision: str) -> Any:
    from opentrace_core.domain import ModelConfig

    return ModelConfig(
        provider_type="fake",
        model_identifier="fake",
        extra_params={"resolved_revision": resolved_revision},
    )


def test_remote_endpoints_require_admin_and_audit_endpoint_changes(
    owner: TestClient,
    login_as: Callable[[str, str], TestClient],
    db: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = _create_project(owner, "Admin Egress")
    member = _invite_member(owner, login_as, email="member@example.com", role="member")
    monkeypatch.setattr("opentrace_server.security.egress.default_dns_resolver", lambda _h, _p: ("93.184.216.34",))

    # Non-admin member cannot register remote endpoint.
    denied = member.post(
        f"/api/v1/projects/{project_id}/models",
        json={
            "name": "Member Remote",
            "provider_type": "openai_compatible",
            "model_identifier": "gpt-4o",
            "endpoint_url": "https://api.example.com/v1",
            "endpoint_scope": "remote",
        },
    )
    assert denied.status_code == 403

    # Non-admin CAN register local model, but cannot PATCH it to remote.
    local_ok = member.post(
        f"/api/v1/projects/{project_id}/models",
        json={
            "name": "Member Local",
            "provider_type": "ollama",
            "model_identifier": "qwen3.5:2b",
            "endpoint_scope": "local",
        },
    )
    assert local_ok.status_code == 201, local_ok.text
    model_id = local_ok.json()["id"]

    escalate = member.patch(
        f"/api/v1/models/{model_id}",
        json={"endpoint_scope": "remote", "endpoint_url": "https://api.example.com/v1"},
    )
    assert escalate.status_code == 403

    # Owner switches model to remote -> triggers `model.endpoint_change` audit event without secrets.
    promoted = owner.patch(
        f"/api/v1/models/{model_id}",
        json={
            "endpoint_scope": "remote",
            "endpoint_url": "https://api.example.com/v1",
            "secret_ref": "env:OPENAI_API_KEY",
        },
    )
    assert promoted.status_code == 200, promoted.text

    with db.connect() as conn:
        actions = list(
            conn.execute(
                text("SELECT action, metadata_json FROM audit_events WHERE resource_id = :rid ORDER BY created_at ASC"),
                {"rid": model_id},
            )
        )
    assert [row[0] for row in actions] == ["model.create", "model.endpoint_change"]
    assert "OPENAI_API_KEY" not in json.dumps(actions[1][1])
    assert actions[1][1]["endpoint_scope"] == "remote"


def test_cross_project_db_rejection_and_tenant_isolation(
    owner: TestClient, new_client: Callable[[], TestClient], db: Engine
) -> None:
    p1 = _create_project(owner, "P1")
    p2 = _create_project(owner, "P2")
    m = owner.post(
        f"/api/v1/projects/{p1}/models",
        json={"name": "P1 Fake", "provider_type": "fake", "model_identifier": "f1"},
    )
    assert m.status_code == 201
    model_id = uuid.UUID(m.json()["id"])

    # Database composite FK prevents creating a ModelVersion under P2 referencing P1's Model.
    with db.connect() as conn:
        ws_id = conn.execute(text("SELECT workspace_id FROM projects WHERE id = :p"), {"p": uuid.UUID(p1)}).scalar_one()
    with pytest.raises(sa.exc.IntegrityError, match="fk_model_versions_project_model"), db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO model_versions "
                "(id, workspace_id, project_id, model_id, version_number, "
                "provider_type, model_identifier, config_hash) "
                "VALUES (:i, :w, :p, :m, 99, 'fake', 'f1', 'sha256:x')"
            ),
            {"i": uuid.uuid4(), "w": ws_id, "p": uuid.UUID(p2), "m": model_id},
        )

    # Project-scoped API key for P2 cannot read P1's model or version.
    key_resp = owner.post(
        "/api/v1/api-keys",
        json={"name": "P2 key", "project_id": p2, "scopes": ["read", "write"]},
    )
    assert key_resp.status_code == 201, key_resp.text
    p2_client = new_client()
    p2_client.headers["Authorization"] = f"Bearer {key_resp.json()['key']}"
    assert p2_client.get(f"/api/v1/models/{model_id}").status_code == 404
    assert p2_client.get(f"/api/v1/model-versions/{m.json()['latest_version']['id']}").status_code == 404


def test_metadata_blocked_via_models_api(owner: TestClient) -> None:
    project_id = _create_project(owner, "Metadata Check")
    resp = owner.post(
        f"/api/v1/projects/{project_id}/models",
        json={
            "name": "IMDS Blocked",
            "provider_type": "openai_compatible",
            "model_identifier": "any",
            "endpoint_url": "http://169.254.169.254/latest/meta-data",
            "endpoint_scope": "remote",
        },
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "egress_denied"
