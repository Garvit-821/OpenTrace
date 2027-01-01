"""Integration tests for dataset validation, provenance, slices, idempotency, limits, and export (M2-05)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

pytestmark = pytest.mark.integration

_REPO_ROOT = Path(__file__).resolve().parents[3]
_STARTER_JSONL = _REPO_ROOT / "datasets" / "examples" / "qwen-starter-demo.jsonl"


def _create_project(client: TestClient, name: str = "Dataset Lab") -> str:
    resp = client.post("/api/v1/projects", json={"name": name})
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


def test_jsonl_upload_slices_case_pagination_and_roundtrip_export(owner: TestClient, db: Engine) -> None:
    project_id = _create_project(owner)
    ds_resp = owner.post(
        f"/api/v1/projects/{project_id}/datasets",
        json={"name": "Qwen Starter", "description": "Original starter smoke suite"},
    )
    assert ds_resp.status_code == 201, ds_resp.text
    dataset_id = ds_resp.json()["id"]
    assert ds_resp.json()["slug"] == "qwen-starter"

    # Duplicate slug inside same project rejected.
    assert (
        owner.post(
            f"/api/v1/projects/{project_id}/datasets",
            json={"name": "Another", "slug": "qwen-starter"},
        ).status_code
        == 409
    )

    provenance = json.dumps(
        {
            "author": "OpenTrace Maintainers",
            "license": "Apache-2.0",
            "review_status": "agent-drafted, pending owner review",
        }
    )
    raw_bytes = _STARTER_JSONL.read_bytes()
    v1_resp = owner.post(
        f"/api/v1/datasets/{dataset_id}/versions",
        data={"provenance": provenance},
        files={"file": ("qwen-starter-demo.jsonl", raw_bytes, "application/x-ndjson")},
    )
    assert v1_resp.status_code == 201, v1_resp.text
    v1 = v1_resp.json()
    assert v1["version_number"] == 1
    assert v1["case_count"] == 5
    assert v1["source_format"] == "jsonl"
    assert v1["content_hash"].startswith("sha256:")
    assert v1["provenance"]["author"] == "OpenTrace Maintainers"
    assert v1["provenance"]["license"] == "Apache-2.0"

    # Slice breakdown lists languages, categories, and tags with exact counts.
    slices_resp = owner.get(f"/api/v1/dataset-versions/{v1['id']}/slices")
    assert slices_resp.status_code == 200, slices_resp.text
    slices = slices_resp.json()
    assert slices["total_cases"] == 5
    assert {item["value"]: item["count"] for item in slices["languages"]} == {"en": 4, "hi": 1}
    assert {item["value"]: item["count"] for item in slices["tags"]}["safety"] == 2

    # Case preview paginates deterministically and stores per-case case_hash.
    page1 = owner.get(f"/api/v1/dataset-versions/{v1['id']}/cases", params={"limit": 3})
    assert page1.status_code == 200, page1.text
    assert len(page1.json()["items"]) == 3
    assert all(item["case_hash"].startswith("sha256:") for item in page1.json()["items"])
    cursor = page1.json()["next_cursor"]
    assert cursor is not None
    page2 = owner.get(f"/api/v1/dataset-versions/{v1['id']}/cases", params={"limit": 3, "cursor": cursor})
    assert page2.status_code == 200, page2.text
    assert len(page2.json()["items"]) == 2
    assert page2.json()["next_cursor"] is None

    # Filtering cases by language/tag narrows results accurately.
    hi_only = owner.get(f"/api/v1/dataset-versions/{v1['id']}/cases", params={"language": "hi"})
    assert len(hi_only.json()["items"]) == 1
    assert hi_only.json()["items"][0]["case_key"] == "demo-hinglish-greeting"

    # Export streams canonical JSONL, logs `export.dataset`, and round-trips to exact same content_hash.
    export_resp = owner.get(f"/api/v1/dataset-versions/{v1['id']}/export")
    assert export_resp.status_code == 200, export_resp.text
    assert export_resp.headers["content-type"].startswith("application/x-ndjson")
    exported_bytes = export_resp.content

    ds2_resp = owner.post(f"/api/v1/projects/{project_id}/datasets", json={"name": "Roundtrip Copy"})
    assert ds2_resp.status_code == 201
    v_roundtrip = owner.post(
        f"/api/v1/datasets/{ds2_resp.json()['id']}/versions",
        data={"provenance": provenance},
        files={"file": ("exported.jsonl", exported_bytes, "application/x-ndjson")},
    )
    assert v_roundtrip.status_code == 201, v_roundtrip.text
    assert v_roundtrip.json()["content_hash"] == v1["content_hash"]

    with db.connect() as conn:
        audit_actions = list(
            conn.execute(
                text("SELECT action FROM audit_events WHERE resource_id = :rid ORDER BY created_at ASC"),
                {"rid": v1["id"]},
            ).scalars()
        )
    assert audit_actions == ["dataset.version_create", "export.dataset"]


def test_csv_import_and_line_column_validation_errors(owner: TestClient) -> None:
    project_id = _create_project(owner, "CSV Validation")
    dataset_id = owner.post(f"/api/v1/projects/{project_id}/datasets", json={"name": "CSV Suite"}).json()["id"]
    provenance = json.dumps({"author": "Garvit-821", "license": "Apache-2.0"})

    # Invalid CSV: row 3 has empty prompt in column 2 -> fails with line=3, column=2, and stores nothing.
    bad_csv = b"case_id,prompt,language,category,tags\nrow-ok,Say hello,en,general,smoke\nrow-bad,,en,general,smoke\n"
    bad_resp = owner.post(
        f"/api/v1/datasets/{dataset_id}/versions",
        data={"provenance": provenance},
        files={"file": ("bad.csv", bad_csv, "text/csv")},
    )
    assert bad_resp.status_code == 422, bad_resp.text
    errors = bad_resp.json()["error"]["details"]["errors"]
    assert errors[0]["line"] == 3
    assert errors[0]["column"] == 2
    assert errors[0]["field"] == "prompt"
    assert owner.get(f"/api/v1/datasets/{dataset_id}/versions").json()["items"] == []

    # Invalid JSONL: line 2 has syntax error -> fails with exact line & column and stores nothing.
    bad_jsonl = b'{"case_id":"c1","prompt":"valid"}\n{"case_id": bad-json}\n'
    bad_jsonl_resp = owner.post(
        f"/api/v1/datasets/{dataset_id}/versions",
        data={"provenance": provenance},
        files={"file": ("bad.jsonl", bad_jsonl, "application/x-ndjson")},
    )
    assert bad_jsonl_resp.status_code == 422
    j_errs = bad_jsonl_resp.json()["error"]["details"]["errors"]
    assert j_errs[0]["line"] == 2
    assert j_errs[0]["column"] >= 1
    assert owner.get(f"/api/v1/datasets/{dataset_id}/versions").json()["items"] == []

    # Valid CSV imports cleanly.
    good_csv = (
        b"case_id,prompt,language,category,tags,reference_output\n"
        b'c-en,What is 2+2?,en,math,"math;basic",4\n'
        b'c-hi,Namaste kahiyega,hi,greeting,"hi;smoke",Namaste\n'
    )
    ok_resp = owner.post(
        f"/api/v1/datasets/{dataset_id}/versions",
        data={"provenance": provenance},
        files={"file": ("good.csv", good_csv, "text/csv")},
    )
    assert ok_resp.status_code == 201, ok_resp.text
    assert ok_resp.json()["source_format"] == "csv"
    assert ok_resp.json()["case_count"] == 2


def test_provenance_idempotency_limits_and_no_url_fetch(owner: TestClient, make_app: Callable[..., FastAPI]) -> None:
    project_id = _create_project(owner, "Idempotency Lab")
    dataset_id = owner.post(f"/api/v1/projects/{project_id}/datasets", json={"name": "Strict Import"}).json()["id"]

    # Provenance requires both author and license.
    for bad_prov in (
        {},
        {"author": "Only Author"},
        {"license": "Apache-2.0"},
        {"author": "   ", "license": "MIT"},
    ):
        r = owner.post(
            f"/api/v1/datasets/{dataset_id}/versions",
            json={"cases": [{"case_id": "c1", "prompt": "hi"}], "provenance": bad_prov},
        )
        assert r.status_code == 422
        assert r.json()["error"]["code"] == "invalid_provenance"

    # URL fetch / extra fields are rejected cleanly.
    url_attempt = owner.post(
        f"/api/v1/datasets/{dataset_id}/versions",
        json={
            "cases": [{"case_id": "c1", "prompt": "hi"}],
            "provenance": {"author": "A", "license": "MIT"},
            "source_url": "https://example.com/data.jsonl",
        },
    )
    assert url_attempt.status_code == 422

    # Idempotency-Key replays identical payload cleanly and rejects conflicting payload with 409.
    body = {
        "cases": [{"case_id": "c1", "prompt": "Reply OK"}],
        "provenance": {"author": "Garvit-821", "license": "Apache-2.0"},
    }
    first = owner.post(
        f"/api/v1/datasets/{dataset_id}/versions",
        headers={"Idempotency-Key": "import-req-1"},
        json=body,
    )
    assert first.status_code == 201, first.text
    replay = owner.post(
        f"/api/v1/datasets/{dataset_id}/versions",
        headers={"Idempotency-Key": "import-req-1"},
        json=body,
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["id"] == first.json()["id"]
    assert len(owner.get(f"/api/v1/datasets/{dataset_id}/versions").json()["items"]) == 1

    conflict = owner.post(
        f"/api/v1/datasets/{dataset_id}/versions",
        headers={"Idempotency-Key": "import-req-1"},
        json={
            "cases": [{"case_id": "c1", "prompt": "Different prompt"}],
            "provenance": {"author": "Garvit-821", "license": "Apache-2.0"},
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_conflict"

    # Unsupported upload media type/extension rejected.
    bad_type = owner.post(
        f"/api/v1/datasets/{dataset_id}/versions",
        data={"provenance": json.dumps({"author": "A", "license": "MIT"})},
        files={"file": ("malware.exe", b"MZ", "application/x-msdownload")},
    )
    assert bad_type.status_code == 422

    # Upload byte limit enforced cleanly (413).
    small_app = make_app(OPENTRACE_BOOTSTRAP_TOKEN="test-bootstrap-token", OPENTRACE_MAX_UPLOAD_BYTES=256)
    with TestClient(small_app, raise_server_exceptions=False) as capped_client:
        login_r = capped_client.post(
            "/api/v1/auth/login",
            json={"email": "owner@example.com", "password": "correct horse battery"},
        )
        assert login_r.status_code == 200, login_r.text
        capped_client.headers["X-CSRF-Token"] = capped_client.cookies["ot_csrf"]
        oversized = capped_client.post(
            f"/api/v1/datasets/{dataset_id}/versions",
            data={"provenance": json.dumps({"author": "A", "license": "MIT"})},
            files={"file": ("big.jsonl", b'{"case_id":"c","prompt":"' + b"x" * 1024 + b'"}\n', "application/x-ndjson")},
        )
        assert oversized.status_code == 413


def test_dataset_archive_and_cross_project_isolation(owner: TestClient, new_client: Callable[[], TestClient]) -> None:
    p1 = _create_project(owner, "DS P1")
    p2 = _create_project(owner, "DS P2")
    ds = owner.post(f"/api/v1/projects/{p1}/datasets", json={"name": "Tenant Suite"}).json()
    v1 = owner.post(
        f"/api/v1/datasets/{ds['id']}/versions",
        json={
            "cases": [{"case_id": "c1", "prompt": "Hello"}],
            "provenance": {"author": "Garvit-821", "license": "Apache-2.0"},
        },
    ).json()

    key_resp = owner.post("/api/v1/api-keys", json={"name": "P2 Only", "project_id": p2, "scopes": ["read", "write"]})
    assert key_resp.status_code == 201
    p2_client = new_client()
    p2_client.headers["Authorization"] = f"Bearer {key_resp.json()['key']}"
    assert p2_client.get(f"/api/v1/datasets/{ds['id']}").status_code == 404
    assert p2_client.get(f"/api/v1/dataset-versions/{v1['id']}").status_code == 404
    assert p2_client.get(f"/api/v1/dataset-versions/{v1['id']}/export").status_code == 404
    assert p2_client.get(f"/api/v1/dataset-versions/{uuid.uuid4()}").status_code == 404

    arch = owner.post(f"/api/v1/datasets/{ds['id']}:archive")
    assert arch.status_code == 200
    assert arch.json()["archived_at"] is not None
    assert owner.get(f"/api/v1/projects/{p1}/datasets").json()["items"] == []
    assert (
        owner.post(
            f"/api/v1/datasets/{ds['id']}/versions",
            json={
                "cases": [{"case_id": "c2", "prompt": "Nope"}],
                "provenance": {"author": "A", "license": "MIT"},
            },
        ).status_code
        == 409
    )
