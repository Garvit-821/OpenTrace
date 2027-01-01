"""Integration tests for models, datasets, persisted evaluation runs, comparisons, and Ollama discovery."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from opentrace_adapters import OllamaAdapter

pytestmark = pytest.mark.integration


def _create_project(owner: TestClient, name: str = "Eval Studio") -> str:
    resp = owner.post("/api/v1/projects", json={"name": name})
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


def test_list_evaluators_returns_builtins(owner: TestClient) -> None:
    resp = owner.get("/api/v1/evaluators")
    assert resp.status_code == 200, resp.text
    names = {item["name"] for item in resp.json()}
    assert {"exact", "contains", "regex", "json_valid", "json_schema", "instruction_check"}.issubset(names)


def test_ollama_discovery_rejects_remote_and_handles_mock(owner: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    bad = owner.get("/api/v1/ollama/models", params={"endpoint_url": "https://example.com"})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "egress_denied"

    def fake_list(
        self: OllamaAdapter, *, endpoint_url: str | None = None, timeout_seconds: float = 5.0
    ) -> list[dict[str, object]]:
        return [
            {
                "name": "qwen2.5:7b",
                "size_bytes": 4_600_000_000,
                "modified_at": "2026-12-30T00:00:00Z",
                "digest": "sha256:abc",
                "family": "qwen2",
                "parameter_size": "7B",
                "quantization_level": "Q4_K_M",
            }
        ]

    monkeypatch.setattr(OllamaAdapter, "list_models", fake_list)
    ok = owner.get("/api/v1/ollama/models")
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["available"] is True
    assert body["models"][0]["name"] == "qwen2.5:7b"


def test_models_datasets_runs_and_comparisons_end_to_end(owner: TestClient) -> None:
    project_id = _create_project(owner)

    # Create two fake models: one always returns valid JSON containing OK, one returns plain text.
    m_base = owner.post(
        f"/api/v1/projects/{project_id}/studio/models",
        json={
            "name": "Baseline Fake",
            "provider_type": "fake",
            "model_identifier": "fake-base",
            "parameters": {"default_output": '{"status":"OK"}'},
        },
    )
    assert m_base.status_code == 201, m_base.text
    base_model_id = m_base.json()["id"]

    m_cand = owner.post(
        f"/api/v1/projects/{project_id}/studio/models",
        json={
            "name": "Candidate Fake",
            "provider_type": "fake",
            "model_identifier": "fake-cand",
            "parameters": {"default_output": "sorry cannot answer"},
        },
    )
    assert m_cand.status_code == 201, m_cand.text
    cand_model_id = m_cand.json()["id"]

    # Reject remote endpoint in local scope.
    bad_model = owner.post(
        f"/api/v1/projects/{project_id}/studio/models",
        json={
            "name": "Remote Ollama",
            "provider_type": "ollama",
            "model_identifier": "qwen2.5:7b",
            "endpoint_url": "https://example.com",
        },
    )
    assert bad_model.status_code == 422

    # Create dataset with compact cases.
    ds = owner.post(
        f"/api/v1/projects/{project_id}/studio/datasets",
        json={
            "name": "Quick JSON Check",
            "description": "Checks JSON validity and keyword presence",
            "cases": [
                {"case_id": "c1", "prompt": "Return JSON with status OK", "reference_output": "OK"},
                {"case_id": "c2", "prompt": "Confirm health status", "reference_output": "OK"},
            ],
        },
    )
    assert ds.status_code == 201, ds.text
    dataset_id = ds.json()["id"]
    assert ds.json()["case_count"] == 2
    assert ds.json()["content_hash"].startswith("sha256:")

    dup = owner.post(
        f"/api/v1/projects/{project_id}/studio/datasets",
        json={
            "name": "Duplicate",
            "slug": "quick-json-check",
            "cases": [{"case_id": "c1", "prompt": "hi"}],
        },
    )
    assert dup.status_code == 409

    # Run baseline evaluation.
    r_base = owner.post(
        f"/api/v1/projects/{project_id}/runs",
        json={
            "name": "Baseline Run",
            "dataset_id": dataset_id,
            "model_id": base_model_id,
            "evaluators": [
                {"name": "json_valid", "config": {}},
                {"name": "contains", "config": {"substrings": ["OK"]}},
            ],
        },
    )
    assert r_base.status_code == 201, r_base.text
    base_run = r_base.json()
    assert base_run["status"] == "completed"
    assert base_run["summary"]["total_cases"] == 2
    assert base_run["summary"]["passed_cases"] == 2
    assert base_run["summary"]["pass_rate"] == 1.0

    # Run candidate evaluation that regresses.
    r_cand = owner.post(
        f"/api/v1/projects/{project_id}/runs",
        json={
            "name": "Candidate Run",
            "dataset_id": dataset_id,
            "model_id": cand_model_id,
            "evaluators": [
                {"name": "json_valid", "config": {}},
                {"name": "contains", "config": {"substrings": ["OK"]}},
            ],
        },
    )
    assert r_cand.status_code == 201, r_cand.text
    cand_run = r_cand.json()
    assert cand_run["summary"]["passed_cases"] == 0
    assert cand_run["summary"]["pass_rate"] == 0.0

    # Compare baseline vs candidate.
    cmp = owner.get(
        f"/api/v1/projects/{project_id}/comparisons",
        params={"baseline_run_id": base_run["id"], "candidate_run_id": cand_run["id"]},
    )
    assert cmp.status_code == 200, cmp.text
    cmp_body = cmp.json()
    assert cmp_body["has_regression"] is True
    assert len(cmp_body["case_diffs"]) == 2
    assert all(c["change"] == "regressed" for c in cmp_body["case_diffs"])

    # Verify list & project isolation.
    other_project = _create_project(owner, name="Other Project")
    assert owner.get(f"/api/v1/projects/{other_project}/runs/{base_run['id']}").status_code == 404
    assert len(owner.get(f"/api/v1/projects/{project_id}/studio/models").json()) == 2
    assert len(owner.get(f"/api/v1/projects/{project_id}/studio/datasets").json()) == 1
    assert len(owner.get(f"/api/v1/projects/{project_id}/runs").json()) == 2

    # Clean delete endpoints.
    assert owner.delete(f"/api/v1/projects/{project_id}/studio/models/{cand_model_id}").status_code == 204
    assert owner.delete(f"/api/v1/projects/{project_id}/studio/datasets/{dataset_id}").status_code == 204
