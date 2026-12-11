import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from opentrace_server.security import passwords

pytestmark = pytest.mark.integration
PW = "another long password"


def add_member(owner: TestClient, email: str, role: str) -> dict:
    resp = owner.post("/api/v1/members", json={"email": email, "password": PW, "role": role})
    assert resp.status_code == 201, resp.text
    return resp.json()


def second_workspace(db: Engine, email: str = "other@example.com") -> uuid.UUID:
    ws, user = uuid.uuid4(), uuid.uuid4()
    with db.begin() as conn:
        conn.execute(text("INSERT INTO workspaces (id, name, slug) VALUES (:i, 'Other', 'other')"), {"i": ws})
        conn.execute(
            text("INSERT INTO users (id, email, password_hash) VALUES (:i, :e, :h)"),
            {"i": user, "e": email, "h": passwords.hash_password(PW)},
        )
        conn.execute(
            text("INSERT INTO workspace_members (workspace_id, user_id, role) VALUES (:w, :u, 'owner')"),
            {"w": ws, "u": user},
        )
    return ws


def test_create_project_generates_slug_and_enforces_uniqueness(owner: TestClient) -> None:
    created = owner.post("/api/v1/projects", json={"name": "Safety Eval Suite!"}).json()
    assert created["slug"] == "safety-eval-suite"
    assert created["content_capture_enabled"] is False
    assert created["content_capture_violation"] == "drop"
    assert created["remote_judges_allowed"] is False
    assert created["min_slice_sample_count"] == 30

    dup = owner.post("/api/v1/projects", json={"name": "Another", "slug": "safety-eval-suite"})
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "slug_taken"

    # 48-char truncation strips trailing hyphens; blank names are rejected.
    truncated = owner.post("/api/v1/projects", json={"name": ("a" * 47) + " bbb"})
    assert truncated.status_code == 201
    assert truncated.json()["slug"] == "a" * 47
    assert owner.post("/api/v1/projects", json={"name": "   "}).status_code == 422

    # Explicit slug and retention settings succeed; invalid slug rejected.
    explicit = owner.post(
        "/api/v1/projects",
        json={
            "name": "Prod Monitor",
            "slug": "prod-monitor-1",
            "description": "Main monitor",
            "content_capture_violation": "reject",
            "min_slice_sample_count": 50,
            "observation_retention_days": 90,
            "content_retention_days": 7,
            "evaluation_output_retention_days": 180,
        },
    )
    assert explicit.status_code == 201
    body = explicit.json()
    assert body["observation_retention_days"] == 90
    assert body["content_retention_days"] == 7
    assert body["evaluation_output_retention_days"] == 180
    assert owner.post("/api/v1/projects", json={"name": "Bad", "slug": "Bad_Slug"}).status_code == 422


def test_default_capture_respects_setting(owner: TestClient, make_app) -> None:
    app = make_app(OPENTRACE_CONTENT_CAPTURE_DEFAULT="true")
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": "owner@example.com", "password": "correct horse battery"},
        )
        assert resp.status_code == 200
        client.headers["X-CSRF-Token"] = client.cookies["ot_csrf"]
        created = client.post("/api/v1/projects", json={"name": "Cap Default"}).json()
    assert created["content_capture_enabled"] is True


def test_list_uses_cursor_pagination_and_bounded_limit(owner: TestClient) -> None:
    created_ids = [owner.post("/api/v1/projects", json={"name": f"Proj {i}"}).json()["id"] for i in range(5)]
    assert owner.get("/api/v1/projects?limit=0").status_code == 422
    assert owner.get("/api/v1/projects?limit=501").status_code == 422
    assert owner.get("/api/v1/projects?cursor=not-valid").status_code == 422

    page1 = owner.get("/api/v1/projects?limit=2").json()
    assert len(page1["items"]) == 2
    assert page1["next_cursor"] is not None

    page2 = owner.get(f"/api/v1/projects?limit=2&cursor={page1['next_cursor']}").json()
    assert len(page2["items"]) == 2
    assert page2["next_cursor"] is not None

    page3 = owner.get(f"/api/v1/projects?limit=2&cursor={page2['next_cursor']}").json()
    assert len(page3["items"]) == 1
    assert page3["next_cursor"] is None

    seen = [p["id"] for p in page1["items"] + page2["items"] + page3["items"]]
    assert set(seen) == set(created_ids)
    assert len(seen) == 5


def test_capture_and_remote_judge_require_admin_and_audit(owner: TestClient, login_as, db: Engine) -> None:
    add_member(owner, "member@example.com", "member")
    add_member(owner, "viewer@example.com", "viewer")
    member = login_as("member@example.com", PW)
    viewer = login_as("viewer@example.com", PW)

    # Viewer can read but cannot create or patch.
    proj = member.post("/api/v1/projects", json={"name": "Team Eval"}).json()
    pid = proj["id"]
    assert viewer.get("/api/v1/projects").status_code == 200
    assert viewer.get(f"/api/v1/projects/{pid}").status_code == 200
    assert viewer.post("/api/v1/projects", json={"name": "Nope"}).status_code == 403
    assert viewer.patch(f"/api/v1/projects/{pid}", json={"name": "Nope"}).status_code == 403

    # Member cannot enable or modify capture or remote judges at create or patch time.
    assert member.post("/api/v1/projects", json={"name": "Cap", "content_capture_enabled": True}).status_code == 403
    assert member.post("/api/v1/projects", json={"name": "Judge", "remote_judges_allowed": True}).status_code == 403
    assert member.patch(f"/api/v1/projects/{pid}", json={"content_capture_enabled": True}).status_code == 403
    assert member.patch(f"/api/v1/projects/{pid}", json={"remote_judges_allowed": True}).status_code == 403

    # Member can update ordinary project settings and clear nullable retention days.
    patched = member.patch(
        f"/api/v1/projects/{pid}",
        json={"description": "Updated", "min_slice_sample_count": 40, "observation_retention_days": 30},
    )
    assert patched.status_code == 200
    assert patched.json()["observation_retention_days"] == 30
    cleared = member.patch(f"/api/v1/projects/{pid}", json={"observation_retention_days": None})
    assert cleared.status_code == 200
    assert cleared.json()["observation_retention_days"] is None
    assert member.patch(f"/api/v1/projects/{pid}", json={"min_slice_sample_count": None}).status_code == 422

    # Admin enables capture and remote judges; audited cleanly.
    admin_patch = owner.patch(
        f"/api/v1/projects/{pid}",
        json={"content_capture_enabled": True, "remote_judges_allowed": True, "content_capture_violation": "reject"},
    )
    assert admin_patch.status_code == 200
    body = admin_patch.json()
    assert body["content_capture_enabled"] is True
    assert body["remote_judges_allowed"] is True
    assert body["content_capture_violation"] == "reject"

    with db.connect() as conn:
        rows = conn.execute(
            text("SELECT action, metadata_json FROM audit_events WHERE action LIKE 'project.%' ORDER BY created_at, id")
        ).all()
    assert [r.action for r in rows] == [
        "project.create",
        "project.settings_update",
        "project.settings_update",
        "project.content_capture_change",
        "project.remote_judges_change",
        "project.settings_update",
    ]
    assert rows[3].metadata_json == {"enabled": True}
    assert rows[4].metadata_json == {"allowed": True}


def test_cross_workspace_and_project_scoped_key_isolation(
    owner: TestClient, db: Engine, login_as, new_client, bearer
) -> None:
    p1 = owner.post("/api/v1/projects", json={"name": "P1"}).json()
    p2 = owner.post("/api/v1/projects", json={"name": "P2"}).json()
    second_workspace(db)
    other = login_as("other@example.com", PW)

    # Same slug allowed in a separate workspace; cross-workspace project returns 404.
    assert other.post("/api/v1/projects", json={"name": "P1", "slug": p1["slug"]}).status_code == 201
    assert other.get(f"/api/v1/projects/{p1['id']}").status_code == 404
    assert other.patch(f"/api/v1/projects/{p1['id']}", json={"name": "Hijack"}).status_code == 404

    # Project-scoped API key sees only its project and cannot create new projects.
    scoped_key = owner.post(
        "/api/v1/api-keys", json={"name": "p1", "scopes": ["read", "write"], "project_id": p1["id"]}
    ).json()["key"]
    client = new_client()
    listed = client.get("/api/v1/projects", headers=bearer(scoped_key)).json()["items"]
    assert [p["id"] for p in listed] == [p1["id"]]
    assert client.get(f"/api/v1/projects/{p1['id']}", headers=bearer(scoped_key)).status_code == 200
    assert client.get(f"/api/v1/projects/{p2['id']}", headers=bearer(scoped_key)).status_code == 404
    assert (
        client.patch(f"/api/v1/projects/{p2['id']}", headers=bearer(scoped_key), json={"name": "X"}).status_code == 404
    )
    assert client.post("/api/v1/projects", headers=bearer(scoped_key), json={"name": "New"}).status_code == 403

    # Soft-deleted project returns 404 on get, patch, and is excluded from list.
    with db.begin() as conn:
        conn.execute(text("UPDATE projects SET deleted_at = now() WHERE id = :id"), {"id": uuid.UUID(p2["id"])})
    assert owner.get(f"/api/v1/projects/{p2['id']}").status_code == 404
    assert owner.patch(f"/api/v1/projects/{p2['id']}", json={"name": "Gone"}).status_code == 404
    assert [p["id"] for p in owner.get("/api/v1/projects").json()["items"]] == [p1["id"]]


def test_cursor_edge_cases_and_tie_breaking(owner: TestClient, db: Engine) -> None:
    # Malformed non-string id in cursor and non-base64url characters must return 422, never 500.
    assert owner.get("/api/v1/projects?cursor=eyJ0cyI6IjIwMjYtMDEtMDFUMDA6MDA6MDBaIiwiaWQiOjEyM30").status_code == 422
    assert owner.get("/api/v1/projects?cursor=abc!def").status_code == 422

    pids = [owner.post("/api/v1/projects", json={"name": f"Tie {i}"}).json()["id"] for i in range(3)]
    with db.begin() as conn:
        conn.execute(text("UPDATE projects SET created_at = '2026-11-01T00:00:00Z'"))
    page1 = owner.get("/api/v1/projects?limit=2").json()
    page2 = owner.get(f"/api/v1/projects?limit=2&cursor={page1['next_cursor']}").json()
    seen = [p["id"] for p in page1["items"] + page2["items"]]
    assert page2["next_cursor"] is None
    assert len(seen) == 3
    assert set(seen) == set(pids)


def test_api_key_scope_matrix_patch_validation_and_expired_admin_key(
    owner: TestClient, new_client, bearer, db: Engine
) -> None:
    # Admin explicitly creating with capture and remote judges enabled succeeds.
    admin_created = owner.post(
        "/api/v1/projects",
        json={"name": "Admin Cap", "content_capture_enabled": True, "remote_judges_allowed": True},
    )
    assert admin_created.status_code == 201
    pid = admin_created.json()["id"]

    # Non-admin write key cannot toggle capture/judges; admin-only key without write cannot patch; write+admin key can.
    write_key = owner.post("/api/v1/api-keys", json={"name": "w", "scopes": ["read", "write"]}).json()["key"]
    admin_only_key = owner.post("/api/v1/api-keys", json={"name": "ao", "scopes": ["admin"]}).json()["key"]
    full_key = owner.post("/api/v1/api-keys", json={"name": "wa", "scopes": ["read", "write", "admin"]}).json()["key"]
    client = new_client()
    assert (
        client.patch(
            f"/api/v1/projects/{pid}", headers=bearer(write_key), json={"content_capture_enabled": False}
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/projects/{pid}", headers=bearer(admin_only_key), json={"content_capture_enabled": False}
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/projects/{pid}", headers=bearer(full_key), json={"content_capture_enabled": False}
        ).status_code
        == 200
    )

    # Whitespace-only name and null on all non-nullable fields rejected with 422; nullable fields clear to None.
    assert owner.patch(f"/api/v1/projects/{pid}", json={"name": "\t\n"}).status_code == 422
    for field in ("name", "content_capture_enabled", "content_capture_violation", "remote_judges_allowed"):
        assert owner.patch(f"/api/v1/projects/{pid}", json={field: None}).status_code == 422
    cleared = owner.patch(
        f"/api/v1/projects/{pid}",
        json={"description": None, "content_retention_days": None, "evaluation_output_retention_days": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["description"] is None
    assert cleared.json()["content_retention_days"] is None
    assert cleared.json()["evaluation_output_retention_days"] is None

    # Expired/revoked admin key rejected by service-layer _require_admin_actor even with stale Principal.
    from datetime import UTC, datetime, timedelta

    from opentrace_server.api.deps import Principal
    from opentrace_server.errors import ApiError
    from opentrace_server.services import projects as project_svc

    exp = owner.post(
        "/api/v1/api-keys",
        json={
            "name": "exp",
            "scopes": ["read", "write", "admin"],
            "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        },
    ).json()
    with db.begin() as conn:
        conn.execute(
            text("UPDATE api_keys SET expires_at = now() - interval '1 second' WHERE id = :id"),
            {"id": uuid.UUID(exp["id"])},
        )
    ws_id = uuid.UUID(owner.get("/api/v1/auth/me").json()["workspace"]["id"])
    stale_key_principal = Principal(
        user_id=None,
        workspace_id=ws_id,
        role="admin",
        api_key_id=uuid.UUID(exp["id"]),
        scopes=frozenset({"read", "write", "admin"}),
    )
    with owner.app.state.sessions() as session:
        with pytest.raises(ApiError) as exc:
            project_svc.update(
                session,
                stale_key_principal,
                uuid.UUID(pid),
                fields_set={"content_capture_enabled"},
                values={"content_capture_enabled": True},
            )
        assert exc.value.status == 401
